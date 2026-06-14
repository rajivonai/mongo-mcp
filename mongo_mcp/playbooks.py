"""MongoDB diagnostic playbooks — named multi-step workflows returning markdown."""
from __future__ import annotations
import textwrap
from dataclasses import dataclass, field
from typing import Any
from pymongo import MongoClient

@dataclass
class PlaybookResult:
    playbook: str
    sections: list[dict[str, Any]] = field(default_factory=list)

    def add_section(self, title: str, content: str) -> None:
        self.sections.append({"title": title, "content": content})

    def to_markdown(self) -> str:
        lines = [f"# Playbook: {self.playbook}\n"]
        for s in self.sections:
            lines += [f"## {s['title']}\n", s["content"], ""]
        return "\n".join(lines)

def _rows_to_md(rows: list[dict], max_rows: int = 10) -> str:
    if not rows: return "_No results._"
    headers = list(rows[0].keys())
    col_w = {h: max(len(str(h)), max(len(str(r.get(h,"") or "")) for r in rows[:max_rows])) for h in headers}
    sep  = "| " + " | ".join("-"*col_w[h] for h in headers) + " |"
    head = "| " + " | ".join(str(h).ljust(col_w[h]) for h in headers) + " |"
    body = "\n".join("| " + " | ".join(str(r.get(h,"") or "").ljust(col_w[h]) for h in headers) + " |" for r in rows[:max_rows])
    return f"{head}\n{sep}\n{body}"

def run_playbook(name: str, client: MongoClient, **kwargs: Any) -> PlaybookResult:
    registry = {"health": _health, "slow-ops": _slow_ops,
                "replica-lag": _replica_lag, "index-analysis": _index_analysis,
                "collections": _collections}
    fn = registry.get(name)
    if fn is None:
        raise ValueError(f"Unknown playbook '{name}'. Available: {', '.join(registry)}")
    return fn(client, **kwargs)

def _health(client: MongoClient, **_: Any) -> PlaybookResult:
    result = PlaybookResult(playbook="health")
    info = client.admin.command("buildInfo")
    result.add_section("MongoDB Version", f"`{info.get('version', '?')}`")

    ss = client.admin.command("serverStatus")
    conns = ss.get("connections", {})
    current = conns.get("current", 0); available = conns.get("available", 0)
    pct = round(100*current/(current+available), 1) if (current+available) else 0
    result.add_section("Connections",
        f"`{current}/{current+available}` ({pct}%)" + (" ✓" if pct < 75 else " ⚠ High"))

    wt = ss.get("wiredTiger", {}).get("cache", {})
    used = wt.get("bytes currently in the cache", 0)
    total = wt.get("maximum bytes configured", 1)
    cache_pct = round(100*used/total, 1) if total else 0
    result.add_section("WiredTiger Cache",
        f"`{used//1024//1024}MB / {total//1024//1024}MB` ({cache_pct}%)" + (" ✓" if cache_pct < 80 else " ⚠"))

    try:
        rs = client.admin.command("replSetGetStatus")
        members = rs.get("members", [])
        rows = [{"name": m["name"], "state": m["stateStr"], "health": m["health"],
                 "lag_secs": ""} for m in members]
        primary_optime = next((m.get("optimeDate") for m in members if m.get("stateStr") == "PRIMARY"), None)
        for row, m in zip(rows, members):
            if m.get("stateStr") == "SECONDARY" and primary_optime and m.get("optimeDate"):
                row["lag_secs"] = round((primary_optime - m["optimeDate"]).total_seconds())
        result.add_section("Replica Set Members", _rows_to_md(rows))
    except Exception:
        result.add_section("Replica Set", "_Standalone instance (no replica set)._")
    return result

def _slow_ops(client: MongoClient, threshold_secs: int = 1, **_: Any) -> PlaybookResult:
    result = PlaybookResult(playbook="slow-ops")
    try:
        co = client.admin.command("currentOp", True,
            filter={"active": True, "secs_running": {"$gte": threshold_secs}, "op": {"$nin": ["none",""]}})
        ops = co.get("inprog", [])
    except Exception as exc:
        result.add_section("Error", str(exc)); return result

    if ops:
        rows = [{"opid": str(o.get("opid")), "op": o.get("op",""), "ns": o.get("ns",""),
                 "secs": o.get("secs_running",0),
                 "query": str(o.get("command", o.get("query",{})))[:80]} for o in ops[:10]]
        result.add_section(f"Operations Running > {threshold_secs}s", _rows_to_md(rows))
        result.add_section("Kill a long-running op", "```js\ndb.killOp(<opid>)\n```")
    else:
        result.add_section(f"Operations Running > {threshold_secs}s", "_None found._")

    result.add_section("Enable profiling for history",
        "```js\ndb.setProfilingLevel(1, {slowms: 100})  // logs ops > 100ms\n```")
    return result

def _replica_lag(client: MongoClient, **_: Any) -> PlaybookResult:
    result = PlaybookResult(playbook="replica-lag")
    try:
        rs = client.admin.command("replSetGetStatus")
    except Exception:
        result.add_section("Error", "_Not running as a replica set._"); return result

    members = rs.get("members", [])
    primary_optime = next((m.get("optimeDate") for m in members if m.get("stateStr") == "PRIMARY"), None)
    rows = []
    for m in members:
        lag = ""
        if m.get("stateStr") == "SECONDARY" and primary_optime and m.get("optimeDate"):
            lag = round((primary_optime - m["optimeDate"]).total_seconds())
        rows.append({"member": m["name"], "state": m["stateStr"],
                     "health": m["health"], "lag_secs": lag})
    result.add_section("Replica Set Status", _rows_to_md(rows))

    try:
        local = client["local"]
        first = local["oplog.rs"].find_one(sort=[("$natural", 1)])
        last  = local["oplog.rs"].find_one(sort=[("$natural", -1)])
        if first and last:
            window = (last["ts"].as_datetime() - first["ts"].as_datetime()).total_seconds() / 3600
            result.add_section("Oplog Window", f"`{window:.1f}` hours" + (" ✓" if window >= 24 else " ⚠ < 24h"))
    except Exception:
        pass
    return result

def _index_analysis(client: MongoClient, db_name: str = "", **_: Any) -> PlaybookResult:
    result = PlaybookResult(playbook="index-analysis")
    dbs = [db_name] if db_name else [d for d in client.list_database_names()
                                      if d not in ("admin","local","config")]
    all_unused = []
    for db in dbs:
        for coll in client[db].list_collection_names():
            try:
                stats = list(client[db][coll].aggregate([{"$indexStats": {}}]))
                for s in stats:
                    if s.get("name") == "_id_": continue
                    if s.get("accesses", {}).get("ops", 0) == 0:
                        all_unused.append({"db": db, "collection": coll,
                                           "index": s["name"], "key": str(s.get("key",{}))})
            except Exception:
                pass
    result.add_section("Unused Indexes (0 accesses since restart)",
        _rows_to_md(all_unused) if all_unused else "_None found — all indexes are in use._")
    result.add_section("Drop unused index", "```js\ndb.<collection>.dropIndex('<index_name>')\n```")
    return result

def _collections(client: MongoClient, db_name: str = "", **_: Any) -> PlaybookResult:
    result = PlaybookResult(playbook="collections")
    dbs = [db_name] if db_name else [d for d in client.list_database_names()
                                      if d not in ("admin","local","config")]
    rows = []
    for db in dbs:
        for coll in client[db].list_collection_names():
            try:
                s = client[db].command("collStats", coll)
                rows.append({"db": db, "collection": coll,
                             "size_mb": round(s.get("size",0)/1024/1024, 1),
                             "count": s.get("count",0),
                             "indexes": s.get("nindexes",0)})
            except Exception:
                pass
    rows.sort(key=lambda r: r["size_mb"], reverse=True)
    result.add_section("Collections by Size (top 20)", _rows_to_md(rows[:20]))
    return result
