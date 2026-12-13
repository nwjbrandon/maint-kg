"""`uv run kg <stage>`: each stage is idempotent (MERGE on id, sha256 skip for documents)."""
from __future__ import annotations

import time

import typer

from . import config, db, llm

app = typer.Typer(add_completion=False, no_args_is_help=True)


def _banner(name: str):
    typer.secho(f"\n== {name} ==", fg="cyan", bold=True)
    mode = f"LLM {config.llm_label()}" if config.llm_enabled() else "offline fallback (no ANTHROPIC_API_KEY / AWS credentials)"
    typer.echo(f"mode: {mode}")


@app.command()
def schema():
    """Apply constraints, indexes and the vector index."""
    _banner("schema")
    n = db.apply_schema()
    typer.echo(f"applied {n} schema statements")


@app.command("load-brick")
def load_brick():
    """Asset backbone from Brick TTL + the generated site; writes the alias table."""
    _banner("load-brick")
    from .brick_loader import run
    run()


@app.command("load-structured")
def load_structured():
    """Work orders, alarms, vendors and teams from CSV."""
    _banner("load-structured")
    from .structured_loader import run
    run()


@app.command()
def parse():
    """Parse Markdown/PDF into sections and chunks; embed chunks."""
    _banner("parse")
    from .parse import run
    run()


@app.command()
def extract():
    """LLM (or rule-based) extraction from incident/SOP documents and WO texts."""
    _banner("extract")
    from .extract import run
    run()


@app.command()
def resolve():
    """Entity resolution of extracted mentions; writes facts to Neo4j and the review queue."""
    _banner("resolve")
    from .resolve import run
    run()


@app.command()
def link():
    """Rule-based temporal / SOP / inferred-cause links."""
    _banner("link")
    from .link import run
    run()


@app.command("all")
def all_():
    """Run every stage in order and print node deltas + LLM token totals."""
    t0 = time.time()
    db.apply_schema()
    before = db.node_count()
    for f in (load_brick, load_structured, parse, extract, resolve, link):
        f()
    after = db.node_count()
    typer.secho(f"\n== done in {time.time()-t0:.1f}s: nodes {before} -> {after} (+{after-before}) ==", fg="green", bold=True)
    typer.echo(llm.usage_report())


@app.command()
def stats():
    """Print label and relationship counts."""
    c = db.counts()
    typer.echo(f"  {'nodes':14} {c['nodes']}  relationships {sum(c['relationships'].values())}")
    for k, v in c["labels"].items():
        typer.echo(f"  {k:14} {v}")
    for k, v in c["relationships"].items():
        typer.echo(f"  -[{k}]-> {v}")


@app.command()
def reset(yes: bool = typer.Option(False, "--yes")):
    """Delete every node (pipeline-owned DB only)."""
    if not yes:
        raise typer.Exit("pass --yes to wipe the database")
    db.run("MATCH (n) CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 5000 ROWS")
    typer.echo("database emptied")


if __name__ == "__main__":
    app()
