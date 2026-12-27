#!/bin/zsh
# Shared helpers for browser scenario runs (docs/testing/M<n>-scenarios.md).
# Real input events come from agent-browser (click/fill/select); checks run as page JS.
#   AB       agent-browser wrapper (session + --headed), required
#   BASE     app URL, default http://127.0.0.1:7911
#   EVIDENCE screenshot dir, required
#   RESULTS  results file (tab-separated: id, PASS/FAIL, detail), required

: ${BASE:=http://127.0.0.1:7911}
: ${PAUSE:=0.6}   # seconds between steps, so a person watching can follow

# JS prelude available to every check: q, txt, card, sleep, waitFor; the experiment workspace's pane (M9a §9.11):
# row, openRow (click a file or folder), openMenu (its ⋯ menu), menuItem, closeMenu
PRELUDE='const q=(s)=>document.querySelector(s); const qa=(s)=>[...document.querySelectorAll(s)];
const norm=(t)=>(t||"").replace(/\s+/g," ").trim(); const txt=(s)=>norm(q(s)?.innerText);
const card=(n)=>txt(`[data-testid="provider-${n}"]`);
const isDefault=(n)=>qa(`[data-testid="provider-${n}"] span`).some(e=>norm(e.innerText)==="default");
const defaults=()=>qa("[data-testid^=provider-]").filter(e=>[...e.querySelectorAll("span")].some(x=>norm(x.innerText)==="default")).map(e=>e.dataset.testid.slice(9));
const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
const waitFor=async(f,ms=20000)=>{const t=Date.now(); while(Date.now()-t<ms){try{const v=await f(); if(v) return v;}catch{} await sleep(250);} return null;};
const row=(p,vol)=>q(`[data-testid=file-row][data-path="${p}"]${vol?`[data-vol="${vol}"]`:":not([data-vol])"}`);
const openRow=async(p,vol)=>{const r=await waitFor(()=>row(p,vol)); r?.querySelector("button")?.click(); return !!r;};
const openMenu=async(p,vol)=>{const r=await waitFor(()=>row(p,vol)); r?.querySelector("[data-testid=row-more]")?.click(); return waitFor(()=>q("[role=menu]"),4000);};
const menuItem=(label)=>qa("[role=menu] [role=menuitem]").find(b=>norm(b.innerText).startsWith(label))||null;
const closeMenu=async()=>{document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true})); await sleep(250);};'

js() {  # js '<body returning a value>'  → prints JSON
  printf '%s' "(async()=>{ $PRELUDE try { return JSON.stringify(await (async()=>{ $1 })()); } catch(e) { return JSON.stringify({exc: String(e)}); } })()" \
    | $AB eval --stdin 2>&1 | python3 -c 'import sys,json; r=sys.stdin.read().strip();
try: v=json.loads(r); print(json.loads(v) if isinstance(v,str) else v)
except Exception: print(r)' 2>/dev/null
}

waitJs() {  # waitJs <seconds> '<JS expression>': poll the page until it's true (long waits stay out of check's eval)
  local i r; for i in $(seq 1 $(( $1 / 2 ))); do
    r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2
  done; return 1
}

check() {  # check ID "description" '<JS returning [ok:boolean, detail:string]>'
  local id=$1 desc=$2 body=$3 out try
  for try in 1 2 3; do
    out=$(printf '%s' "(async()=>{ $PRELUDE try { const r = await (async()=>{ $body })(); return JSON.stringify(r); } catch(e) { return JSON.stringify([false, 'exception: '+e]); } })()" \
      | $AB eval --stdin 2>&1)
    # agent-browser's daemon can time out on a long in-page wait (os error 35) and drop the tab to a
    # blank page; the checks only read state, so re-open the last page and run the check again
    [[ $out == *"os error 35"* ]] || break
    echo "  ($id: browser daemon timed out, retry $try)"
    sleep 2; [[ "$($AB get url 2>/dev/null)" == "$BASE"* ]] || { $AB open "${LAST_URL:-$BASE/}" >/dev/null 2>&1; sleep 2; }
  done
  python3 - "$id" "$desc" "$out" "$RESULTS" <<'PY'
import json, sys
id_, desc, raw, results = sys.argv[1:5]
try:
    v = json.loads(raw)
    v = json.loads(v) if isinstance(v, str) else v
    ok, detail = bool(v[0]), str(v[1])
except Exception:
    ok, detail = False, f"bad check output: {raw[:200]}"
mark = "PASS" if ok else "FAIL"
print(f"{mark}  {id_:<5} {desc} — {detail}")
with open(results, "a") as f:
    f.write(f"{id_}\t{mark}\t{desc}\t{detail}\n")
PY
  sleep $PAUSE
}

# a check decided in the shell: shcheck ID "description" <0|1 ok> "detail"
shcheck() {
  local mark=FAIL; [ "$3" = 1 ] && mark=PASS
  printf '%s  %-5s %s — %s\n' $mark "$1" "$2" "$4"; printf '%s\t%s\t%s\t%s\n' "$1" $mark "$2" "$4" >> "$RESULTS"
}
page_errors() { $AB errors 2>&1 | grep -v -E '^(✓|No )' | grep -c . ; }

go()    { LAST_URL="$BASE$1"; $AB open "$LAST_URL" >/dev/null 2>&1; sleep 1; }
shot()  { $AB screenshot "$EVIDENCE/$1.png" >/dev/null 2>&1; }
click() { $AB click "$1" >/dev/null 2>&1 || echo "  (click failed: $1)"; sleep $PAUSE; }
btn()   { $AB find role button click --name "$1" >/dev/null 2>&1 || echo "  (no button: $1)"; sleep $PAUSE; }
fill()  { $AB fill "$1" "$2" >/dev/null 2>&1 || echo "  (fill failed: $1)"; sleep 0.3; }
pick()  { $AB select "$1" "$2" >/dev/null 2>&1 || echo "  (select failed: $1=$2)"; sleep $PAUSE; }
# click a button inside the card labelled by heading id $1 (e.g. s2-h), by visible text $2
regionbtn() { js "const b=qa('[aria-labelledby=\"$1\"] button').find(x=>norm(x.innerText)==='$2'); if(!b) return 'missing'; b.click(); return 'ok';" >/dev/null; sleep $PAUSE; }
# click a button inside the provider card named $1, by visible text $2
cardbtn() { js "const b=qa('[data-testid=\"provider-$1\"] button').find(x=>norm(x.innerText)==='$2'); if(!b) return 'missing'; b.click(); return 'ok';" >/dev/null; sleep $PAUSE; }

# M16: pass 4 of a primary paper needs code. pass4_code DB PAPER_ID [EXP_ID]: link a pass 4 experiment (made
# if missing) with one notebook cell that finished ok, the same rows tests/backend/conftest.py add_pass4_code
# writes. Prints the experiment id. Scratch DBs only.
pass4_code() {
  local db=$1 pid=$2 eid=${3:-exp-$(python3 -c 'import uuid; print(uuid.uuid4().hex[:12])')}
  local sid=nbs-$(python3 -c 'import uuid; print(uuid.uuid4().hex[:12])') now=$(date -u +%Y-%m-%dT%H:%M:%S+00:00)
  case $db in *"/.paperpath/"*) echo "  (pass4_code: refusing the live database)" >&2; return 1;; esac
  sqlite3 "$db" "INSERT OR IGNORE INTO experiments(id, title, status, created_at, updated_at) VALUES ('$eid','Pass 4: one mechanism','running','$now','$now');
    INSERT INTO experiment_papers(experiment_id, paper_id, purpose) VALUES ('$eid',$pid,'pass4') ON CONFLICT(experiment_id, paper_id) DO UPDATE SET purpose='pass4';
    INSERT INTO notebook_sessions(id, experiment_id, notebook, runner_id, kind, status, env_hash, idle_timeout_s, started_at) VALUES ('$sid','$eid','main.ipynb','local','local','ended','h',60,'$now');
    INSERT INTO notebook_requests(session_id, gen, seq, batch, cell_id, state, created_at, finished_at) VALUES ('$sid',0,0,'one-0','c1','ok','$now','$now');"
  echo $eid
}

# ---- a scratch server and notebooks (m15.sh, m16.sh). They use the caller's apiSh, jget and sql, and need
# HOMEDIR, WORK, STATIC (a `make build-frontend-to OUT=` build: never the live static folder) and ROOT.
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
# make experiment $1's command env (its requirements) this repo's python, so a run needs no install
run_env_ready() {
  local h=$(cd $ROOT && PAPERPATH_HOME=$HOMEDIR uv run python -c "import sys; from pathlib import Path; from paperpath.runners import envs; from paperpath.services import experiments as x; print(envs.env_hash(x.requirements(Path(sys.argv[1]), sys.argv[2])[0]))" $HOMEDIR $1)
  mkdir -p $HOMEDIR/envs/$h/bin
  printf '#!/bin/sh\nexec "%s" "$@"\n' "$ROOT/.venv/bin/python" > $HOMEDIR/envs/$h/bin/python; chmod 755 $HOMEDIR/envs/$h/bin/python
  sql "INSERT OR IGNORE INTO impl_envs(hash, path, packages_json, status, created_at) VALUES ('$h','envs/$h','[]','ready','$(date -u +%Y-%m-%dT%H:%M:%SZ)'); UPDATE impl_envs SET status='ready' WHERE hash='$h';"
}
