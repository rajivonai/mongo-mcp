from __future__ import annotations
import asyncio, json
from typing import Optional
import typer
from rich.console import Console
from rich.syntax import Syntax
from . import __version__
from .db import ServerConfig

app = typer.Typer(name="mongo-mcp", help="MCP server for MongoDB — playbooks, schema inspection, Claude Desktop config.", add_completion=False)
console = Console()

@app.command()
def serve(
    uri: str = typer.Option("mongodb://localhost:27017", "--uri", "-u", envvar="MONGO_URI"),
    default_db: str = typer.Option("", "--db", "-d", help="Default database"),
    allow_writes: bool = typer.Option(False, "--allow-writes"),
    allow_ddl: bool = typer.Option(False, "--allow-ddl"),
) -> None:
    """Start the MCP server on stdio."""
    from .server import serve as _serve
    cfg = ServerConfig(uri=uri, default_db=default_db, allow_writes=allow_writes, allow_ddl=allow_ddl)
    console.print(f"[dim]mongo-mcp {__version__} starting on stdio...[/]", err=True)
    console.print(f"[dim]Target: {uri}  |  mode: {'read-write-ddl' if allow_ddl else 'read-write' if allow_writes else 'read-only'}[/]", err=True)
    asyncio.run(_serve(cfg))

@app.command()
def playbook(
    name: str = typer.Argument(help="Playbook: health, slow-ops, replica-lag, index-analysis, collections"),
    uri: str = typer.Option("mongodb://localhost:27017", "--uri", "-u", envvar="MONGO_URI"),
    db_name: str = typer.Option("", "--db"),
    threshold_secs: int = typer.Option(1, "--threshold-secs"),
) -> None:
    """Run a diagnostic playbook directly from the CLI."""
    from .db import connect
    from .playbooks import run_playbook
    try:
        client = connect(ServerConfig(uri=uri))
    except Exception as exc:
        console.print(f"[red]Connection failed:[/] {exc}"); raise typer.Exit(1)
    r = run_playbook(name, client, db_name=db_name, threshold_secs=threshold_secs)
    console.print(r.to_markdown())

config_app = typer.Typer(help="Generate Claude Desktop config snippets.")
app.add_typer(config_app, name="config")

@config_app.command("desktop")
def config_desktop(uri: str = typer.Option("mongodb://localhost:27017", "--uri")) -> None:
    """Print Claude Desktop claude_desktop_config.json snippet."""
    snippet = {"mcpServers": {"mongodb": {"command": "mongo-mcp", "args": ["serve", "--uri", uri]}}}
    console.print(Syntax(json.dumps(snippet, indent=2), "json", theme="monokai"))
    console.print("\n[dim]Paste into ~/Library/Application Support/Claude/claude_desktop_config.json[/]")

@app.callback(invoke_without_command=True)
def main(ctx: typer.Context, version: bool = typer.Option(False, "--version")) -> None:
    if version:
        console.print(f"mongo-mcp {__version__}"); raise typer.Exit()
    if ctx.invoked_subcommand is None:
        console.print(ctx.get_help())
