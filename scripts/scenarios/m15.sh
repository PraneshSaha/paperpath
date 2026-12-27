#!/bin/zsh
# M15 acceptance scenarios (docs/phases/M15.md §15.4, §15.6.7, §15.7.8): learning speed, experiment milestones
# and experiments per path, driven through a real, headed browser on the synthetic scholar with the fake model.
# Usage: m15.sh <section>   up S B L T X P A down
#   up/down  the scratch server (its own home, port and static build: never the live app)
#   S setup: a finalised topic path, its first landmark's PDF, two primary papers, an old experiment
#   B the one-time backfill at boot: reader events (one on a deleted paper) and done passes seeded with the server
#     stopped; after boot the passes page shows pass times and a reading-only pass; Today lists the paper
#   L live beats: typing in the wide view grows the current pass; hidden tab doesn't; Mark done moves the next
#     beat to the next pass; experiment time counts toward the paper from pass 4 only; two surfaces, one slot
#   T four seeded papers: per-pass medians and first 3 → latest 3; a pass with one paper shows values only
#   X experiment milestones (§15.6.7): not yet ×3, unchanged save, changed save, the notice's install alone,
#     a cell run, done / reopen / done, dropped, the seeded old experiment's "not recorded"
#   P experiments per path (§15.7.8): two paths sharing a paper, No path, SSE done/reopen, dropped, the
#     finished-paper flag and its drawer, a cell run moving planned → running, archive
#   A alignment at 1280 and 390 px
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR, WORK, STATIC (a `make build-frontend-to OUT=` build), PDFS, BASE.
set -u
HERE=${0:A:h}
ROOT=${HERE:h:h}
: ${BASE:=http://127.0.0.1:7925}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const speed=async()=>(await api('/learning-speed')).body;
const ptime=async(id)=>(await api('/papers/'+id+'/passes')).body.time;
const exp=async(id)=>(await api('/experiments/'+id)).body;
const ms=(id)=>q('[data-testid='+id+']')?.dataset.state;
const spill=()=>{const out=[]; for(const c of qa('[data-testid=learning-speed],[data-testid=milestones],[data-testid=path-experiments],[data-testid=pass-timeline]')){const r=c.getBoundingClientRect(); for(const x of c.querySelectorAll('*')){const b=x.getBoundingClientRect(); if(b.width>0 && b.right>r.right+1 && getComputedStyle(x).position!=='fixed' && !x.closest('.overflow-auto,.overflow-x-auto,[class*=overflow-hidden],.truncate')) out.push(x.tagName+'.'+String(x.className).slice(0,30));}} return out;};"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() { sqlite3 "$DB" "$1"; }
jget() { python3 -c "import sys,json; d=json.load(sys.stdin); print(eval('d'+sys.argv[1]))" "$1"; }
P1() { sql "select id from paths where status='active' order by created_at limit 1"; }
P2() { sql "select id from paths where status='active' order by created_at limit 1 offset 1"; }
ANCHOR() { sql "select paper_id from path_nodes where path_id='$(P1)' and is_anchor=1 order by order_idx limit 1 offset $1"; }
PA() { ANCHOR 0; }
PB() { ANCHOR 1; }
EXPN() { sql "select id from experiments where deleted_at is null and title='$1' limit 1"; }
slots() { sql "select count(*) from focus_slots where $1"; }

server_up() {
  [ -n "${STATIC:-}" ] || { echo "  (STATIC not set: refusing to serve the live static folder)"; return 1; }
  mkdir -p $HOMEDIR $WORK/wheels
  [ -n "$(ls $WORK/wheels 2>/dev/null)" ] || (cd $ROOT && uv run python -m tests.backend.fixtures.ppzq_wheels $WORK/wheels >/dev/null)
  (cd "$ROOT" && env PYTHONPATH=$ROOT PAPERPATH_HOME=$HOMEDIR PAPERPATH_DEV=1 PAPERPATH_SCHOLAR=synthetic PAPERPATH_STATIC_DIR=$STATIC \
    PYTHON_KEYRING_BACKEND=tests.backend.fixtures.file_keyring.FileKeyring PP_TEST_KEYRING=$WORK/keyring.json \
    UV_OFFLINE=1 UV_CACHE_DIR=$WORK/uvcache UV_FIND_LINKS=$WORK/wheels \
    nohup uv run paperpath serve --port ${BASE##*:} >> $WORK/server.log 2>&1 & echo $! > $WORK/server.pid)
  for i in $(seq 1 60); do curl -s $BASE/api/health >/dev/null && return 0; sleep 1; done; echo "  (server didn't start)"
}
server_down() {
  [ -s "$WORK/server.pid" ] || return 0
  local p=$(cat "$WORK/server.pid"); pkill -TERM -P $p 2>/dev/null; kill -TERM $p 2>/dev/null
  for i in $(seq 1 30); do curl -s $BASE/api/health >/dev/null || break; sleep 0.5; done
  : > "$WORK/server.pid"
}

# a notebook in experiment $1 whose env is this repo's python (it has ipykernel), so nothing is installed
nb_ready() {
  local e=$1 rel h
  rel=$(apiSh POST /experiments/$e/notebooks '{"name":"explore"}' | jget "['path']")
  h=$(apiSh GET /experiments/$e | jget "['nb_env']['hash']")
  mkdir -p $HOMEDIR/envs/$h/bin
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$ROOT/.venv/bin/python" > $HOMEDIR/envs/$h/bin/python; chmod 755 $HOMEDIR/envs/$h/bin/python
  sql "update impl_envs set status='ready' where hash='$h'"
  echo $rel
}
kernel_up() {  # kernel_up EID REL: start a kernel and wait for idle
  apiSh POST "/experiments/$1/notebook/kernel?path=$2" >/dev/null
  for i in $(seq 1 60); do [ "$(apiSh GET "/experiments/$1/notebook?path=$2" | jget "['kernel']['status']" 2>/dev/null)" = idle ] && return 0; sleep 1; done; return 1
}
kernel_down() { apiSh POST "/experiments/$1/notebook/kernel/stop?path=$2" >/dev/null; }
first_cell() { apiSh GET "/experiments/$1/notebook?path=$2" | jget "['cells'][0]['id']"; }
# beat for $1 seconds: real key presses into the focused page every 5 s (the idle rule needs input)
keep_busy() { local n=$(( $1 / 5 )) i; for i in $(seq 1 $n); do $AB press Shift >/dev/null 2>&1; sleep 5; done; }

case $SEC in
up) server_up; echo "up: $BASE home=$HOMEDIR" ;;
down) server_down ;;

S)  # setup through the API: fake model, a finalised path, the first landmark's PDF, two primary papers
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jget "['id']")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$(PA)/upload >/dev/null
  apiSh PUT /paths/$P/primary/$(PA) '{"value":true}' >/dev/null
  apiSh PUT /paths/$P/primary/$(PB) '{"value":true}' >/dev/null
  apiSh POST /experiments '{"title":"Old seeded run","paper_ids":[]}' >/dev/null
  n=$(sql "select count(*) from path_primary where path_id='$P' and is_primary=1")
  shcheck S1 "setup: an active path, two primary papers, the first with its PDF, an old experiment" $([ "$n" = 2 ] && [ -n "$(EXPN 'Old seeded run')" ] && echo 1 || echo 0) "path $P · primary $(PA), $(PB)"
  ;;

B)  # the one-time backfill: seed what an older install had, then boot as M15's first boot
  A=$(PA) E=$(EXPN 'Old seeded run')
  server_down
  cat > $WORK/seed_b.py <<'PY'
import sqlite3, sys, time
from datetime import UTC, datetime
db, pa, eid = sys.argv[1], int(sys.argv[2]), sys.argv[3]
c = sqlite3.connect(db)
iso = lambda t: datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")
t0 = int(time.time()) - 3 * 86400
ev = [(t0 + 20 * i, pa) for i in range(60)]                      # pass 1: 20 min of reading
ev += [(t0 + 86400 + 20 * i, pa) for i in range(30)]             # pass 2: 10 min, a day later (current)
ev += [(t0 + 600, 987654)]                                       # a paper merged away: no FK, skipped
for i, (t, p) in enumerate(ev):
    c.execute("INSERT INTO activity_events(id, ts, day, kind, points, idempotency_key, paper_id) VALUES (?,?,?,?,?,?,?)",
              (f"seed-{i}", iso(t), iso(t)[:10], "read", 0.25, f"seed-{i}", p))
c.execute("INSERT INTO pass_progress(paper_id, pass_no, done_at) VALUES (?, 1, ?)", (pa, iso(t0 + 1500)))
for k in ("p1.problem", "p1.hypothesis", "p1.contribution"):  # written long after the reading: wide view, untimed
    c.execute("INSERT OR REPLACE INTO pass_answers(paper_id, question_key, text, updated_at) VALUES (?,?,?,?)", (pa, k, "seeded", iso(t0 + 7200)))
c.execute("INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, idle_timeout_s, started_at) "
          "VALUES ('nbs-00000000beef', ?, 'old.ipynb', 'local', 'local', 'ended', 'h', 600, ?)", (eid, iso(t0 + 3600)))
c.execute("INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at) VALUES ('nbs-00000000beef', 1, 1, 'b', 'c1', 'ok', ?)",
          (iso(t0 + 3700),))
c.execute("DELETE FROM focus_slots")
c.execute("DELETE FROM settings WHERE key IN ('focus_backfill_v1', 'focus_recording_from')")  # as before M15's first boot
c.commit()
print(iso(t0 + 3700))
PY
  REQ_AT=$(uv run --project $ROOT python $WORK/seed_b.py $DB $A $E)
  server_up
  shcheck B1 "boot backfills reader slots once, skipping the event on a deleted paper" $([ "$(slots "source='backfill' and paper_id=$A")" = 90 ] && [ "$(slots "paper_id=987654")" = 0 ] && echo 1 || echo 0) "$(slots "source='backfill'") backfilled slots"
  go "/read/$A/passes"; sleep 3
  check B2 "the passes page: the paper-time line, a timeline with pass 1 done and reading only, pass 2 in progress" '
    await waitFor(()=>q("[data-testid=pass-timeline] [data-testid=tl-2]")); const t1=txt("[data-testid=tl-1]"), t2=txt("[data-testid=tl-2]"), line=txt("[data-testid=paper-time]");
    const t=await ptime('"$A"');
    return [t.passes[0].state==="done" && t.passes[0].partial && t.passes[0].active_s===60*15 && t.passes[1].state==="current" && t.passes[1].active_s===30*15 && /reading only/.test(t1) && /so far/.test(t2) && /so far/.test(line), "tl-1: "+t1+" · tl-2: "+t2+" · "+line];'
  check B3 "the rail shows each pass's time" 'const r=qa(".sp-rail-time").map(x=>norm(x.innerText)); return [r.length>=2 && r[0]==="15 min", r.join(" | ")];'
  shot B-passes-1280
  go /; sleep 3
  check B4 "Today: the Learning speed card lists the paper, pass 2 in progress, and says pass 1 is reading only" '
    await waitFor(()=>q("[data-testid=learning-speed] [data-testid=speed-bars]")); const s=await speed(); const now=txt("[data-testid=speed-now]");
    return [s.papers.some(p=>p.paper_id==='"$A"') && /Pass 2/.test(now) && /reading only/.test(txt("[data-testid=speed-few]")) && /reading only/.test(txt("[data-testid=trend-1]")), now+" · "+txt("[data-testid=speed-few]").slice(0,90)];'
  shot B-today-1280
  check B5 "the seeded old experiment: first run from its cell request, coding not recorded, status running" '
    const e=await exp("'"$E"'"); return [e.milestones.first_run_at && Date.parse(e.milestones.first_run_at)===Date.parse("'"$REQ_AT"'") && e.milestones.first_run_kind==="cell" && !e.milestones.coding_at && e.milestones.not_recorded.includes("coding") && e.status==="running", JSON.stringify([e.milestones.first_run_at, e.milestones.not_recorded, e.status])];'
  go "/journal/$E"; sleep 3
  check B6 "its strip reads Started coding unknown (not recorded), First run on (notebook cell)" '
    await waitFor(()=>q("[data-testid=milestones]")); return [ms("ms-coding")==="unknown" && ms("ms-run")==="on" && /not recorded/.test(txt("[data-testid=milestones]")) && /notebook cell/.test(txt("[data-testid=ms-run]")), txt("[data-testid=milestones]").slice(0,160)];'
  shot B-old-experiment
  ;;

L)  # live beats through the wide view and an experiment page
  A=$(PA)
  go "/read/$A/passes"; sleep 3
  check L0 "the wide view is visible (beats need a visible, focused tab; L1 shows they land)" 'return [document.visibilityState==="visible", document.visibilityState];'
  before=$(slots "paper_id=$A and pass_no=2 and source='live'")
  js 'const ta=qa("textarea").find(t=>t.offsetParent); ta?.focus(); return !!ta;' >/dev/null
  keep_busy 35
  after=$(slots "paper_id=$A and pass_no=2 and source='live'")
  shcheck L1 "typing in the wide view for ~35 s adds passes-surface slots to the current pass (2)" $([ $(( after - before )) -ge 2 ] && echo 1 || echo 0) "$before → $after live slots on pass 2"
  check L2 "the page shows the grown time without a reload (rail and timeline)" '
    const t=await ptime('"$A"'); await waitFor(()=>txt("[data-testid=tl-2]").includes(String(Math.round(t.passes[1].active_s/60))),70000);
    return [txt("[data-testid=tl-2]").includes(Math.round(t.passes[1].active_s/60)+" min"), txt("[data-testid=tl-2]")+" · api "+t.passes[1].active_s+" s"];'
  js 'Object.defineProperty(document,"visibilityState",{configurable:true,get:()=>"hidden"}); return 1;' >/dev/null
  h0=$(slots "paper_id=$A and source='live'")
  keep_busy 35
  h1=$(slots "paper_id=$A and source='live'")
  shcheck L3 "with the tab's visibility forced hidden, no beat lands" $([ "$h0" = "$h1" ] && echo 1 || echo 0) "$h0 → $h1"
  go "/read/$A/passes"; sleep 2
  apiSh PUT /papers/$A/passes/2/done '{"done":true}' >/dev/null
  js 'qa("textarea").find(t=>t.offsetParent)?.focus(); return 1;' >/dev/null
  keep_busy 35
  shcheck L4 "after Mark done on pass 2 the next beats land on pass 3" $([ "$(slots "paper_id=$A and pass_no=3 and source='live'")" -ge 2 ] && echo 1 || echo 0) "$(slots "paper_id=$A and pass_no=3") slots on pass 3"
  # two surfaces in the same 15 s: the reader's progress PUT and the wide view's POST /focus (sent from a page
  # that doesn't beat itself, so nothing else lands in between)
  go /library; sleep 2
  check L5 "the reader and the wide view beating in the same slot count it once" '
    const s=Math.floor(Date.now()/15000); while(Math.floor(Date.now()/15000)===s) await sleep(200); const n0=(await ptime('"$A"')).active_s;
    await Promise.all([api("/papers/'"$A"'/progress",{method:"PUT",json:{page:0,active_s:15}}), api("/focus",{method:"POST",json:{paper_id:'"$A"',active_s:15}})]);
    const n1=(await ptime('"$A"')).active_s; return [n1-n0===15, n0+" → "+n1+" s"];'
  # experiment time: counted toward the paper only from its pass 4
  EID=$(apiSh POST /experiments "{\"title\":\"Pooling ablation\",\"paper_ids\":[$A]}" | jget "['id']")
  go "/journal/$EID"; sleep 3
  keep_busy 35
  shcheck L6 "on pass 3, time on its experiment is experiment time only (no paper)" $([ "$(slots "experiment_id='$EID' and paper_id is null")" -ge 2 ] && [ "$(slots "experiment_id='$EID' and paper_id is not null")" = 0 ] && echo 1 || echo 0) "$(slots "experiment_id='$EID'") experiment slots, $(slots "experiment_id='$EID' and paper_id=$A") on the paper"
  apiSh PUT /papers/$A/passes/3/done '{"done":true}' >/dev/null
  go "/journal/$EID"; sleep 2
  keep_busy 35
  shcheck L7 "on pass 4, the same experiment page adds to the paper's pass 4" $([ "$(slots "experiment_id='$EID' and paper_id=$A and pass_no=4")" -ge 2 ] && echo 1 || echo 0) "$(slots "experiment_id='$EID' and pass_no=4") slots on pass 4"
  shot L-experiment
  ;;

T)  # four more papers with timed passes, seeded into the scratch database
  cat > $WORK/seed_t.py <<'PY'
import sqlite3, sys, time
from datetime import UTC, datetime
db, path_id, skip = sys.argv[1], sys.argv[2], {int(x) for x in sys.argv[3:]}
c = sqlite3.connect(db)
iso = lambda t: datetime.fromtimestamp(t, UTC).isoformat(timespec="seconds")
ids = [r[0] for r in c.execute("SELECT paper_id FROM path_nodes WHERE path_id = ? AND paper_id IS NOT NULL ORDER BY order_idx", (path_id,)) if r[0] not in skip][:4]
base = int(time.time()) // 15 * 15 - 20 * 86400
PLAN = [  # minutes per done pass; 0 = done with no time recorded. Older papers slower.
    {1: 40, 2: 20, 3: 10, 4: 12},
    {1: 30, 2: 18, 3: 8, 4: 10},
    {1: 24, 2: 12, 3: 6},
    {1: 16, 2: 0, 3: 5, 4: 5, 5: 9},
]
for k, pid in enumerate(ids):
    c.execute("INSERT OR REPLACE INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES (?,?,1,?)", (path_id, pid, iso(base)))
    t = base + k * 3 * 86400
    for n, m in PLAN[k].items():
        for i in range(m * 4):
            c.execute("INSERT OR IGNORE INTO focus_slots(slot, paper_id, pass_no, surface, source) VALUES (?,?,?,?,'live')", ((t + i * 15) // 15, pid, n, "read" if i % 2 else "passes"))
        t += m * 60 + 3600
        c.execute("INSERT OR REPLACE INTO pass_progress(paper_id, pass_no, done_at) VALUES (?,?,?)", (pid, n, iso(t)))
        t += 3600
c.commit()
print(" ".join(map(str, ids)))
PY
  IDS=$(uv run --project $ROOT python $WORK/seed_t.py $DB $(P1) $(PA) $(PB))
  go /; sleep 3
  check T1 "pass 1 with 4+ papers: first 3 → latest 3, the faster latest in green" '
    await waitFor(()=>q("[data-testid=trend-1]")); const s=await speed(); const t=s.trend.find(r=>r.pass===1);
    return [t.n>=4 && t.first3 && t.latest3 && t.latest3.active_s<t.first3.active_s && /→/.test(txt("[data-testid=trend-1]")) && !!q("[data-testid=trend-1] .sp-faster"), txt("[data-testid=trend-1]").slice(0,120)];'
  check T2 "pass 4 (3 papers) shows a median; pass 5 (one paper) shows per-paper values only; no time recorded is named" '
    const s=await speed(); const by=Object.fromEntries(s.trend.map(r=>[r.pass,r]));
    return [by[4].n===3 && !!by[4].median && !by[4].first3 && by[5].n===1 && !by[5].median && /3 papers/.test(txt("[data-testid=trend-4]")) && /no median yet/.test(txt("[data-testid=trend-5]")) && /no time recorded/.test(txt("[data-testid=trend-2]")), txt("[data-testid=trend-4]").slice(0,90)+" | "+txt("[data-testid=trend-5]").slice(0,60)];'
  js 'window.__active=txt("[data-testid=pass-trend]"); return 1;' >/dev/null
  check T3 "Elapsed days switches the numbers to elapsed time (days for finished passes)" '
    qa("[aria-label=Measure] button").find(b=>/Elapsed/.test(b.innerText))?.click(); await sleep(400); const t=txt("[data-testid=pass-trend]");
    const ok=/days/.test(t) && t!==window.__active; qa("[aria-label=Measure] button").find(b=>/Active/.test(b.innerText))?.click(); return [ok, t.slice(0,120)];'
  shot T-today-1280
  shcheck T4 "seeded papers" 1 "$IDS"
  ;;

X)  # experiment milestones
  E=$(apiSh POST /experiments '{"title":"Grid sizes","paper_ids":[]}' | jget "['id']")
  go "/journal/$E"; sleep 3
  check X1 "a new experiment: three not-yets" 'await waitFor(()=>q("[data-testid=milestones]")); return [ms("ms-coding")==="off" && ms("ms-run")==="off" && ms("ms-done")==="off", txt("[data-testid=milestones]").slice(0,120)];'
  shot X1-new
  apiSh GET "/experiments/$E/file?path=main.py" > $WORK/main.json  # through a file: $(...) would drop the final newline
  python3 -c 'import json,sys; t=json.load(open(sys.argv[1]))["text"]; json.dump({"path":"main.py","text":t},open(sys.argv[2],"w")); json.dump({"path":"main.py","text":t+"\nprint(\"grid\")\n"},open(sys.argv[3],"w"))' $WORK/main.json $WORK/same.json $WORK/changed.json
  apiSh PUT /experiments/$E/file "$(cat $WORK/same.json)" >/dev/null
  check X2 "saving main.py unchanged sets nothing" 'await sleep(800); const e=await exp("'"$E"'"); return [!e.milestones.coding_at && ms("ms-coding")==="off", String(e.milestones.coding_at)];'
  apiSh PUT /experiments/$E/file "$(cat $WORK/changed.json)" >/dev/null
  check X3 "changing it: Started coding, without a reload" 'const ok=await waitFor(()=>ms("ms-coding")==="on",8000); return [!!ok, txt("[data-testid=ms-coding]")];'
  # the notice's install alone, in a fresh experiment
  E2=$(apiSh POST /experiments '{"title":"Install only","paper_ids":[]}' | jget "['id']")
  R2=$(nb_ready $E2); kernel_up $E2 $R2
  apiSh PUT /experiments/$E2/file '{"path":"requirements.txt","text":"ppzq-tool\n"}' >/dev/null
  apiSh POST "/experiments/$E2/notebook/kernel/install?path=$R2" >/dev/null
  for i in $(seq 1 60); do [ "$(apiSh GET "/experiments/$E2/notebook?path=$R2" | jget "['kernel']['install']['state']" 2>/dev/null)" = done ] && break; sleep 1; done
  fr=$(apiSh GET /experiments/$E2 | jget "['milestones']['first_run_at']"); st=$(apiSh GET /experiments/$E2 | jget "['status']")
  ist=$(apiSh GET "/experiments/$E2/notebook?path=$R2" | jget "['kernel']['install']['state']" 2>/dev/null)
  shcheck X4 "the requirements notice's install alone: no First run, still planned" $([ "$fr" = None ] && [ "$st" = planned ] && [ "$ist" = done ] && echo 1 || echo 0) "install $ist · first run $fr · $st"
  kernel_down $E2 $R2
  # ~50 s on the page after coding (at least two beats even on a busy machine), then a cell
  go "/journal/$E"; sleep 2
  keep_busy 50
  R=$(nb_ready $E); kernel_up $E $R
  C=$(first_cell $E $R)
  apiSh PATCH "/experiments/$E/notebook?path=$R" "{\"ops\":[{\"op\":\"set_source\",\"id\":\"$C\",\"source\":\"print(6 * 7)\"}]}" >/dev/null
  apiSh POST "/experiments/$E/notebook/run?path=$R" "{\"cells\":[\"$C\"]}" >/dev/null
  go "/journal/$E"; sleep 2
  check X5 "a cell run: First run (notebook cell), status running, and coding → first run has active time" '
    await waitFor(()=>ms("ms-run")==="on",30000); const e=await exp("'"$E"'"); const s=e.milestones.segments[0];
    return [e.milestones.first_run_kind==="cell" && e.status==="running" && s.active_s>=30 && /notebook cell/.test(txt("[data-testid=ms-run]")), "coding→run "+s.active_s+" s · "+txt("[data-testid=ms-seg-coding_run]")];'
  shot X5-first-run
  kernel_down $E $R
  apiSh PATCH /experiments/$E '{"status":"done"}' >/dev/null
  check X6 "Mark done: Done on" 'const ok=await waitFor(()=>ms("ms-done")==="on",8000); return [!!ok, txt("[data-testid=ms-done]")];'
  D1=$(sql "select done_at from experiments where id='$E'"); sleep 2
  apiSh PATCH /experiments/$E '{"status":"planned"}' >/dev/null
  check X7 "reopened: Done off again (in progress)" 'const ok=await waitFor(()=>ms("ms-done")==="off",8000); return [!!ok, txt("[data-testid=ms-done]")];'
  apiSh PATCH /experiments/$E '{"status":"done"}' >/dev/null; sleep 1
  D2=$(sql "select done_at from experiments where id='$E'")
  shcheck X8 "done again: the new time" $([ -n "$D2" ] && [ "$D2" != "$D1" ] && echo 1 || echo 0) "$D1 → $D2"
  E3=$(apiSh POST /experiments '{"title":"Abandoned idea","paper_ids":[]}' | jget "['id']")
  apiSh PATCH /experiments/$E3 '{"status":"dropped"}' >/dev/null
  go "/journal/$E3"; sleep 2
  check X9 "a dropped experiment's strip is greyed" 'await waitFor(()=>q("[data-testid=milestones]")); return [!!q("[data-testid=milestones] [data-dropped=true]") && /dropped/.test(txt("[data-testid=ms-done]")), txt("[data-testid=ms-done]")];'
  go /; sleep 3
  check X10 "Today's Experiments rows: the dropped one out of every trend; Grid sizes in" '
    await waitFor(()=>q("[data-testid=exp-trend]")); const s=await speed(); const ids=s.experiments.trend.flatMap(t=>t.values.map(v=>v.experiment_id));
    return [!ids.includes("'"$E3"'") && /dropped/.test(txt("[data-testid=exp-trend]")) && /Grid sizes/.test(txt("[data-testid=exp-legend]")), txt("[data-testid=exp-trend]").slice(0,140)];'
  shot X10-today
  ;;

P)  # experiments per path
  A=$(PA)
  P=$(apiSh POST /paths '{"kind":"topic","topic":"Deep object detectors","depth":"overview","branches":true,"frontier_months":24}' | jget "['id']")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  [ -n "$(sql "select 1 from path_nodes where path_id='$P' and paper_id=$A")" ] || apiSh POST /paths/$P/nodes "{\"paper_id\":$A}" >/dev/null
  ES=$(apiSh POST /experiments "{\"title\":\"Shared paper idea\",\"paper_ids\":[$A]}" | jget "['id']")
  EN=$(apiSh POST /experiments '{"title":"Loose idea","paper_ids":[]}' | jget "['id']")
  go /; sleep 3
  check P1 "Today's table: one row per active path (the shared experiment on both), the No path row, the total once" '
    await waitFor(()=>q("[data-testid=exp-per-path]")); const s=await speed(); const rows=s.experiments.paths.rows; const by=Object.fromEntries(rows.map(r=>[r.path_id??"none",r]));
    return [by["'"$(P1)"'"] && by["'"$P"'"] && by["none"] && q("[data-testid=xp-row-none]") && /No path/.test(txt("[data-testid=xp-row-none]")), rows.map(r=>r.title.slice(0,20)+":"+r.done+"/"+r.running+"/"+r.papers_with).join(" | ")+" · total done "+s.experiments.paths.total_done];'
  shot P1-today
  go "/paths/$P"; sleep 3
  check P2 "the second path's card lists the shared paper with its chip" 'await waitFor(()=>q("[data-testid=path-experiments]")); return [!!q("[data-testid=xp-chip-'"$ES"']") && /1 of \d+ papers have one/.test(txt("[data-testid=xp-papers-with]")), txt("[data-testid=xp-counts]")];'
  js 'window.__d0=Number(txt("[data-testid=xp-done]")); return 1;' >/dev/null
  apiSh PATCH /experiments/$ES '{"status":"done"}' >/dev/null
  check P3 "marked done: done count and this week bar go up without a reload" '
    const ok=await waitFor(()=>Number(txt("[data-testid=xp-done]"))===window.__d0+1,8000); const last=qa("[data-testid=path-experiments] .wk i").at(-1);
    return [!!ok && last.dataset.zero==="false", txt("[data-testid=xp-counts]")+" · bar "+last.style.height];'
  shot P3-done
  apiSh PATCH /experiments/$ES '{"status":"planned"}' >/dev/null
  check P4 "reopened: back down" 'const ok=await waitFor(()=>Number(txt("[data-testid=xp-done]"))===window.__d0,8000); return [!!ok, txt("[data-testid=xp-counts]")];'
  apiSh PATCH /experiments/$ES '{"status":"done"}' >/dev/null
  check P5 "done again: up" 'const ok=await waitFor(()=>Number(txt("[data-testid=xp-done]"))===window.__d0+1,8000); return [!!ok, txt("[data-testid=xp-counts]")];'
  go "/paths/$(P1)"; sleep 3
  check P6 "the first path counts the same experiment done too" 'await waitFor(()=>q("[data-testid=path-experiments]")); return [Number(txt("[data-testid=xp-done]"))>=1 && !!q("[data-testid=xp-chip-'"$ES"']"), txt("[data-testid=xp-counts]")];'
  ED=$(apiSh POST /experiments "{\"title\":\"Dropped on path\",\"paper_ids\":[$A]}" | jget "['id']")
  apiSh PATCH /experiments/$ED '{"status":"dropped"}' >/dev/null
  check P7 "dropped: a struck-through chip, not in done" 'const c=await waitFor(()=>q("[data-testid=xp-chip-'"$ED"']"),8000); return [!!c && /line-through/.test(c.className) && Number((txt("[data-testid=xp-counts]").match(/(\d+) dropped/)||[])[1])>=1 && !/[2-9] done/.test(txt("[data-testid=xp-counts]")), txt("[data-testid=xp-counts]")];'
  # finish a non-primary paper with no experiment
  F=$(sql "select n.paper_id from path_nodes n where n.path_id='$(P1)' and n.paper_id not in (select paper_id from path_primary where is_primary=1) and n.paper_id not in (select paper_id from experiment_papers) and n.paper_id is not null order by n.order_idx limit 1")
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/twocolumn.pdf" $BASE/api/library/papers/$F/upload >/dev/null  # the reader's Finish needs a PDF
  for i in $(seq 1 30); do [ -n "$(sql "select 1 from paper_files where paper_id=$F")" ] && break; sleep 1; done
  apiSh PUT /papers/$F/progress '{"page":0,"finished":true}' >/dev/null
  check P8 "a finished paper with no experiment: the flag and New experiment; the drawer has the paper attached" '
    const b=await waitFor(()=>q("[data-testid=xp-new-'"$F"']"),8000); b?.click(); const d=await waitFor(()=>q("[role=dialog]"),4000);
    return [!!b && /no experiment/.test(txt("[data-testid=xp-paper-'"$F"']")) && !!d && d.innerText.includes(txt("[data-testid=xp-paper-'"$F"'] .font-paper").slice(0,20)), norm(d?.innerText).slice(0,120)];'
  shot P8-drawer
  js 'const d=q("[role=dialog]"); const t=d.querySelector("input"); const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set; s.call(t,"From the flag"); t.dispatchEvent(new Event("input",{bubbles:true})); return 1;' >/dev/null
  js 'const b=[...q("[role=dialog]").querySelectorAll("button")].find(x=>/^(Start|Create)/.test(norm(x.innerText))); b?.click(); return b?norm(b.innerText):"none";' >/dev/null; sleep 2
  go "/paths/$(P1)"; sleep 3
  check P9 "the paper now has a planned chip and no flag" 'await waitFor(()=>q("[data-testid=xp-paper-'"$F"'] [data-testid^=xp-chip-]"),8000); return [!q("[data-testid=xp-new-'"$F"']") && /planned/.test(txt("[data-testid=xp-paper-'"$F"']")), txt("[data-testid=xp-paper-'"$F"']")];'
  # a cell run in a planned experiment whose code was edited moves it to running
  EP=$(EXPN 'From the flag'); [ -n "$EP" ] || EP=$(apiSh POST /experiments "{\"title\":\"From the flag\",\"paper_ids\":[$F]}" | jget "['id']")
  R=$(nb_ready $EP); C=$(first_cell $EP $R)
  apiSh PATCH "/experiments/$EP/notebook?path=$R" "{\"ops\":[{\"op\":\"set_source\",\"id\":\"$C\",\"source\":\"print('flag')\"}]}" >/dev/null
  kernel_up $EP $R; apiSh POST "/experiments/$EP/notebook/run?path=$R" "{\"cells\":[\"$C\"]}" >/dev/null
  check P10 "a cell run moves it to running on the path card" 'const ok=await waitFor(()=>/running/.test(txt("[data-testid=xp-paper-'"$F"']")),30000); return [!!ok, txt("[data-testid=xp-paper-'"$F"']")];'
  kernel_down $EP $R
  apiSh PATCH /paths/$P '{"archived":true}' >/dev/null
  go /; sleep 3
  check P11 "archiving the second path: its Today row goes" 'await waitFor(()=>q("[data-testid=exp-per-path]")); return [!q("[data-testid=xp-row-'"$P"']"), qa("[data-testid^=xp-row-]").map(x=>x.dataset.testid).join(",")];'
  go "/paths/$P"; sleep 3
  check P12 "its card stays on its own page" 'const c=await waitFor(()=>q("[data-testid=path-experiments]")); return [!!c && Number(txt("[data-testid=xp-done]"))>=1, txt("[data-testid=xp-counts]")];'
  shot P12-archived
  ;;

A)  # alignment and computed styles at 1280 and 390
  A=$(PA) E=$(EXPN 'Grid sizes')
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    for p in / "/read/$A/passes" "/journal/$E" "/paths/$(P1)"; do
      go "$p"; sleep 3
      n=$(echo "$p" | tr '/?=&$' '_____' | cut -c1-30)
      check "A$w$n" "no sideways scroll at ${w}px on $p; nothing spills out of the M15 cards" 'await sleep(600);
        const s=spill(); return [document.documentElement.scrollWidth<=innerWidth+1 && s.length===0, document.documentElement.scrollWidth+"/"+innerWidth+(s.length?" spill: "+s.slice(0,3).join(", "):"")];'
      shot "A-$w$n"
    done
  done
  $AB set viewport 1280 900 >/dev/null 2>&1
  go /; sleep 3
  check A1 "the Learning speed card is a Card like its neighbours (same radius, border and padding)" '
    const c=q("[data-testid=learning-speed]"); const o=qa(".card").find(x=>x!==c && !c.contains(x) && !x.contains(c)); const a=getComputedStyle(c), b=getComputedStyle(o);
    return [a.borderRadius===b.borderRadius && a.borderTopWidth===b.borderTopWidth && a.paddingTop===b.paddingTop, a.borderRadius+"/"+a.paddingTop+" vs "+b.borderRadius+"/"+b.paddingTop];'
  check A2 "the Measure control is the system Segmented (its buttons are the control height)" '
    const bs=qa("[aria-label=Measure] button"); const h=bs.map(b=>Math.round(b.getBoundingClientRect().height));
    return [bs.length===2 && h[0]===h[1] && bs.some(b=>b.getAttribute("aria-pressed")==="true"), h.join(",")];'
  check A3 "trend rows line up: every values column starts at the same x" '
    const xs=qa("[data-testid=pass-trend] .sp-sum").map(e=>Math.round(e.getBoundingClientRect().left)); return [xs.length>0 && new Set(xs).size===1, xs.join(",")];'
  go "/journal/$E"; sleep 3
  check A4 "the milestone strip is a Card; its three dots are the same size" '
    const d=qa("[data-testid=milestones] .ms-dot").map(e=>Math.round(e.getBoundingClientRect().width)); return [d.length===3 && new Set(d).size===1 && q("[data-testid=milestones]").classList.contains("card"), d.join(",")];'
  shcheck A5 "no page errors" $([ "$(page_errors)" = 0 ] && echo 1 || echo 0) "$(page_errors) errors"
  ;;
esac
