"""`paperpath` command line. Sub-commands are added per workstream."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from paperpath.config import get_settings

if TYPE_CHECKING:
    from paperpath.agents.factory.factory import AgentFactory

app = typer.Typer(
    no_args_is_help=True, add_completion=False, help="PaperPath: learning paths through papers."
)
config_app = typer.Typer(no_args_is_help=True, help="Set user preferences from the terminal.")
app.add_typer(config_app, name="config")
db_app = typer.Typer(no_args_is_help=True, help="Database: migrations and schema snapshot.")
app.add_typer(db_app, name="db")
agents_app = typer.Typer(no_args_is_help=True, help="Agent definitions (agents/specs/*.yaml).")
app.add_typer(agents_app, name="agents")
spike_app = typer.Typer(no_args_is_help=True, help="Phase 0 spikes (developer tooling).")
app.add_typer(spike_app, name="spike")
dev_app = typer.Typer(no_args_is_help=True, help="Developer tooling: golden-path fixtures.")
app.add_typer(dev_app, name="dev")


def _factory() -> AgentFactory:
    from pydantic_ai.models.test import TestModel

    from paperpath.agents.factory.factory import AgentFactory, StaticRouter

    f = AgentFactory(StaticRouter(TestModel(), provider_id="preview"))
    f.load_all()
    return f


@app.command()
def serve(
    port: int = typer.Option(None, help="Port (default 7878 or PAPERPATH_PORT)."),
    open_browser: bool = typer.Option(False, "--open", help="Open the browser after start."),
) -> None:
    """Run the local server on 127.0.0.1."""
    import uvicorn

    from paperpath.app import create_guarded_app
    from paperpath.logging_setup import setup_logging

    settings = get_settings()
    if port:
        settings.port = port
    setup_logging(settings)
    from paperpath.security import new_launch_token

    token = new_launch_token()
    asgi = create_guarded_app(settings, token=token)
    url = f"http://127.0.0.1:{settings.port}"
    if settings.dev:
        # Vite's dev server serves its own index.html; its plugin reads the token from this owner-only file.
        settings.ensure_dirs()
        tok_file = settings.home / "dev-token"
        tok_file.write_text(token)
        tok_file.chmod(0o600)
        typer.echo(f"dev mode: token written to {tok_file}")
    typer.echo(f"PaperPath → {url}")
    if open_browser:
        import webbrowser

        webbrowser.open(url)
    # single worker, no reload: jobs and in-memory run state assume one process (PLAN §3.4)
    uvicorn.run(asgi, host="127.0.0.1", port=settings.port, workers=1, log_level="warning")


@config_app.command("set")
def config_set(
    key: str = typer.Argument(..., help="s2-key | openalex-email"),
    value: str = typer.Argument(None, help="Value (omit for s2-key: you'll be prompted, input hidden)."),
) -> None:
    """Set a preference. Secrets go to the OS keyring."""
    from paperpath.services import secrets

    if key == "s2-key":
        if value:
            typer.echo(
                "Pass the key at the prompt instead of on the command line (it would land in shell history)."
            )
            raise typer.Exit(2)
        v = typer.prompt("Semantic Scholar API key", hide_input=True)
        secrets.set_secret(secrets.S2_API_KEY, v)
        typer.echo(f"Saved to the OS keyring ({secrets.mask(v)}).")
    elif key == "openalex-key":
        if value:
            typer.echo(
                "Pass the key at the prompt instead of on the command line (it would land in shell history)."
            )
            raise typer.Exit(2)
        v = typer.prompt("OpenAlex API key", hide_input=True)
        secrets.set_secret(secrets.OPENALEX_API_KEY, v)
        typer.echo(f"Saved to the OS keyring ({secrets.mask(v)}).")
    elif key == "openalex-email":
        if not value or "@" not in value:
            typer.echo("Give an email address, e.g. `paperpath config set openalex-email me@example.org`.")
            raise typer.Exit(2)
        from paperpath.services.prefs import set_pref

        set_pref("openalex_email", value)
        typer.echo("OpenAlex contact email saved.")
    else:
        typer.echo(f"Unknown key {key!r}. Known: s2-key, openalex-key, openalex-email")
        raise typer.Exit(2)


@db_app.command("migrate")
def db_migrate() -> None:
    """Apply pending migrations (the server also does this at start)."""
    from paperpath.db.connect import open_connection
    from paperpath.db.migrate import migrate

    s = get_settings()
    s.ensure_dirs()
    conn = open_connection(s.db_path)
    done = migrate(conn, db_path=s.db_path)
    typer.echo(
        "up to date" if not done else "applied: " + ", ".join(f"{m.version:04d}_{m.name}" for m in done)
    )


@db_app.command("status")
def db_status() -> None:
    """Show applied and pending migrations."""
    from paperpath.db.connect import open_connection
    from paperpath.db.migrate import status

    s = get_settings()
    s.ensure_dirs()
    conn = open_connection(s.db_path)
    done, pending = status(conn)
    typer.echo(f"DB: {s.db_path}")
    for m in done:
        typer.echo(f"  ✓ {m.version:04d}_{m.name}")
    for m in pending:
        typer.echo(f"  … {m.version:04d}_{m.name} (pending)")


@db_app.command("dump-schema")
def db_dump_schema() -> None:
    """Regenerate sql/schema/ (the per-domain snapshot) from sql/migrations/."""
    from paperpath.db.schema_dump import dump

    for p in dump():
        typer.echo(f"wrote {p}")


@db_app.command("gen-models")
def db_gen_models() -> None:
    """Regenerate db/models.py (the SQLModel mirror) from sql/migrations/."""
    from paperpath.db.gen_models import write

    typer.echo(f"wrote {write()}")


@agents_app.command("list")
def agents_list(include_probes: bool = typer.Option(True, help="Include spike/probe agents.")) -> None:
    """id, version, role, deps, output and capabilities of every agent."""
    f = _factory()
    typer.echo(f"{'agent':20} {'ver':>3}  {'role':14} {'deps':12} {'output':18} capabilities")
    for d in sorted(f.definitions.values(), key=lambda d: d.id):
        if d.meta.is_probe and not include_probes:
            continue
        caps = ", ".join(c if isinstance(c, str) else next(iter(c)) for c in d.raw.get("capabilities") or [])
        tag = " (probe)" if d.meta.is_probe else ""
        typer.echo(
            f"{d.id:20} {d.meta.version:>3}  {d.meta.role:14} {d.meta.deps:12} {d.meta.output:18} {caps}{tag}"
        )


@agents_app.command("validate")
def agents_validate(update_hashes: bool = typer.Option(False, "--update-hashes")) -> None:
    """Schema, templates (lint + typed compile), names, no-dict outputs, unused fragments, version rule."""
    from paperpath.agents.factory import hashes
    from paperpath.agents.factory.loader import AgentDefinitionError

    try:
        f = _factory()
        for agent_id in f.definitions:
            f.get(agent_id)  # Agent.from_spec: builds capabilities, compiles templates
    except AgentDefinitionError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    if update_hashes:
        hashes.update(f.specs_dir, f.definitions)
        typer.echo(f"recorded prompt hashes for {len(f.definitions)} agents")
    problems = hashes.check(f.specs_dir, f.definitions)
    if problems:
        typer.echo("\n".join(problems), err=True)
        raise typer.Exit(1)
    typer.echo(f"OK: {len(f.definitions)} agents valid")


@agents_app.command("render")
def agents_render(agent_id: str, fixture: str = typer.Option("default", "--fixture")) -> None:
    """Print the exact final prompt (instructions + fragments + user message) for review."""
    from paperpath.agents.factory.fixtures import load_fixture

    f = _factory()
    d = f.definition(agent_id)
    deps = load_fixture(f.specs_dir, agent_id, fixture, d.meta.deps, f.types)
    p = f.render_preview(agent_id, deps)
    typer.echo(f"# {p.agent_id} v{p.version} (fixture: {fixture})\n\n## instructions\n{p.instructions}\n")
    typer.echo(f"## user message\n{p.user_message or '(none)'}")


@agents_app.command("schema")
def agents_schema() -> None:
    """Regenerate specs/agent_definition.schema.json (YAML autocomplete in editors)."""
    from paperpath.agents.factory.schema import write_schema

    typer.echo(f"wrote {write_schema()}")


if __name__ == "__main__":
    app()


@dev_app.command("record-golden")
def dev_record_golden(
    topic: Annotated[str, typer.Argument(help="rcnn | diffusion | gnn | rlhf | nerf | all")],
    out: Annotated[Path, typer.Option("--out")] = Path("tests/backend/fixtures/golden_paths"),
) -> None:
    """Run a live build (OpenAlex route, no model steps) and freeze its traffic and vectors as a fixture."""
    import asyncio

    from paperpath.config import get_settings
    from paperpath.pathbuilder.golden import TOPICS, record

    topics = list(TOPICS) if topic == "all" else [topic]
    if any(t not in TOPICS for t in topics):
        raise typer.BadParameter(f"topic must be one of {', '.join(TOPICS)} or all")
    models = get_settings().home / "cache" / "models"
    for t in topics:
        fx = asyncio.run(record(t, out, models))
        bad = [c for c in fx["checks"] if not c[1]]
        typer.echo(
            f"{t}: {len(fx['responses'])} responses, {len(fx['vectors'])} vectors, "
            f"spine {len(fx['summary']['spine'])}, {len(fx['checks']) - len(bad)}/{len(fx['checks'])} checks pass"
        )
        for name, _, detail in bad:
            typer.echo(f"  FAIL  {name}  {detail}")


@dev_app.command("seed-habit")
def dev_seed_habit(days: Annotated[int, typer.Option("--days", min=7, max=400)] = 120) -> None:
    """Write plausible past days of focus points (through the real rollover) so Today has history."""
    from paperpath.db.connect import open_connection
    from paperpath.db.migrate import migrate
    from paperpath.services import streak

    s = get_settings()
    s.ensure_dirs()
    conn = open_connection(s.db_path)
    migrate(conn, db_path=s.db_path)
    with conn:
        streak.seed_history(conn, days)
        out = streak.summary(conn)
    typer.echo(f"seeded {days} days: streak {out['streak']['current']}, today's goal {out['goal']}")


@dev_app.command("fake-runpod")
def dev_fake_runpod(
    sshd_dir: Annotated[
        Path, typer.Argument(help="Folder of a running test sshd (tests/backend/fixtures/sshd.py)")
    ],
    pods_dir: Annotated[Path, typer.Argument(help="Where the fake pods' folders go")],
    port: Annotated[int, typer.Option("--port")] = 7990,
) -> None:
    """A local stand-in for RunPod's REST v2 API (pods are the test sshd). Never talks to RunPod."""
    from paperpath.runners import fake_runpod

    pods_dir.mkdir(parents=True, exist_ok=True)
    typer.echo(f"fake RunPod on http://127.0.0.1:{port}/v2 (key {fake_runpod.KEY})")
    fake_runpod.serve(port, sshd_dir.resolve(), str(pods_dir.resolve() / "{pod}"))


remind_app = typer.Typer(no_args_is_help=True, help="Daily reminder outside the browser (launchd / cron).")
app.add_typer(remind_app, name="remind")
LAUNCHD_LABEL = "dev.paperpath.remind"


def _remind_text() -> tuple[bool, str]:
    from paperpath.db.connect import open_connection
    from paperpath.db.migrate import migrate
    from paperpath.services import streak

    s = get_settings()
    s.ensure_dirs()
    conn = open_connection(s.db_path)
    migrate(conn, db_path=s.db_path)
    with conn:
        out = streak.summary(conn)
    if out["met"]:
        return (
            True,
            f"Today's goal is met ({out['points']:g} of {out['goal']} points). Streak: {out['streak']['current']}.",
        )
    return False, (
        f"{out['to_go']:g} points to go today (goal {out['goal']}). "
        f"Your streak is {out['streak']['current']} days."
    )


@remind_app.command("check")
def remind_check(
    notify: Annotated[bool, typer.Option("--notify", help="Show a desktop notification (macOS)")] = False,
) -> None:
    """Say how far today's goal is; with --notify, as a notification when it isn't met yet."""
    import subprocess
    import sys

    met, text = _remind_text()
    typer.echo(text)
    if notify and not met and sys.platform == "darwin":
        safe = text.replace("\\", "").replace('"', "'")
        subprocess.run(
            ["osascript", "-e", f'display notification "{safe}" with title "PaperPath"'], check=False
        )


def _plist(hour: int, minute: int) -> str:
    import os
    import sys
    from xml.sax.saxutils import escape

    env = "".join(
        f"<key>{k}</key><string>{escape(v)}</string>"
        for k, v in (("PAPERPATH_HOME", os.environ.get("PAPERPATH_HOME", "")),)
        if v
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>'
        f"<key>Label</key><string>{LAUNCHD_LABEL}</string>"
        "<key>ProgramArguments</key><array>"
        f"<string>{escape(sys.executable)}</string><string>-m</string><string>paperpath</string>"
        "<string>remind</string><string>check</string><string>--notify</string></array>"
        f"<key>StartCalendarInterval</key><dict><key>Hour</key><integer>{hour}</integer>"
        f"<key>Minute</key><integer>{minute}</integer></dict>"
        + (f"<key>EnvironmentVariables</key><dict>{env}</dict>" if env else "")
        + "</dict></plist>\n"
    )


@remind_app.command("install")
def remind_install(
    at: Annotated[str, typer.Option("--at", help="HH:MM, local time")] = "21:00",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Print what would be installed")] = False,
) -> None:
    """Remind you daily at --at if the goal isn't met: a launchd agent on macOS, a crontab line elsewhere."""
    import re
    import subprocess
    import sys

    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", at)
    if not m:
        raise typer.BadParameter("--at must be HH:MM")
    hour, minute = int(m.group(1)), int(m.group(2))
    if sys.platform != "darwin":
        line = f"{minute} {hour} * * * {sys.executable} -m paperpath remind check"
        typer.echo("Add this line with `crontab -e` (PaperPath doesn't edit your crontab):")
        typer.echo(line)
        return
    path = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
    body = _plist(hour, minute)
    if dry_run:
        typer.echo(f"would write {path}:")
        typer.echo(body)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    subprocess.run(["launchctl", "unload", str(path)], check=False, capture_output=True)
    subprocess.run(["launchctl", "load", str(path)], check=False)
    typer.echo(f"installed {path}: a reminder at {at} on days the goal isn't met")


@remind_app.command("uninstall")
def remind_uninstall() -> None:
    """Remove the launchd reminder (macOS)."""
    import subprocess
    import sys

    if sys.platform != "darwin":
        typer.echo("Remove the `paperpath remind check` line with `crontab -e`.")
        return
    path = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
    if not path.is_file():
        typer.echo("no reminder installed")
        return
    subprocess.run(["launchctl", "unload", str(path)], check=False, capture_output=True)
    path.unlink()
    typer.echo(f"removed {path}")


@spike_app.command("run")
def spike_run(
    provider: Annotated[
        list[str],
        typer.Option("--provider", "-p", help="claude_code[:model] | codex[:model] | ollama:<model>"),
    ],
    runs: Annotated[int, typer.Option("--runs")] = 10,
    probe: Annotated[list[str] | None, typer.Option("--probe", help="ping | structured | tools")] = None,
    out: Annotated[Path, typer.Option("--out")] = Path("docs/design/spike-a"),
) -> None:
    """Spike A: run the probe agents N times per provider and write a JSON report."""
    import asyncio

    from paperpath.spikes.spike_a import PROBES, render_table, run_spike

    path = asyncio.run(
        run_spike(_factory(), provider, runs, out, tuple(probe or PROBES), progress=typer.echo)
    )
    typer.echo(f"\nwrote {path}\n")
    typer.echo(render_table(path))


@spike_app.command("path")
def spike_path(
    topic: Annotated[str, typer.Argument(help="topic slug: rcnn | diffusion | gnn | rlhf | nerf")],
    out: Annotated[Path, typer.Option("--out")] = Path("docs/design/spike-b"),
    save: Annotated[bool, typer.Option("--save/--no-save", help="write the draft path to the DB")] = True,
) -> None:
    """Spike B: build a path for a golden topic, write it to the DB (draft) and an HTML report."""
    import asyncio

    from paperpath.config import get_settings
    from paperpath.db.session import Database
    from paperpath.ingest.arxiv import Arxiv
    from paperpath.ingest.http import CacheStore, ScholarlyHttp, credentials_from_prefs
    from paperpath.pathbuilder.builder import build, persist
    from paperpath.pathbuilder.checks import run_checks
    from paperpath.pathbuilder.report import render_report
    from paperpath.pathbuilder.score import Weights
    from paperpath.pathbuilder.source import scholar_for
    from paperpath.pathbuilder.topicspec import load_topicspec
    from paperpath.services import prefs

    spec_path = Path(__file__).parent / "spikes" / "topics" / f"{topic}.yaml"
    if not spec_path.exists():
        raise typer.BadParameter(f"no TopicSpec fixture {spec_path.name}")
    spec = load_topicspec(spec_path)
    settings = get_settings()
    settings.ensure_dirs()

    async def go() -> None:
        db = Database.open(settings.db_path)
        http = ScholarlyHttp(
            credentials_from_prefs(db), CacheStore(settings.db_path, settings.home / "cache" / "http")
        )
        try:
            with db.read() as c:
                w = Weights.from_pref(prefs.get_pref(c, "ranking_weights"))
            res = await build(
                spec, scholar_for(http, settings.home), Arxiv(http), weights=w, progress=typer.echo
            )
            if save:
                async with db.write() as c:
                    pid = persist(c, res)
                typer.echo(f"saved draft path {pid}")
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{topic}.html").write_text(render_report(res))
            typer.echo(f"wrote {out / (topic + '.html')}  (http: {http.stats})")
            for name, ok, detail in run_checks(res):
                typer.echo(f"  {'PASS' if ok else 'FAIL'}  {name}  {detail}")
        finally:
            await http.aclose()
            db.close()

    asyncio.run(go())


@app.command()
def doctor(
    probe: Annotated[
        bool, typer.Option("--probe/--no-probe", help="ping Claude Code (one tiny call)")
    ] = True,
) -> None:
    """Check keys, AI tools, Ollama, disk and accelerators; print a fix for each problem."""
    import asyncio

    from paperpath.config import get_settings
    from paperpath.db.session import Database
    from paperpath.services import doctor as doc
    from paperpath.services import prefs, secrets

    settings = get_settings()
    settings.ensure_dirs()
    db = Database.open(settings.db_path)
    with db.read() as c:
        email = prefs.get_pref(c, "openalex_email")
    db.close()

    async def claude_probe() -> bool:
        from paperpath.agents.deps import Input, ProbeDeps
        from paperpath.llm.claude_code import ClaudeCodeModel

        run = await _factory().run(
            "probe_ping", ProbeDeps(input=Input(question="pineapple")), model=ClaudeCodeModel()
        )
        return "pineapple" in str(run.output).lower()

    checks = asyncio.run(
        doc.run_all(
            settings,
            s2_key=secrets.get_secret(secrets.S2_API_KEY),
            openalex_email=email,
            openalex_key=bool(secrets.get_secret(secrets.OPENALEX_API_KEY)),
            claude_probe=claude_probe if probe else None,
        )
    )
    marks = {"ok": "✓", "warn": "!", "fail": "✗"}
    for ch in checks:
        typer.echo(f" {marks[ch.level]} {ch.name:22} {ch.detail}" + (f"\n   → {ch.hint}" if ch.hint else ""))
    if any(ch.level == "fail" for ch in checks):
        raise typer.Exit(1)
