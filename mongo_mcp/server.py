"""MCP server for MongoDB."""
from __future__ import annotations
import json, logging
from typing import Any
from pymongo import MongoClient
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool
from .db import ServerConfig, check_access, connect
from .playbooks import run_playbook

logger = logging.getLogger(__name__)

def _to_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, default=str)

def build_server(cfg: ServerConfig) -> Server:
    server = Server("mongo-mcp")
    client: MongoClient | None = None

    def get_client() -> MongoClient:
        nonlocal client
        try:
            if client is None: client = connect(cfg)
            else: client.admin.command("ping")
        except Exception: client = connect(cfg)
        return client

    @server.list_tools()
    async def list_tools() -> list[Tool]:
        return [
            Tool(name="find", description="Query documents in a MongoDB collection. Read-only by default.",
                 inputSchema={"type":"object","properties":{
                     "database":{"type":"string"},"collection":{"type":"string"},
                     "filter":{"type":"object","description":"MongoDB filter document","default":{}},
                     "projection":{"type":"object","default":{}},"limit":{"type":"integer","default":20},
                     "sort":{"type":"object","default":{}}},"required":["database","collection"]}),
            Tool(name="aggregate", description="Run a MongoDB aggregation pipeline.",
                 inputSchema={"type":"object","properties":{
                     "database":{"type":"string"},"collection":{"type":"string"},
                     "pipeline":{"type":"array","items":{"type":"object"}}},"required":["database","collection","pipeline"]}),
            Tool(name="schema", description="Infer schema of a collection by sampling documents, or list collections in a database.",
                 inputSchema={"type":"object","properties":{
                     "database":{"type":"string"},"collection":{"type":"string","description":"Omit to list collections"},
                     "sample_size":{"type":"integer","default":20}}},"required":["database"]}),
            Tool(name="explain", description="Run explain() on a MongoDB find query to get the execution plan.",
                 inputSchema={"type":"object","properties":{
                     "database":{"type":"string"},"collection":{"type":"string"},
                     "filter":{"type":"object","default":{}},"verbosity":{"type":"string","default":"executionStats"}},"required":["database","collection"]}),
            Tool(name="health_check", description="Run a comprehensive MongoDB health check (connections, cache, replica set, oplog).",
                 inputSchema={"type":"object","properties":{}}),
            Tool(name="playbook", description="Run a named diagnostic playbook. Available: health, slow-ops, replica-lag, index-analysis, collections.",
                 inputSchema={"type":"object","properties":{
                     "name":{"type":"string","enum":["health","slow-ops","replica-lag","index-analysis","collections"]},
                     "db_name":{"type":"string","description":"Optional: filter to a specific database"},
                     "threshold_secs":{"type":"integer","description":"For slow-ops: minimum seconds running. Default 1."}},"required":["name"]}),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
        c = get_client()
        try:
            if name == "find":
                check_access("find", cfg)
                db   = arguments["database"]; coll = arguments["collection"]
                filt = arguments.get("filter", {}) or {}
                proj = arguments.get("projection", {}) or {}
                lim  = int(arguments.get("limit", 20))
                srt  = arguments.get("sort", {}) or {}
                cur  = c[db][coll].find(filt, proj or None, limit=lim)
                if srt: cur = cur.sort(list(srt.items()))
                docs = list(cur)
                return [TextContent(type="text", text=_to_json(docs))]

            elif name == "aggregate":
                check_access("aggregate", cfg)
                db = arguments["database"]; coll = arguments["collection"]
                pipeline = arguments.get("pipeline", [])
                docs = list(c[db][coll].aggregate(pipeline))
                return [TextContent(type="text", text=_to_json(docs))]

            elif name == "schema":
                db_name = arguments["database"]; coll_name = arguments.get("collection")
                if coll_name:
                    sample_size = int(arguments.get("sample_size", 20))
                    docs = list(c[db_name][coll_name].aggregate([{"$sample": {"size": sample_size}}]))
                    # Infer schema
                    schema: dict[str, set] = {}
                    for doc in docs:
                        for k, v in doc.items():
                            schema.setdefault(k, set()).add(type(v).__name__)
                    schema_out = {k: list(v) for k, v in schema.items()}
                    out = {"collection": f"{db_name}.{coll_name}",
                           "sampled_docs": len(docs), "inferred_schema": schema_out}
                else:
                    colls = c[db_name].list_collection_names()
                    out = {"database": db_name, "collections": colls}
                return [TextContent(type="text", text=_to_json(out))]

            elif name == "explain":
                db_name = arguments["database"]; coll_name = arguments["collection"]
                filt = arguments.get("filter", {}) or {}
                verb = arguments.get("verbosity", "executionStats")
                plan = c[db_name][coll_name].find(filt).explain(verb)
                return [TextContent(type="text", text=_to_json(plan))]

            elif name == "health_check":
                from .playbooks import _health
                r = _health(c)
                return [TextContent(type="text", text=r.to_markdown())]

            elif name == "playbook":
                pb = arguments.pop("name")
                r = run_playbook(pb, c, **arguments)
                return [TextContent(type="text", text=r.to_markdown())]

            else:
                return [TextContent(type="text", text=f"Unknown tool: {name}")]
        except Exception as exc:
            logger.error("Tool %s failed: %s", name, exc)
            return [TextContent(type="text", text=f"Error: {exc}")]

    return server

async def serve(cfg: ServerConfig) -> None:
    server = build_server(cfg)
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())
