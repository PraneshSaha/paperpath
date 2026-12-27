"""Generate a PaperPath DB at heavy-user scale from the REAL migrations (sql/migrations).

    uv run python -m tests.perf.generate OUT.db [--scale 1.0]

scale=1.0 is the stress-test profile (≈3 years of a heavy user, see docs/design/db-stress-test.md);
CI uses 0.1. All inserts use named columns, so a schema change that breaks the generator fails loudly.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import struct
import time
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path

from paperpath.db.connect import open_connection
from paperpath.db.migrate import migrate

BASE = dict(
    papers=60000,
    cites=1_500_000,
    files=2500,
    chunks_per_file=100,
    vec_files=1000,
    sections_per_file=15,
    bib_per_file=40,
    concepts=15000,
    pc=120000,
    cedges=50000,
    paths=150,
    nodes_per_path=15,
    pool_per_path=300,
    annotations=60000,
    threads=12000,
    entries_per_thread=12,
    quizzes=2500,
    qpq=7,
    cards=25000,
    rlogs=250000,
    activity=400000,
    days=1100,
    jobs=6000,
    job_events=600000,
    agent_runs=120000,
    http=80000,
    exercises=400,
    runs_per_workspace=6,
)
WORDS = [
    "region",
    "proposal",
    "convolutional",
    "feature",
    "map",
    "pooling",
    "anchor",
    "bounding",
    "box",
    "regression",
    "detector",
    "transformer",
    "attention",
    "query",
    "matching",
    "loss",
    "training",
    "inference",
    "backbone",
    "pyramid",
    "scale",
    "object",
    "instance",
    "mask",
    "segmentation",
    "classification",
    "softmax",
    "gradient",
    "network",
    "layer",
    "image",
    "dataset",
    "benchmark",
    "accuracy",
    "precision",
    "recall",
]
NOW = "2026-11-24T10:00:00Z"

# Fixed ids the query registry refers to (exist at every scale >= 0.01)
PATH = "P000000000000005"
PAPER = 10
FILE = 10
CARD = "R000000000000010"
THREAD = "T000000000000010"
CONV = "C000000000000010"
JOB = "J000000000000010"
QUIZ = "Q000000000000010"
QSESSION = "QS000000000000010"
WORKSPACE = "W000000000000003"


def build(out: Path, scale: float = 1.0, seed: int = 42) -> dict[str, float]:
    n = {k: max(1, int(v * scale)) for k, v in BASE.items()}
    n["files"] = max(n["files"], 20)
    n["vec_files"] = min(max(n["vec_files"], 20), n["files"])
    n["threads"] = max(n["threads"], 20)
    n["paths"] = max(n["paths"], 10)
    n["papers"] = max(n["papers"], 20000)  # path/concept sampling needs a real pool
    rnd = random.Random(seed)

    def text(k: int) -> str:
        return " ".join(rnd.choice(WORDS) for _ in range(k))

    def ulid(i: int, prefix: str) -> str:
        return f"{prefix}{i:015d}"

    def ts(day: int, sec: int = 0) -> str:
        d = dt.datetime(2024, 1, 1, tzinfo=dt.UTC) + dt.timedelta(days=day % 1060, seconds=sec % 86400)
        return d.strftime("%Y-%m-%dT%H:%M:%SZ")

    def dayname(d: int) -> str:
        return (dt.date(2023, 12, 1) + dt.timedelta(days=d)).isoformat()

    if out.exists():
        out.unlink()
    c = open_connection(out)
    migrate(c)
    c.execute("PRAGMA foreign_keys=OFF")  # bulk load; integrity is by construction
    c.execute("BEGIN")
    t0 = time.time()

    def insd(table: str, rows: Sequence[Mapping[str, object]]) -> None:
        if not rows:
            return
        keys = list(rows[0])
        c.executemany(
            f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
            [tuple(r[k] for k in keys) for r in rows],
        )

    # library ------------------------------------------------------------------------------------
    papers = []
    for i in range(1, n["papers"] + 1):
        t = text(9).title()
        papers.append(
            dict(
                id=i,
                s2_id=f"s2{i:08x}",
                arxiv_id=f"{1100 + i % 1400}.{i:05d}" if i % 3 else None,
                doi=f"10.1/{i}" if i % 2 else None,
                openalex_id=f"W{i}",
                title=t,
                abstract=text(120),
                year=2000 + i % 26,
                venue="CVPR",
                authors_json='["A","B"]',
                citation_count=int(rnd.paretovariate(1.2) * 10),
                influential_citation_count=rnd.randint(0, 50),
                tldr=text(20),
                fields_json="[]",
                metadata_fetched_at=NOW,
                created_at=ts(i),
                updated_at=ts(i),
                title_norm=t.lower(),
                is_in_library=int(i <= n["files"]),
            )
        )
    insd("papers", papers)
    del papers
    seen: set[tuple[int, int]] = set()
    cites = []
    while len(cites) < n["cites"]:
        a = rnd.randint(2, n["papers"])
        b = min(a - 1, int(rnd.paretovariate(0.9)) if rnd.random() < 0.5 else rnd.randint(1, a - 1))
        if b < 1 or (a, b) in seen:
            continue
        seen.add((a, b))
        cites.append(dict(citing_id=a, cited_id=b, is_influential=int(rnd.random() < 0.1)))
    insd("citations", cites)
    del seen, cites

    cpf = n["chunks_per_file"]
    insd(
        "paper_files",
        [
            dict(
                id=i,
                paper_id=i,
                path=f"/lib/{i}.pdf",
                source=rnd.choice(["managed", "watched", "upload"]),
                sha256=f"{i:064x}",
                size=10**6,
                page_count=12,
                parse_status="parsed",
                parsed_at=NOW,
                created_at=ts(i, i),
                chunk_lo=(i - 1) * cpf + 1,
                chunk_hi=i * cpf,
            )
            for i in range(1, n["files"] + 1)
        ],
    )
    sections, chunks, bibs = [], [], []
    cid = 0
    for f in range(1, n["files"] + 1):
        for s in range(n["sections_per_file"]):
            sections.append(
                dict(
                    id=f"F{f}S{s:02d}",
                    paper_file_id=f,
                    idx=s,
                    title=text(3),
                    level=1,
                    page_start=s,
                    page_end=s + 1,
                )
            )
        for k in range(cpf):
            cid += 1
            chunks.append(
                dict(
                    id=cid,
                    paper_file_id=f,
                    section_id=f"F{f}S{k * n['sections_per_file'] // cpf:02d}",
                    page=1 + k // 9,
                    text=text(60),
                )
            )
        for b in range(n["bib_per_file"]):
            bibs.append(
                dict(
                    id=f"F{f}B{b:02d}",
                    paper_file_id=f,
                    marker=f"[{b + 1}]",
                    raw_text=text(12),
                    resolved_paper_id=rnd.randint(1, n["papers"]),
                    dest_page=9,
                    confidence=0.9,
                )
            )
    insd("sections", sections)
    insd("chunks", chunks)  # trigger keeps chunks_fts in sync
    insd("bib_entries", bibs)

    def vec() -> bytes:
        return struct.pack("384f", *[rnd.uniform(-1, 1) for _ in range(384)])

    batch = []
    for ch in chunks:
        if ch["paper_file_id"] > n["vec_files"]:  # type: ignore[operator]
            break
        batch.append((ch["id"], vec(), ch["paper_file_id"]))
        if len(batch) == 5000:
            c.executemany("INSERT INTO vec_chunks(rowid, embedding, paper_file_n) VALUES (?,?,?)", batch)
            batch = []
    if batch:
        c.executemany("INSERT INTO vec_chunks(rowid, embedding, paper_file_n) VALUES (?,?,?)", batch)
    c.executemany(
        "INSERT INTO vec_library_papers(rowid, embedding) VALUES (?,?)",
        [
            (i, struct.pack("768f", *[rnd.uniform(-1, 1) for _ in range(768)]))
            for i in range(1, n["files"] + 1)
        ],
    )
    del chunks, sections, bibs

    # concepts -----------------------------------------------------------------------------------
    insd(
        "concepts",
        [
            dict(id=i, name=f"concept {i}", aliases_json="[]", description=text(15), created_at=NOW)
            for i in range(1, n["concepts"] + 1)
        ],
    )
    seen3: set[tuple[int, int, str]] = set()
    pcs = []
    while len(pcs) < n["pc"]:
        k = (
            rnd.randint(1, 15000),
            rnd.randint(1, n["concepts"]),
            rnd.choice(["introduces", "uses", "improves"]),
        )
        if k not in seen3:
            seen3.add(k)
            pcs.append(dict(paper_id=k[0], concept_id=k[1], role=k[2], evidence=text(8)))
    insd("paper_concepts", pcs)
    seen2: set[tuple[int, int]] = set()
    ces = []
    while len(ces) < n["cedges"]:
        a, b = rnd.randint(1, n["concepts"]), rnd.randint(1, n["concepts"])
        if a != b and (a, b) not in seen2:
            seen2.add((a, b))
            ces.append(dict(src=a, dst=b, kind="prerequisite", weight=1.0))
    insd("concept_edges", ces)
    insd(
        "concept_mastery",
        [
            dict(concept_id=i, mastery=rnd.random(), n_obs=3, updated_at=NOW)
            for i in range(1, n["concepts"] // 3)
        ],
    )

    # jobs & paths ------------------------------------------------------------------------------
    insd(
        "jobs",
        [
            dict(
                id=ulid(i, "J"),
                kind=rnd.choice(["path_build", "parse", "download", "impl_run"]),
                status="succeeded" if i % 500 else "running",
                progress=1.0,
                stage="done",
                payload_json="{}",
                result_json="{}",
                created_at=ts(i),
                started_at=ts(i),
                ended_at=ts(i),
            )
            for i in range(n["jobs"])
        ],
    )
    paths = [
        dict(
            id=ulid(i, "P"),
            title=f"Path {i}",
            input_kind="text",
            input_json="{}",
            depth="standard",
            topic_spec_json="{}",
            status=rnd.choice(["ready", "ready", "completed", "archived"]),
            build_job_id=ulid(i, "J"),
            created_at=ts(i * 7),
            updated_at=ts(i * 7),
        )
        for i in range(n["paths"])
    ]
    insd("paths", paths)
    nodes, edges, pool = [], [], []
    for p in paths:
        ids = rnd.sample(range(1, 15000), n["nodes_per_path"])
        for k, pid in enumerate(ids):
            nodes.append(
                dict(
                    id=f"{p['id']}N{k:02d}",
                    path_id=p["id"],
                    paper_id=pid,
                    kind="paper",
                    stage_idx=k // 4,
                    stage_title="s",
                    order_idx=k,
                    is_on_spine=int(k % 4 != 3),
                    is_anchor=0,
                    rationale=text(30),
                    focus_json="{}",
                    score_breakdown_json='{"total":0.5}',
                    implementability="full",
                    is_impl_override=0,
                    status=rnd.choice(["done", "available", "locked"]),
                )
            )
            if k:
                edges.append(
                    dict(
                        path_id=p["id"], src=f"{p['id']}N{k - 1:02d}", dst=f"{p['id']}N{k:02d}", kind="spine"
                    )
                )
            if k > 1:
                edges.append(
                    dict(
                        path_id=p["id"], src=f"{p['id']}N{k - 2:02d}", dst=f"{p['id']}N{k:02d}", kind="bridge"
                    )
                )
        for pid in rnd.sample(range(1, n["papers"]), n["pool_per_path"]):
            pool.append(
                dict(
                    path_id=p["id"],
                    paper_id=pid,
                    score=rnd.random(),
                    score_breakdown_json="{}",
                    is_selected=0,
                    reason=text(10),
                )
            )
    insd("path_nodes", nodes)
    insd("path_edges", edges)
    insd("candidate_pool", pool)

    # reading & conversations -------------------------------------------------------------------
    lib = list(range(1, n["files"] + 1))
    insd(
        "annotations",
        [
            dict(
                id=ulid(i, "A"),
                paper_id=rnd.choice(lib),
                anchor_sha="sha",
                kind="highlight",
                color="key",
                page=rnd.randint(1, 12),
                rects_json="[]",
                quote_exact=text(15),
                is_orphaned=0,
                created_at=ts(i),
                updated_at=ts(i),
            )
            for i in range(n["annotations"])
        ],
    )
    ept = n["entries_per_thread"]
    msg = json.dumps([{"kind": "request", "parts": [{"part_kind": "user-prompt", "content": text(200)}]}])
    insd(
        "conversations",
        [
            dict(
                conversation_id=ulid(i, "C"),
                lineage_id=ulid(i, "C"),
                head_id=ulid(i * ept + ept - 1, "E"),
                scope="thread",
                title="t",
                usage_json="{}",
                branches_json="[]",
                revision="r1",
                format_version=1,
                updated_at=ts(i),
            )
            for i in range(n["threads"])
        ],
    )
    insd(
        "conversation_entries",
        [
            dict(
                id=ulid(i, "E"),
                lineage_id=ulid(i // ept, "C"),
                parent_id=ulid(i - 1, "E") if i % ept else None,
                kind="message",
                message_json=msg,
                created_at=ts(i),
            )
            for i in range(n["threads"] * ept)
        ],
    )
    insd(
        "threads",
        [
            dict(
                id=ulid(i, "T"),
                paper_id=rnd.choice(lib),
                path_id=rnd.choice(paths)["id"],
                title="t",
                conversation_id=ulid(i, "C"),
                created_at=ts(i),
                updated_at=ts(i),
            )
            for i in range(n["threads"])
        ],
    )
    insd(
        "thread_turn_refs",
        [
            dict(entry_id=ulid(i * ept + k, "E"), thread_id=ulid(i, "T"), refs_json="[]")
            for i in range(n["threads"])
            for k in range(1, ept, 2)
        ],
    )
    insd(
        "reading_progress",
        [dict(paper_id=p, last_page=3, max_page=9, pages_seen_json="[]") for p in lib],
    )
    # M15 focus slots: 200k over 50 primary papers whatever the scale (a year at 2 h a day is under 200k)
    per = 4000
    insd(
        "focus_slots",
        [
            dict(
                slot=1_700_000_000 // 15 + j * per + k,
                paper_id=lib[j],
                experiment_id=None,
                pass_no=1 + k * 5 // per,
                surface="read" if k % 3 else "passes",
                source="live",
            )
            for j in range(min(50, len(lib)))
            for k in range(per)
        ],
    )

    # quizzes & review --------------------------------------------------------------------------
    insd(
        "quizzes",
        [
            dict(
                id=ulid(i, "Q"),
                path_node_id=nodes[i]["id"] if i < len(nodes) else None,  # one exercise per node
                paper_id=nodes[i % len(nodes)]["paper_id"],
                kind="paper",
                status="graded",
                score=rnd.random(),
                created_at=ts(i),
                completed_at=ts(i),
            )
            for i in range(n["quizzes"])
        ],
    )
    qpq = n["qpq"]
    insd(
        "quiz_questions",
        [
            dict(
                id=ulid(i, "QQ"),
                quiz_id=ulid(i // qpq, "Q"),
                idx=i % qpq,
                qtype="mcq",
                prompt=text(20),
                options_json="[]",
                answer_key_json="{}",
                rubric="",
                concept_id=rnd.randint(1, n["concepts"]),
                source_page=2,
            )
            for i in range(n["quizzes"] * qpq)
        ],
    )
    ns = int(n["quizzes"] * 1.4)
    insd(
        "quiz_sessions",
        [
            dict(
                id=ulid(i, "QS"),
                quiz_id=ulid(i % n["quizzes"], "Q"),
                attempt_no=1 + i // n["quizzes"],
                score=rnd.random(),
                started_at=ts(i),
                submitted_at=ts(i),
            )
            for i in range(ns)
        ],
    )
    insd(
        "quiz_attempts",
        [
            dict(
                id=ulid(i, "QA"),
                session_id=ulid(i // qpq, "QS"),
                question_id=ulid(i % (n["quizzes"] * qpq), "QQ"),
                response=text(30),
                score=rnd.random(),
                feedback=text(20),
                graded_at=ts(i),
            )
            for i in range(ns * qpq)
        ],
    )
    insd(
        "review_cards",
        [
            dict(
                id=ulid(i, "R"),
                source_kind="quiz",
                source_id=f"q{i}",  # one card per source (uq_review_cards_source)
                concept_id=rnd.randint(1, n["concepts"]),
                front=text(20),
                back=text(40),
                fsrs_json="{}",
                due_at=dayname(rnd.randint(0, 1200)) + "T00:00:00Z",
                is_suspended=int(rnd.random() < 0.05),
                created_at=ts(i),
            )
            for i in range(n["cards"])
        ],
    )
    insd(
        "review_logs",
        [
            dict(
                id=ulid(i, "RL"),
                card_id=ulid(rnd.randrange(n["cards"]), "R"),
                rating="good",
                response=text(20),
                grade=rnd.random(),
                reviewed_at=ts(i),
            )
            for i in range(n["rlogs"])
        ],
    )

    # implementation ----------------------------------------------------------------------------
    insd(
        "runners",
        [
            dict(
                id=f"RN{k}",
                kind=kind,
                name=kind,
                config_json="{}",
                is_default=0,
                is_archived=0,
                created_at=NOW,
            )
            for k, kind in enumerate(["ssh", "runpod"], start=1)  # "local" comes from migration 0005
        ],
    )
    insd(
        "impl_exercises",
        [
            dict(
                id=ulid(i, "X"),
                path_node_id=nodes[i]["id"] if i < len(nodes) else None,  # one exercise per node
                paper_id=nodes[i % len(nodes)]["paper_id"],
                spec_md=text(80),
                levels_json="[]",
                files_json="[]",
                tests_json="[]",
                solution_json="[]",
                requirements_json="[]",
                is_validated=1,
                created_at=ts(i),
            )
            for i in range(n["exercises"])
        ],
    )
    insd(
        "impl_workspaces",
        [
            dict(
                id=ulid(i, "W"),
                exercise_id=ulid(i, "X"),
                dir_path=f"/ws/{i}",
                level_status_json="{}",
                updated_at=ts(i),
            )
            for i in range(n["exercises"])
        ],
    )
    insd(
        "impl_runs",
        [
            dict(
                id=ulid(i, "IR"),
                workspace_id=ulid(i // n["runs_per_workspace"], "W"),
                runner_id=f"RN{i % 3}" if i % 3 else "local",
                level=1,
                status="succeeded" if i % 97 else "running",
                cmd_json="[]",
                created_at=ts(i),
                started_at=ts(i),
                ended_at=ts(i),
            )
            for i in range(n["exercises"] * n["runs_per_workspace"])
        ],
    )

    # habit -------------------------------------------------------------------------------------
    insd(
        "activity_events",
        [
            dict(
                id=ulid(i, "V"),
                ts=dayname(int(i * n["days"] / n["activity"])) + "T10:00:00Z",
                day=dayname(int(i * n["days"] / n["activity"])),
                utc_offset_min=330,
                kind="reading_minute",
                points=1.0,
                idempotency_key=f"hb:{i}",
                paper_id=rnd.choice(lib),
            )
            for i in range(n["activity"])
        ],
    )
    insd(
        "daily_stats",
        [
            dict(
                day=dayname(d),
                utc_offset_min=330,
                points=rnd.uniform(5, 40),
                goal=25,
                is_met=int(rnd.random() < 0.7),
                is_freeze_used=0,
            )
            for d in range(n["days"])
        ],
    )

    # system ------------------------------------------------------------------------------------
    insd(
        "providers",
        [
            dict(
                id="pv-claude",
                kind="claude_code",
                name="Claude Code",
                is_default=1,
                created_at=NOW,
                updated_at=NOW,
            ),
            dict(
                id="pv-ollama",
                kind="ollama",
                name="Ollama",
                model="qwen3:1.7b",
                is_default=0,
                created_at=NOW,
                updated_at=NOW,
            ),
        ],
    )
    insd("role_routing", [dict(role="reader_qa", provider_id="pv-ollama")])
    insd(
        "job_events",
        [
            dict(
                id=ulid(i, "JE"),
                job_id=ulid(i % n["jobs"], "J"),
                ts=ts(i),
                level="info",
                message=text(10),
                data_json="{}",
            )
            for i in range(n["job_events"])
        ],
    )
    insd(
        "agent_runs",
        [
            dict(
                id=ulid(i, "AR"),
                agent=rnd.choice(["reader_qa", "quiz_gen", "quiz_grade", "concept", "pedagogy"]),
                agent_version=1,
                role="r",
                provider_id="pv-claude",
                model="m",
                status="ok",
                input_tokens=1000,
                output_tokens=300,
                cost_usd=0.0,
                duration_ms=3000,
                created_at=ts(i, i),
            )
            for i in range(n["agent_runs"])
        ],
    )
    raw = json.dumps({"events": [text(30) for _ in range(10)]}).encode()
    comp = zlib.compress(raw, 6)
    insd(
        "agent_run_traces",
        [
            dict(run_id=ulid(i, "AR"), trace_zlib=comp, raw_bytes=len(raw), created_at=ts(i, i))
            for i in range(n["agent_runs"])
        ],
    )
    body = json.dumps({"data": [text(40) for _ in range(5)]})
    insd(
        "http_cache",
        [
            dict(
                key=f"s2:/paper/{i}",
                source="s2",
                body_json=body,
                status=200,
                fetched_at=ts(i),
                ttl_s=604800,
                expires_at=ts(i + 7),
            )
            for i in range(n["http"])
        ],
    )
    c.execute("COMMIT")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("ANALYZE")
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    return {"build_s": round(time.time() - t0, 1), "db_mb": round(out.stat().st_size / 2**20)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--scale", type=float, default=1.0)
    a = ap.parse_args()
    print(json.dumps(build(a.out, a.scale)))
