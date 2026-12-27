#!/bin/zsh
# M6 acceptance scenarios (docs/testing/M6-scenarios.md), driven through a real, headed browser.
# Usage: m6.sh <section>   up · S H R E P N Q X L Z · O (live Claude Code as the Socratic opponent) · down
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (server data folder), WORK (scratch: sshd, fake pods,
# keyring, logs), PDFS (M2 fixture PDFs). Ports: app 7916, fake RunPod 7990.
# Nothing leaves this machine except PyPI downloads for the exercise env and, in O, the Claude Code calls.
set -u
HERE=${0:A:h}
ROOT=${HERE:h:h}
: ${BASE:=http://127.0.0.1:7916}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
DB=$HOMEDIR/paperpath.db
FAKE=http://127.0.0.1:7990

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const lvl=async(id)=>(await api('/impl/levels/'+id)).body;
const run=async(id)=>(await api('/impl/runs/'+id)).body;
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const setSel=(el,v)=>{el.value=v; el.dispatchEvent(new Event('change',{bubbles:true}));};
const btnByText=(t,root=document)=>{const bs=[...root.querySelectorAll('button,[role=menuitem]')]; return bs.find(b=>norm(b.innerText)===t) || bs.find(b=>norm(b.querySelector('span')?.innerText)===t);};"

maskpaths() { js 'qa(".kv dd code").forEach(c=>c.textContent="$HOMEDIR/envs"); return "ok";' >/dev/null; }
tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
fakeApi() { curl -s -X $1 -H 'Authorization: Bearer rp_fake_test_key' -H 'content-type: application/json' ${3:+-d "$3"} $FAKE/v2$2; }
waitJs() {  # waitJs SECS '<expr>'
  local i r; for i in $(seq 1 $(( $1 / 2 ))); do
    r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2
  done; return 1
}
sql() { sqlite3 "$DB" "$1"; }
PATHID() { sql "select id from paths where status='active' and parent_path_id is null order by created_at limit 1"; }
NODE1() { sql "select id from path_nodes where path_id='$(PATHID)' order by order_idx limit 1"; }
PAPER1() { sql "select paper_id from path_nodes where id='$(NODE1)'"; }
LEVEL() { sql "select l.id from impl_levels l join impl_exercises e on e.id=l.exercise_id where e.path_node_id='$(NODE1)' and l.level=$1"; }
IMPL() { echo "/paths/$(PATHID)/papers/$(NODE1)/reproduce${1:+?level=$1}"; }   # Guided reproduction (M16)
LASTRUN() { sql "select id from impl_runs where kind='tests' order by created_at desc, rowid desc limit 1"; }
setCode() { js "const ed = await waitFor(()=>window.__ppEditor); ed.focus(); ed.setValue($1); return 'ok';" >/dev/null; sleep 1.2; }
solution() {
  (cd "$ROOT" && uv run python -c "
import json; from paperpath.llm.dev_fakes import impl_level
d=impl_level('Write level $1 why your previous attempt failed validation'); print(json.dumps(d['solution'][0]['content']))")
}
waitRun() {  # waitRun SECS: until the newest test run has ended
  local i st; for i in $(seq 1 $(( $1 / 2 ))); do
    st=$(sql "select status from impl_runs where id='$(LASTRUN)'"); case $st in queued|provisioning|running) sleep 2;; *) return 0;; esac
  done; return 1
}

server_up() {
  (cd "$ROOT" && PYTHONPATH=$ROOT PAPERPATH_HOME=$HOMEDIR PAPERPATH_DEV=1 PAPERPATH_SCHOLAR=synthetic \
    PYTHON_KEYRING_BACKEND=tests.backend.fixtures.file_keyring.FileKeyring PP_TEST_KEYRING=$WORK/keyring.json \
    PAPERPATH_SSH_CONFIG=$WORK/sshd/ssh_config PAPERPATH_RUNPOD_API=$FAKE/v2 \
    PAPERPATH_RUNPOD_REMOTE_DIR="$WORK/pods/{pod}" \
    PAPERPATH_FAKE_PICK=$WORK/pick.json PAPERPATH_FAKE_OPEN=$WORK/opened.log \
    nohup uv run paperpath serve --port ${BASE##*:} >> $WORK/server.log 2>&1 & echo $! > $WORK/server.pid)
  for i in $(seq 1 60); do curl -s $BASE/api/health >/dev/null && return 0; sleep 1; done; echo "  (server didn't start)"
}
server_down() {  # the server's process group: uv and the python child
  [ -s "$WORK/server.pid" ] || return 0
  local p=$(cat "$WORK/server.pid"); pkill -TERM -P $p 2>/dev/null; kill -TERM $p 2>/dev/null
  for i in $(seq 1 20); do curl -s $BASE/api/health >/dev/null || break; sleep 0.5; done
  : > "$WORK/server.pid"   # emptied, never deleted
}

case $SEC in
up)  # the test sshd, the fake RunPod (its pods are that sshd) and the app
  mkdir -p $WORK/pods $HOMEDIR
  (cd "$ROOT" && uv run python -m tests.backend.fixtures.sshd start $WORK/sshd) >/dev/null
  (cd "$ROOT" && PAPERPATH_DEV=1 nohup uv run paperpath dev fake-runpod $WORK/sshd $WORK/pods --port 7990 >> $WORK/fake.log 2>&1 & echo $! > $WORK/fake.pid)
  (cd "$ROOT" && PAPERPATH_HOME=$HOMEDIR uv run paperpath dev seed-habit --days 60 >/dev/null)
  server_up
  echo "up: app $BASE, fake RunPod $FAKE, sshd $(cat $WORK/sshd/port)"
  ;;
down)
  server_down
  [ -s "$WORK/fake.pid" ] && { p=$(cat "$WORK/fake.pid"); pkill -TERM -P $p 2>/dev/null; kill -TERM $p 2>/dev/null; : > "$WORK/fake.pid"; }
  (cd "$ROOT" && uv run python -m tests.backend.fixtures.sshd stop $WORK/sshd)
  ;;

S)  # setup through the API (the same calls the UI makes): fake model, a finalised path, level 1 with its env
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$(PAPER1)/upload >/dev/null
  sql "update path_nodes set implementability='full' where id='$(NODE1)'"
  apiSh POST /impl/node/$(NODE1)/levels/1 >/dev/null
  for i in $(seq 1 60); do st=$(sql "select status from impl_levels where id='$(LEVEL 1)'"); [ "$st" = needs_env -o "$st" = ready ] && break; sleep 2; done
  H=$(sql "select env_hash from impl_levels where id='$(LEVEL 1)'")
  apiSh POST /impl/envs/$H/install >/dev/null
  for i in $(seq 1 150); do st=$(sql "select status from impl_levels where id='$(LEVEL 1)'"); [ "$st" = ready ] && break; sleep 2; done
  for i in $(seq 1 30); do ops=$(sql "select op_status from paths where id='$P'"); [ "$ops" = ready -o "$ops" = failed ] && break; sleep 2; done
  shcheck S1 "setup: an active path, level 1 ready locally, open problems mined in the background" \
    $([ "$st" = ready -a "$ops" = ready ] && echo 1 || echo 0) "path $P, level $st, open problems $ops ($(sql "select count(*) from open_problems where path_id='$P'") hidden)"
  ;;

H)  # SSH hosts in Preferences → Compute
  go /preferences/compute; sleep 1.5
  check H1 "Compute lists Local (default), SSH hosts and RunPod; no M6 placeholders left" '
    await waitFor(()=>q("[data-testid=ssh-runners]")); const b=document.body.innerText;
    return [!!q("[data-testid=local-runner]") && !!q("[data-testid=runpod-runner]") && !/Arrives\s+in M6/.test(b), "ssh card, runpod card, no placeholder"];'
  # a host whose key isn't known: a plain sentence, and nothing is accepted for you
  click '[data-testid=ssh-add]'; fill '#ssh-host' 'pp-unknown'; click '[data-testid=ssh-save]'; sleep 1
  js 'const r=qa("[data-testid=ssh-row]").find(x=>/pp-unknown/.test(x.innerText)); r.querySelector("[data-testid=ssh-test]").click(); return "ok";' >/dev/null
  waitJs 30 'qa("[data-testid=ssh-row]").some(x=>/pp-unknown/.test(x.innerText) && x.querySelector("[data-testid=ssh-test-result]"))'
  check H2 "Test on a host with an unknown host key says so, with the ssh command to run, and accepts nothing" '
    const r=qa("[data-testid=ssh-row]").find(x=>/pp-unknown/.test(x.innerText)); const t=norm(r.querySelector("[data-testid=ssh-test-result]").innerText);
    return [/host key isn.t known/.test(t) && /ssh /.test(t) && /failed/.test(r.innerText), t.slice(0,160)];'
  maskpaths; shot H2-unknown-host
  js 'const r=qa("[data-testid=ssh-row]").find(x=>/pp-unknown/.test(x.innerText)); r.querySelector("[data-testid=ssh-remove]").click(); return "ok";' >/dev/null; sleep 0.6
  click '[data-testid=ssh-remove-confirm]'; sleep 1
  # the real test host
  # the remote folder goes under the scratch dir: the test host is this Mac, and nothing should land in ~
  click '[data-testid=ssh-add]'; fill '#ssh-host' 'pp-test'; fill '#ssh-name' 'gpu-box'; fill '#ssh-dir' "$WORK/remote"; click '[data-testid=ssh-save]'; sleep 1
  js 'const r=qa("[data-testid=ssh-row]").find(x=>/gpu-box/.test(x.innerText)); r.querySelector("[data-testid=ssh-test]").click(); return "ok";' >/dev/null
  waitJs 40 'qa("[data-testid=ssh-row]").some(x=>/gpu-box/.test(x.innerText) && x.querySelector("[data-testid=ssh-test-result]"))'
  check H3 "the unknown host was removed; Test on gpu-box (pp-test) reports reachable with OS, Python and uv" '
    const rows=qa("[data-testid=ssh-row]"); const r=rows.find(x=>/gpu-box/.test(x.innerText)); const t=norm(r?.querySelector("[data-testid=ssh-test-result]")?.innerText);
    return [rows.length===1 && /reachable/.test(r.innerText) && /uv/i.test(t) && /Python/i.test(t), rows.length+" host(s) · "+t.slice(0,160)];'
  maskpaths; shot H3-ssh-host
  ;;

R)  # a level on the SSH host: notice, run, pass, Stop, reattach after a restart
  go "$(IMPL 1)"; sleep 2.5
  click '[data-testid=runner]'
  js 'btnByText("gpu-box").click(); return "ok";' >/dev/null; sleep 1
  check R1 "choosing gpu-box first says exactly what will be uploaded there" '
    const t=txt("[data-testid=runner-notice]"); return [/pp-test/.test(t) && /hidden tests/.test(t) && /no API keys/.test(t), t.slice(0,170)];'
  shot R1-runner-notice
  click '[data-testid=runner-confirm]'; sleep 1.5
  click '[data-testid=run-tests]'; waitRun 180
  check R2 "the skeleton runs on the host: 0 / 6 passing, and the run says where it ran" '
    await waitFor(()=>q("[data-testid=run-summary]")); return [/0 \/ 6/.test(txt("[data-testid=run-summary]")) && /on pp-test/.test(txt("[data-testid=remote-status]")) && /gpu-box/.test(txt("[data-testid=runner]")), txt("[data-testid=run-summary]")+" · "+txt("[data-testid=remote-status]")];'
  SOL=$(solution 1)
  setCode "$SOL"
  click '[data-testid=run-tests]'; waitRun 120
  check R3 "the answer passes on the host: 6 / 6 and the level is passed (+4)" '
    await waitFor(()=>/6 \/ 6/.test(txt("[data-testid=run-summary]")),30000); const v=await lvl("'$(LEVEL 1)'");
    return [/6 \/ 6/.test(txt("[data-testid=run-summary]")) && v.passed && v.points_awarded===4, txt("[data-testid=run-summary]")+" · points "+v.points_awarded];'
  shot R3-ssh-pass
  # a run that sleeps: Stop ends it on the host
  setCode "'import time\ntime.sleep(90)\n' + $SOL"
  click '[data-testid=run-tests]'; waitJs 30 'q("[data-testid=stop-run]")'; sleep 4
  T0=$(date +%s); click '[data-testid=stop-run]'; waitRun 30; T1=$(date +%s)
  RID=$(LASTRUN)
  shcheck R4 "Stop ends a run on the host within 15 s" $([ "$(sql "select status from impl_runs where id='$RID'")" = cancelled -a $((T1-T0)) -le 15 ] && echo 1 || echo 0) \
    "$(sql "select status from impl_runs where id='$RID'") after $((T1-T0)) s; no process left: $(pgrep -f "$RID" >/dev/null && echo no || echo yes)"
  # reattach: the app restarts while a run is going; the run finishes and is collected
  setCode "'import time\ntime.sleep(12)\n' + $SOL"
  click '[data-testid=run-tests]'; waitJs 30 'q("[data-testid=stop-run]")'; sleep 3
  RID=$(LASTRUN); server_down; sleep 2; server_up; waitRun 120
  shcheck R5 "after a restart mid-run the app reattaches: the run finishes on the host and its result comes back" \
    $([ "$(sql "select status from impl_runs where id='$RID'")" = succeeded ] && echo 1 || echo 0) \
    "$(sql "select status from impl_runs where id='$RID'") · $(sql "select json_extract(result_json,'\$.passed') from impl_runs where id='$RID'") passed"
  go "$(IMPL 1)"; sleep 2; setCode "$SOL"
  ;;

E)  # M9a-4: experiments on RunPod (the fake API; its pods are the test sshd), as a CPU pod and as a GPU pod
  EX=$(apiSh POST /experiments '{"title":"RunPod pods on the fake","hypothesis":"Both pod types run it.","paper_ids":[]}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  MJ=$(python3 -c 'import json;print(json.dumps({"path":"main.py","text":"from pathlib import Path\nPath(\"outputs\").mkdir(exist_ok=True)\nPath(\"outputs/r.txt\").write_text(\"ok\")\nprint(\"done on the pod\", flush=True)\n"}))')
  apiSh PUT /experiments/$EX/file "$MJ" >/dev/null; apiSh PUT /experiments/$EX/file '{"path":"requirements.txt","text":""}' >/dev/null
  go "/journal/$EX"; sleep 2.5
  check E1 "RunPod is offered for experiments now" '
    const o=qa("[data-testid=exp-runner] option").map(x=>x.textContent); return [o.includes("RunPod"), o.join(" | ")];'
  js 'setSel(q("[data-testid=exp-runner]"), "runpod"); return "ok";' >/dev/null; sleep 2.5
  click '[data-testid=exp-machine-change]'; sleep 2
  js 'btnByText("CPU pod").click(); return "ok";' >/dev/null; sleep 2
  check E2 "Change → CPU pod: CPU types from the live catalogue, vCPUs, memory following the type, a per-pod price" '
    await waitFor(()=>q("#em-cpu-type"), 15000); const o=qa("#em-cpu-type option").map(x=>norm(x.textContent)); const t=txt("[data-testid=machine-runpod]");
    return [o.length>=2 && o.every(x=>/vCPU\/hr/.test(x)) && /GB \(follows the type\)/.test(t) && /CPU pod \$0\.\d\d\/hr/.test(t) && /Secure cloud/.test(t), o.join(" | ")+" · "+t.slice(-120)];'
  shot E2-cpu-pod
  click '[data-testid=exp-machine-save]'; sleep 2
  click '[data-testid=exp-run]'; waitJs 20 'q("[data-testid=paid-numbers]")'
  check E3 "the confirmation shows the CPU pod and its price, and nothing is rented yet" '
    const t=txt("[data-testid=paid-estimate]"); const n=(await api("/runs")).body.runs.filter(r=>r.runner_kind==="runpod" && r.experiment).length;
    return [/CPU pod/.test(t) && /\$0\.06\/hr/.test(t) && n===0 && !q("[data-testid=paid-confirm]").disabled, t.slice(0,160)];'
  click '[data-testid=paid-confirm]'
  check E4 "the CPU-pod run succeeds" '
    const ok=await waitFor(()=>/succeeded/.test(txt("[data-testid=experiment-runs]")), 150000); return [!!ok, txt("[data-testid=experiment-runs]").slice(0,120)];'
  calls=$(curl -s $FAKE/__calls)
  shcheck E4b "RunPod saw a CPU pod (cpu body, the CPU image, no gpu, disk within the cap), now terminated" \
    $(printf '%s' "$calls" | python3 -c "
import json,sys; d=json.load(sys.stdin); b=[x for x in d['calls'] if x['method']=='POST' and x['path']=='/v2/pods'][-1]['body']
print(1 if b.get('cpu') and 'gpu' not in b and b['image'].startswith('runpod/base:') and b['disk']<=10*b['cpu']['vcpuCount'] and all(p['status']=='TERMINATED' for p in d['pods']) else 0)") \
    "$(printf '%s' "$calls" | python3 -c "import json,sys; d=json.load(sys.stdin); b=[x for x in d['calls'] if x['method']=='POST' and x['path']=='/v2/pods'][-1]['body']; print(b.get('cpu'), b['image'], b['disk'])")"
  shot E4-cpu-done
  click '[data-testid=exp-run]'; waitJs 20 'q("[data-testid=paid-numbers]")'
  js 'btnByText("GPU pod", q("[data-testid=paid-estimate]")).click(); return "ok";' >/dev/null; sleep 2.5
  check E5 "switching to a GPU pod in the confirmation lists the GPUs by cloud with prices; the total follows" '
    await waitFor(()=>qa("[data-testid=paid-estimate] [data-testid=mp-gpus] label").length, 15000); const t=txt("[data-testid=paid-numbers]");
    return [/\$0\.\d\d\/hr/.test(t) && !/CPU pod/.test(t), t.slice(0,120)];'
  click '[data-testid=paid-confirm]'
  check E6 "the GPU-pod run succeeds; Start saved the GPU machine for the experiment" '
    await waitFor(()=>(txt("[data-testid=experiment-runs]").match(/succeeded/g)||[]).length>=2, 150000); const e=(await api("/experiments/'$EX'")).body;
    return [e.machines.runpod?.kind==="gpu", JSON.stringify(e.machines.runpod)];'
  shot E6-gpu-done
  ;;
P)  # RunPod against the fake API (its pods are the test sshd): key, prices, confirmation, run, terminate, caps
  go /preferences/compute; sleep 1.5
  fill '[data-testid=rp-key]' 'rp_fake_test_key'; fill '[data-testid=rp-budget]' '2'; fill '[data-testid=rp-cap]' '10'
  click '[data-testid=rp-save]'; sleep 1.5
  check P1 "the key is saved write-only (only a hint shows) and the default machine lists the live GPUs with prices" '
    await waitFor(()=>qa("[data-testid=runpod-default-machine] [data-testid=mp-gpus] label").length, 15000);
    const c=q("[data-testid=runpod-runner]"); const opts=qa("[data-testid=runpod-default-machine] [data-testid=mp-gpus] label").map(o=>norm(o.innerText));
    return [/key saved/.test(c.innerText) && !/rp_fake_test_key/.test(c.innerText) && q("[data-testid=rp-key]").value==="" && opts.length>=2 && opts.every(o=>/\$\d/.test(o)), opts.slice(0,2).join(" | ")];'
  maskpaths; shot P1-runpod-settings
  go "$(IMPL 1)"; sleep 2.5
  click '[data-testid=runner]'; js 'btnByText("RunPod").click(); return "ok";' >/dev/null; sleep 1
  click '[data-testid=runner-confirm]'; sleep 1.5
  click '[data-testid=run-tests]'; waitJs 20 'q("[data-testid=paid-numbers]")'
  check P2 "Run tests on RunPod opens the cost confirmation first: price, longest run, the most it can cost, the month" '
    const t=txt("[data-testid=paid-numbers]"); const n=(await api("/runs")).body.runs.filter(r=>r.runner_kind==="runpod").length;
    return [/\$0\.17\/hr/.test(t) && /At most/.test(t) && /This month/.test(t) && n===0 && !q("[data-testid=paid-confirm]").disabled, t.slice(0,220)+" · runpod runs before confirm: "+n];'
  shot P2-runpod-confirm
  click '[data-testid=paid-confirm]'
  waitJs 20 'q("[data-testid=remote-status]")'
  check P3 "while starting, the run says it is starting a pod and shows its cost ceiling" '
    const s=txt("[data-testid=remote-status]"); return [/RunPod/.test(s), s+" · "+txt(".ibar-2")];'
  waitRun 240
  check P4 "the run passes on the pod (6 / 6), records its cost, and the pod is terminated" '
    await waitFor(()=>/terminated/.test(txt("[data-testid=remote-status]")),30000); const r=await run("'$(LASTRUN)'");
    return [r.status==="succeeded" && r.remote.terminated && r.cost_actual!=null && /6 \/ 6/.test(txt("[data-testid=run-summary]")), txt("[data-testid=run-summary]")+" · "+txt("[data-testid=remote-status]")];'
  shot P4-runpod-done
  calls=$(curl -s $FAKE/__calls)
  shcheck P5 "RunPod saw: a pod named paperpath-<install>-run-…, stopAt set, never restarted, terminate on exit, no volume; now terminated" \
    $(printf '%s' "$calls" | python3 -c "
import json,sys; d=json.load(sys.stdin); c=[x for x in d['calls'] if x['method']=='POST' and x['path']=='/v2/pods'][-1]['body']
import re; ok=bool(re.fullmatch(r'paperpath-[0-9a-f]{12}-run-[0-9a-f]{12}', c['name'])) and c.get('stopAt') and c['restarts']=={'policy':'NEVER','terminateOnExit':True} and 'mounts' not in c and all(p['status']=='TERMINATED' for p in d['pods'])
print(1 if ok else 0)") "$(printf '%s' "$calls" | python3 -c "import json,sys; d=json.load(sys.stdin); print(len(d['pods']),'pod(s):',', '.join(p['name']+' '+p['status'] for p in d['pods']))")"
  # the monthly cap
  apiSh PUT /runners/runpod '{"monthly_cap": 0.01}' >/dev/null
  click '[data-testid=run-tests]'; waitJs 20 'q("[data-testid=paid-estimate]") && /Can.t start|month/.test(txt("[data-testid=paid-estimate]"))'
  check P6 "a run that could take the month over its cap is refused before anything is rented" '
    const t=txt("[data-testid=paid-estimate]"); return [/Can.t start this run/.test(t) && q("[data-testid=paid-confirm]").disabled, (t.match(/Can.t start this run.{0,170}/)||[t.slice(0,170)])[0]];'
  shot P6-cap
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  apiSh PUT /runners/runpod '{"monthly_cap": 10}' >/dev/null
  # the dead-man switch on a pod: its main process exits at the deadline, and when nobody checks in
  DL=$(python3 -c "import time; print(time.time()+3)")
  DM=$(cd "$ROOT" && uv run python -c "from paperpath.runners import runpod; import json; print(json.dumps(runpod.DEADMAN))")
  P1=$(fakeApi POST /pods "{\"name\":\"paperpath-run-aaaaaaaaaaaa\",\"gpu\":{\"id\":\"NVIDIA RTX A4000\"},\"env\":{\"PP_DEADMAN\":$DM,\"PP_DEADLINE\":\"$DL\",\"PP_IDLE_S\":\"600\"}}" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  P2=$(fakeApi POST /pods "{\"name\":\"paperpath-run-bbbbbbbbbbbb\",\"gpu\":{\"id\":\"NVIDIA RTX A4000\"},\"env\":{\"PP_DEADMAN\":$DM,\"PP_DEADLINE\":\"9999999999\",\"PP_IDLE_S\":\"3\"}}" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  sleep 12
  s1=$(fakeApi GET /pods/$P1 | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])"); s2=$(fakeApi GET /pods/$P2 | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  shcheck P7 "dead-man switch: a pod past its deadline, and one nobody checked on, both end themselves" $([ "$s1" = TERMINATED -a "$s2" = TERMINATED ] && echo 1 || echo 0) "deadline pod $s1 · idle pod $s2 ($(tail -1 $WORK/pods/$P2/pod.log 2>/dev/null))"
  # a leftover PaperPath pod (no live run) is terminated by the check; somebody else's pod is not
  O1=$(fakeApi POST /pods '{"name":"paperpath-run-cccccccccccc","gpu":{"id":"NVIDIA RTX A4000"},"env":{"PP_DEADMAN":"import time; time.sleep(600)"}}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  O2=$(fakeApi POST /pods '{"name":"my-notebook","gpu":{"id":"NVIDIA RTX A4000"},"env":{"PP_DEADMAN":"import time; time.sleep(600)"}}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  go /preferences/compute; sleep 1.5
  click '[data-testid=rp-sweep]'; sleep 3; go /preferences/compute; sleep 1.5
  check P8 "Check for leftover pods terminates the orphaned paperpath pod, says so, and leaves my-notebook alone" '
    const c=txt("[data-testid=runpod-runner]"); return [/Leftover pods were terminated/.test(c) && /paperpath-run-cccccccccccc/.test(c) && !/my-notebook/.test(c), c.slice(0,240)];'
  s3=$(fakeApi GET /pods/$O2 | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  shcheck P9 "the pod PaperPath didn't create is still running" $([ "$s3" = RUNNING ] && echo 1 || echo 0) "my-notebook: $s3"
  fakeApi DELETE /pods/$O2 >/dev/null
  maskpaths; shot P8-sweep
  ;;

N)  # the runs page
  go /runs; sleep 2
  check N1 "Runs lists the local, SSH and RunPod runs with result, runner, time and cost, plus the month's RunPod spend" '
    await waitFor(()=>q("[data-testid=run-row]")); const rows=qa("[data-testid=run-row]").map(r=>norm(r.innerText));
    const rp=rows.find(r=>/RunPod/.test(r)); const ssh=rows.find(r=>/gpu-box/.test(r));
    return [!!rp && /\$\d/.test(rp) && !!ssh && /RunPod this month: <?\$/.test(document.body.innerText), rows.length+" rows · "+(rp||"no runpod row").slice(0,120)];'
  # a live run shows Stop, and Stop works from here
  go "$(IMPL 1)"; sleep 2
  click '[data-testid=runner]'; js 'btnByText("gpu-box").click(); return "ok";' >/dev/null; sleep 1; click '[data-testid=runner-confirm]'; sleep 1
  SOL=$(solution 1); setCode "'import time\ntime.sleep(90)\n' + $SOL"
  click '[data-testid=run-tests]'; sleep 4
  go /runs; waitJs 20 'q("[data-testid=runs-stop]")'
  shot N1-runs
  click '[data-testid=runs-stop]'; waitRun 30
  check N2 "Stop on the runs page ends a live run" '
    await waitFor(()=>!q("[data-testid=runs-stop]"),15000); return [!q("[data-testid=runs-stop]") && /stopped/.test(norm(qa("[data-testid=run-row]")[0].innerText)), norm(qa("[data-testid=run-row]")[0].innerText).slice(0,140)];'
  go "$(IMPL 1)"; sleep 2; setCode "$SOL"
  ;;

Q)  # the open-problems stage
  go "/paths/$(PATHID)"; sleep 2
  check Q1 "the path ends with an Open problems stage that is waiting for the spine" '
    const c=await waitFor(()=>q("[data-testid=last-stage]")); return [!!c && /Open problems/.test(c.innerText) && /to go/.test(c.innerText), norm(c?.innerText).slice(0,140)];'
  click '[data-testid=last-stage-link]'; sleep 1.5
  check Q2 "the stage is locked until every spine paper is done, and nothing about the problems shows" '
    const b=norm(document.body.innerText); return [/Opens when the spine is done/.test(b) && !q("[data-testid=op-reveal]") && !q("[data-testid=op-answer]"), (b.match(/Opens when the spine is done.{0,150}/)||[""])[0]];'
  sql "update path_nodes set status='done' where path_id='$(PATHID)' and is_on_spine=1"
  go "/paths/$(PATHID)/open-problems"; sleep 1.5
  check Q3 "unlocked: one question to answer from what you read; Start stays off until you write a few sentences" '
    await waitFor(()=>q("[data-testid=op-answer]")); return [/main open problems/.test(txt("[data-testid=op-start]")) && q("[data-testid=op-submit]").disabled, txt("[data-testid=op-start] p")];'
  fill '[data-testid=op-answer]' "Small objects are still hard because each downsampling step throws away the detail they are made of. Detectors also break under domain shift when the camera or weather changes. I'm not sure real-time detection on phones is solved."
  shot Q3-answer
  click '[data-testid=op-submit]'
  waitJs 30 'qa("[data-testid=turn-opponent]").length===1'
  check Q4 "the opponent answers with one pointed challenge (streamed in), and the sourced list stays hidden" '
    const o=qa("[data-testid=turn-opponent]"); return [o.length===1 && /\?/.test(o[0].innerText) && !q("[data-testid=op-reveal]"), norm(o[0]?.innerText).slice(0,160)];'
  # M10-1: Stop while the opponent writes ("slowly" makes the dev model write slowly), then Ask again
  fill '[data-testid=op-reply]' "FPN's finest level still has a stride of 4, so a tiny object covers a pixel or two there, because the backbone downsampled it before the pyramid was built. Answer slowly."
  click '[data-testid=op-send]'; waitJs 20 'q("[data-testid=turn-streaming]") && q("[data-testid=op-stop]")'
  shot Q4b-writing
  click '[data-testid=op-stop]'; waitJs 10 'q("[data-testid=op-stopped]")'
  shot Q4b-stopped
  check Q4b "Stop while the opponent writes: the turn is dropped, not counted, and Ask again is offered" '
    return [qa("[data-testid=turn-opponent]").length===1 && !q("[data-testid=turn-streaming]") && !!q("[data-testid=op-again]") && !!q("[data-testid=op-send]") && /Turn 1 of at most 8/.test(document.body.innerText), norm(txt("[data-testid=op-stopped]"))];'
  click '[data-testid=op-again]'; waitJs 60 'qa("[data-testid=turn-opponent]").length===2'
  check Q4c "Ask again: the opponent answers the same message; the stop notice is gone" '
    return [qa("[data-testid=turn-opponent]").length===2 && qa("[data-testid=turn-me]").length===2 && !q("[data-testid=op-stopped]") && !q("[data-testid=op-again]"), norm(qa("[data-testid=turn-opponent]")[1]?.innerText).slice(0,120)];'
  fill '[data-testid=op-reply]' "Probably the domain-shift one gets worse: 50 images can't re-fit the features, though I think fine-tuning only the head would help a bit."
  click '[data-testid=op-send]'; waitJs 30 'qa("[data-testid=turn-opponent]").length===3'
  check Q5 "three turns each way, in order, with the turn count" '
    return [qa("[data-testid=turn-me]").length===3 && qa("[data-testid=turn-opponent]").length===3 && /Turn 3 of at most 8/.test(document.body.innerText), qa(".turn").map(t=>t.classList.contains("me")?"me":"op").join(",")];'
  shot Q5-debate
  click '[data-testid=op-done]'; waitJs 30 'q("[data-testid=op-assessment]")'
  js 'q("[data-testid=op-assessment]").scrollIntoView({block:"start"}); return "ok";' >/dev/null; sleep 0.5; shot Q6-assessment
  check Q6 "I am done: an assessment on five 1–5 scales with a reason each, a verdict, and +15 points" '
    const a=txt("[data-testid=op-assessment]"); return [qa("[data-testid=rubric-row]").length===5 && /\/ 25/.test(a) && /\+15 points/.test(document.body.innerText), a.slice(0,220)];'
  check Q7 "the reveal: the sourced open problems, each with why it is hard and the papers that name it; the ones I missed are marked" '
    const ps=qa("[data-testid=op-problem]"); return [ps.length>=2 && ps.every(p=>/Why it.s hard/.test(p.innerText) && /Named in/.test(p.innerText)) && ps.some(p=>/didn.t raise this/.test(p.innerText)), ps.length+" problems · "+norm(ps[0]?.innerText).slice(0,140)];'
  js 'q("[data-testid=op-reveal]").scrollIntoView({block:"start"}); return "ok";' >/dev/null; sleep 0.5
  shot Q7-reveal
  go /; sleep 2
  check Q8 "Today: the open-problems points are in the legend" '
    const r=q("[data-testid=legend] [data-kind=open_problems]"); return [!!r && /15/.test(r.innerText), norm(r?.innerText)];'
  ;;

X)  # Extend…
  go "/paths/$(PATHID)/open-problems"; sleep 2
  click '[data-testid=op-extend]'; sleep 3
  check X1 "Build a path for this problem starts a child path with the problem as its topic, linked back" '
    await waitFor(()=>q("[data-testid=lineage]"),30000); return [/Extended from/.test(txt("[data-testid=lineage]")) && /an open problem/.test(txt("[data-testid=lineage]")), txt("[data-testid=lineage]")];'
  CHILD=$(sql "select id from paths where extension_kind='open_problem' limit 1")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$CHILD'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  go "/paths/$CHILD"; sleep 2
  shot X1-child
  shcheck X2 "the child path builds through the usual builder into a draft" $([ "$st" = draft ] && echo 1 || echo 0) "$st · $(sql "select title from paths where id='$CHILD'")"
  go "/paths/$(PATHID)"; sleep 2
  click '[data-testid=extend]'; sleep 0.6
  check X3 "the parent lists its extension, and Extend offers fresh papers, a deeper stage, a weak concept and an open problem" '
    const items=qa("[role=menuitem]").map(b=>norm(b.innerText)); const has=(re)=>items.some(i=>re.test(i)); return [has(/^Fresh papers/) && has(/^Go deeper on a stage/) && has(/^A concept you.re weak on/) && has(/^From an open problem/) && /Extensions:/.test(txt("[data-testid=lineage]")), items.join(" | ")];'
  shot X3-extend-menu
  js 'btnByText("Go deeper on a stage…").click(); return "ok";' >/dev/null; sleep 0.8
  js 'q("[data-testid=extend-pick] button").click(); return "ok";' >/dev/null; sleep 3
  check X4 "Go deeper on stage 1 builds another child path from that stage" '
    await waitFor(()=>/a deeper stage/.test(txt("[data-testid=lineage]")),20000); return [/a deeper stage/.test(txt("[data-testid=lineage]")), txt("[data-testid=lineage]")];'
  ;;

L)  # layout at phone and laptop widths
  for w in 390 1280; do
    $AB set viewport $w 860 >/dev/null 2>&1
    for pg in open-problems runs compute; do
      case $pg in open-problems) u="/paths/$(PATHID)/open-problems";; runs) u=/runs;; compute) u=/preferences/compute;; esac
      go "$u"; sleep 2
      check "L$w-$pg" "${pg} page at ${w}px: no horizontal page overflow" '
        const over=document.documentElement.scrollWidth-innerWidth; return [over<=1, "overflow "+over+"px"];'
    done
    go "/paths/$(PATHID)/open-problems"; sleep 2; shot L-$w-open-problems
  done
  $AB set viewport 1440 900 >/dev/null 2>&1
  ;;

Z)  # no page errors; the RunPod key never reached the page or the database
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors"
  k=$( (sqlite3 "$DB" .dump; cat $WORK/server.log) | grep -c rp_fake_test_key)
  shcheck Z2 "the RunPod key is in the keyring only: not in the database or the server log" $([ "$k" = 0 ] && echo 1 || echo 0) "$k occurrences"
  ;;

O)  # live: Claude Code (haiku) as the Socratic opponent for one short session
  if ! command -v claude >/dev/null 2>&1; then shcheck O1 "live Socratic opponent on Claude Code" 0 "skipped: claude CLI not available"; exit 0; fi
  apiSh POST /providers '{"kind":"claude_code","model":"haiku","name":"Claude Code"}' >/dev/null
  CC=$(apiSh GET /providers | python3 -c "import json,sys; print(next(p['id'] for p in json.load(sys.stdin) if p['name']=='Claude Code'))")
  apiSh PUT /routing "{\"socratic\": \"$CC\"}" >/dev/null
  go "/paths/$(PATHID)/open-problems"; sleep 2
  click '[data-testid=op-again]'; sleep 1
  fill '[data-testid=op-answer]' "Small objects are still hard because each downsampling step throws away the detail they are made of. Detectors also fail under domain shift. I'm not sure real-time detection on phones counts as an open problem or just engineering."
  click '[data-testid=op-submit]'
  waitJs 240 'qa("[data-testid=turn-opponent]").length===1'
  check O1 "Claude Code (haiku) challenges the answer with a question grounded in the path's papers" '
    const o=norm(qa("[data-testid=turn-opponent]")[0]?.innerText); return [o.length>60 && /\?/.test(o), o.slice(0,260)];'
  shot O1-live-challenge
  fill '[data-testid=op-reply]' "Feature pyramids add semantics to high-resolution maps, but the finest level is still downsampled, so a 10-pixel object has almost no support there; I think that's why small-object AP stays far below large-object AP."
  click '[data-testid=op-send]'; waitJs 240 'qa("[data-testid=turn-opponent]").length===2'
  check O2 "a second live turn follows up on the reply instead of repeating itself" '
    const o=qa("[data-testid=turn-opponent]").map(x=>norm(x.innerText)); return [o.length===2 && o[1]!==o[0] && o[1].length>60, o[1]?.slice(0,260)];'
  click '[data-testid=op-done]'; waitJs 120 'q("[data-testid=op-assessment]")'
  check O3 "the assessment comes back after a live debate (grader stays on the default model); no second payout" '
    return [!!q("[data-testid=op-assessment]") && /Points are given once per path/.test(txt("[data-testid=op-assessment]")), txt("[data-testid=op-assessment]").slice(0,200)];'
  shot O3-live-assessment
  ;;
esac
