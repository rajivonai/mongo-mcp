from __future__ import annotations
from dataclasses import dataclass
import pymongo
from pymongo import MongoClient

@dataclass
class ServerConfig:
    uri: str = "mongodb://localhost:27017"
    default_db: str = ""
    allow_writes: bool = False
    allow_ddl: bool = False    # createIndex / dropIndex / createCollection / drop

def connect(cfg: ServerConfig) -> MongoClient:
    client = MongoClient(cfg.uri, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    return client

_WRITE_OPS = {"insert", "update", "delete", "replace", "findandmodify",
              "bulkwrite", "insertone", "insertmany", "updateone", "updatemany",
              "deleteone", "deletemany", "replaceone"}
_DDL_OPS   = {"createindex", "dropindex", "createcollection", "drop",
              "dropdatabase", "renamecollection"}

def check_access(operation: str, cfg: ServerConfig) -> None:
    op = operation.lower()
    if op in _DDL_OPS and not cfg.allow_ddl:
        raise ValueError(f"DDL operation '{operation}' is not allowed. Start mongo-mcp with --allow-ddl.")
    if op in _WRITE_OPS and not cfg.allow_writes:
        raise ValueError(f"Write operation '{operation}' is not allowed. Start mongo-mcp with --allow-writes.")
