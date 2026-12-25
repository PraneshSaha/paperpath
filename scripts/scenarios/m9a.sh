#!/bin/zsh
# M9a-2/3 acceptance scenarios (docs/phases/M9a.md §9.2, §9.3), driven through a real, headed browser.
# Usage: m9a.sh <section>   S Q X J R D N M G A
#   S setup · Q Questions → Start experiment · X the experiment page (files in the workspace, env, run, entry, outputs)
#   M Modal on FakeModal (PAPERPATH_MODAL_FAKE): Compute card, spending, the cost drawer, a run, the cap, the sweep
#   G M9a-4 machines on FakeModal: Compute's default machine, Where it runs, the Run card's Change, the confirmation
#   J the Journal page · R the Runs page · D removing an experiment · N the M7 notes export (token fix)
#   A alignment (1280 and 390 px)
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR (the scratch server's data folder).
# Runs on the synthetic scholar, the fake model and one imported test PDF (PDFS); the experiment runs on this Mac with uv. The SSH runner
# for experiments is covered by tests/backend/integration/test_journal_api.py (a throwaway local sshd).
set -u
HERE=${0:A:h}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
: ${WORKDIR_FAKE:=${PAPERPATH_MODAL_FAKE:-}}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const btnByText=(t,root=document)=>[...root.querySelectorAll('button,a,[role=menuitem]')].find(b=>norm(b.innerText).startsWith(t));
const setVal=(el,v)=>{const P=el.tagName==='TEXTAREA'?HTMLTextAreaElement:HTMLInputElement; Object.getOwnPropertyDescriptor(P.prototype,'value').set.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};
const setSel=(el,v)=>{el.value=v; el.dispatchEvent(new Event('change',{bubbles:true}));};"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() { sqlite3 "$DB" "$1"; }
jid() { python3 -c "import sys,json;print(json.load(sys.stdin)['id'])"; }
waitPath() { local i st; for i in $(seq 1 60); do st=$(sql "select status from paths where id='$1'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done; }
EXP() { sql "select id from experiments where deleted_at is null order by created_at limit 1"; }

MAIN='from pathlib import Path
import json, time
out = Path("outputs"); out.mkdir(exist_ok=True)
for head in ("binned256", "continuous"):
    sr = 0.41 if head == "binned256" else 0.59
    print(f"{head:>10}  success {sr:.3f}", flush=True)
    time.sleep(1)
    (out / f"{head}.json").write_text(json.dumps({"head": head, "success": sr}))
'

case $SEC in
S)  # a finalised path whose papers can be linked, and an experiment idea from it
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  A=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jid)
  waitPath $A; apiSh POST /paths/$A/finalise >/dev/null
  P=$(sql "select paper_id from path_nodes where path_id='$A' order by order_idx limit 1")
  apiSh POST /research-items "{\"kind\":\"experiment\",\"text\":\"Swap RoI pooling for RoIAlign and compare box accuracy. Run 3 seeds each.\",\"path_id\":\"$A\",\"paper_ids\":[$P]}" >/dev/null
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"Why do region proposals stay the bottleneck once the features are shared?\",\"path_id\":\"$A\"}" >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/import >/dev/null  # a paper in the library to link
  n=$(sql "select count(*) from research_items")
  shcheck S1 "setup: an active path, an experiment idea linked to one of its papers, a question" $([ "$n" = 2 ] && echo 1 || echo 0) "A=$A paper=$P"
  ;;

Q)  # the Research board → Test in an experiment → the experiment page; the idea is under test there and links to it
  go /research; sleep 2
  check Q1 "both items are Open on the board and can be ticked; the idea, opened, offers Test in an experiment (enabled)" '
    await waitFor(()=>qa("[data-testid=column-open] [data-testid=board-card]").length===2); const boxes=qa("[data-testid=board-card] input[type=checkbox]");
    qa("[data-testid=board-card]").find(x=>/RoIAlign/.test(x.innerText)).querySelector("[data-testid=board-open]").click();
    await waitFor(()=>q("[data-testid=bank-item] [data-testid=item-start]"));
    return [boxes.length===2 && !q("[data-testid=item-start]").disabled, boxes.length+" boxes"];'
  click '[data-testid=bank-item] [data-testid=item-start]'; sleep 2
  check Q2 "the drawer is filled from the idea: a short title, the idea shown (not copied into the hypothesis), its paper ticked" '
    await waitFor(()=>q("[data-testid=start-experiment]")); const t=q("#exp-title").value, h=q("#exp-hyp").value; const d=q("[data-testid=start-experiment]").closest("[role=dialog]");
    return [t==="Swap RoI pooling for RoIAlign and compare box accuracy" && h==="" && /3 seeds/.test(txt("[data-testid=test-questions] [aria-label=\"Questions to test\"]")) && /Test in an experiment/.test(d.innerText) && qa("[data-testid=start-experiment] input[type=checkbox]:checked").length===1 && /under test/.test(txt("[data-testid=start-experiment]")), t];'
  shot Q2-start
  click '[data-testid=create-experiment]'; sleep 0.8
  made_toast=$(js 'return toastTxt();')
  check Q3 "Create opens the experiment page; the toast says the question is under test" '
    await waitFor(()=>/\/journal\/exp-/.test(location.pathname) && q("[data-testid=experiment-files]")); return [/under test/.test('"'$made_toast'"') && /RoIAlign/.test(txt("h1")), location.pathname+" · "+'"'$made_toast'"'];'
  shot Q3-experiment
  check Q3b "the experiment lists it under Questions under test, stage testing" '
    await waitFor(()=>q("[data-testid=test-row]")); return [qa("[data-testid=test-row]").length===1 && /RoIAlign/.test(txt("[data-testid=test-row]")) && /testing/.test(txt("[data-testid=test-row] [data-testid=item-stage]")), norm(txt("[data-testid=test-row]")).slice(0,100)];'
  go /research; sleep 2
  check Q4 "Board: the idea is under Testing with its experiment, its own mark still open, and it can be tested again" '
    await waitFor(()=>q("[data-testid=column-testing] [data-testid=board-card]")); const c=q("[data-testid=column-testing] [data-testid=board-card]");
    const r=(await api("/research-items")).body.items.find(x=>/RoIAlign/.test(x.text)); c.querySelector("[data-testid=board-open]").click();
    await waitFor(()=>q("[data-testid=item-experiment]"));
    return [/RoIAlign/.test(c.innerText) && /Tested in/.test(c.innerText) && r.status==="open" && !q("[data-testid=bank-item] [data-testid=item-start]").disabled, norm(q("[data-testid=item-experiment]").innerText)];'
  ;;

X)  # the experiment page's files, the workspace editor saving to disk (M9a §9.11), dropped requirement lines, env install, a run, its entry
  E=$(EXP); go "/journal/$E"; sleep 3
  check X1 "the Files card lists main.py and requirements.txt and the folder path; Open files shows main.py full screen" '
    await waitFor(()=>q("[data-testid=file-link]")); const f=qa("[data-testid=experiment-files] li a").map(a=>norm(a.innerText));
    const card=f.some(x=>/^main\.py/.test(x)) && f.some(x=>/^requirements\.txt/.test(x)) && /experiments\/exp-/.test(txt("[data-testid=experiment-files]"));
    q("[data-testid=open-files]").click();
    await waitFor(()=>window.__ppEditor && q("[data-testid=code-editor]") && /hello from the experiment/.test(window.__ppEditor.getValue()));
    return [card && /\/files$/.test(location.pathname) && txt("h1")==="main.py" && /hello from the experiment/.test(window.__ppEditor.getValue()), f.join(", ")+" · "+txt("h1")];'
  MAINJS=$(python3 -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$MAIN")
  js "window.__ppEditor.setValue($MAINJS); return 'ok';" >/dev/null; sleep 2
  ondisk=$(grep -c "binned256" "$HOMEDIR/experiments/$E/main.py" 2>/dev/null)
  shcheck X2 "typing in the editor saves main.py into the experiment's folder" $([ "${ondisk:-0}" -ge 1 ] && echo 1 || echo 0) "$HOMEDIR/experiments/$E/main.py"
  js 'await openRow("requirements.txt"); await waitFor(()=>txt("h1")==="requirements.txt" && window.__ppEditor && !/binned256/.test(window.__ppEditor.getValue())); return "ok";' >/dev/null; sleep 1
  js 'window.__ppEditor.setValue("numpy\n--extra-index-url https://download.pytorch.org/whl/cu124\n"); return "ok";' >/dev/null; sleep 2.5
  check X3 "a --extra-index-url line is reported as not used, not silently dropped" '
    await waitFor(()=>q("[data-testid=dropped-reqs]")); return [/extra-index-url/.test(txt("[data-testid=dropped-reqs]")), txt("[data-testid=dropped-reqs]").slice(0,100)];'
  shot X3-requirements
  click '[data-testid=ws-run]'; sleep 2
  check X4 "Run waits for the environment: the review lists numpy and pytest, with Install" '
    await waitFor(()=>q("[data-testid=env-confirm]")); const p=qa("[data-testid=pkg]").map(x=>norm(x.innerText));
    return [p.some(x=>/^numpy/.test(x)) && p.some(x=>/^pytest/.test(x)) && /environment for this experiment/i.test(txt("[data-testid=env-confirm]")) && !q("[data-testid=exp-run]"), p.join(" | ")];'
  click '[data-testid=env-install]'
  check X5 "Install builds the environment, then Run appears" '
    const ok=await waitFor(()=>q("[data-testid=exp-run]"), 240000); return [!!ok, ok ? "ready" : txt("[data-testid=env-confirm]").slice(-120)];'
  click '[data-testid=exp-run]'; sleep 1
  check X6 "Run streams the console live and shows Stop while it runs" '
    const ok=await waitFor(()=>/binned256/.test(txt("[data-testid=exp-console]")) && q("[data-testid=exp-stop]"), 60000); return [!!ok, txt("[data-testid=exp-console]").slice(0,80)];'
  shot X6-running
  check X7 "when it ends, the run is listed as succeeded and the journal gets its entry with the log tail" '
    const ok=await waitFor(()=>q("[data-testid=experiment-journal] [data-kind=run]") && /succeeded/.test(txt("[data-testid=experiment-runs]")), 60000);
    const e=q("[data-testid=experiment-journal] [data-kind=run]"); return [!!ok && /continuous\s+success 0.590/.test(norm(e?.querySelector("[data-testid=entry-log]")?.innerText)) && /Local/.test(e.innerText), norm(e?.innerText).slice(0,120)];'
  R=$(sql "select id from impl_runs where experiment_id='$E' order by created_at desc limit 1")
  okout=$([ -f "$HOMEDIR/experiments/$E/runs/$R/outputs/continuous.json" ] && [ -f "$HOMEDIR/experiments/$E/runs/$R/code/main.py" ] && echo 1 || echo 0)
  shcheck X8 "the run's outputs and the code that produced them are kept in the folder under runs/<run>/" $okout "runs/$R/{outputs,code}"
  js 'q("[data-testid=experiment-journal] [data-testid=entry-annotate]").click(); return "ok";' >/dev/null; sleep 1
  js 'setVal(q("[data-testid=experiment-journal] textarea[aria-label=Entry]"), "Continuous beats binned by 0.18 on this subset."); btnByText("Save", q("[data-testid=experiment-journal] [data-kind=run]")).click(); return "ok";' >/dev/null; sleep 1.5
  js 'setVal(q("[data-testid=experiment-journal] textarea[aria-label=\"New entry\"]"), "Next: try 1024 bins."); q("[data-testid=journal-add]").click(); return "ok";' >/dev/null; sleep 1.5
  check X9 "you can write what the run shows under it, and add a note to the experiment" '
    await waitFor(()=>qa("[data-testid=experiment-journal] [data-testid=journal-entry]").length===2); const t=txt("[data-testid=experiment-journal]");
    return [/beats binned by 0.18/.test(t) && /1024 bins/.test(t), qa("[data-testid=experiment-journal] [data-testid=journal-entry]").length+" entries"];'
  js 'setSel(q("[data-testid=experiment-status]"), "done"); return "ok";' >/dev/null; sleep 1.5
  md=$(apiSh GET /experiments/$E/export)
  okmd=$([[ "$md" == "# Swap RoI pooling"* && "$md" == *"beats binned"* && "$md" == *"continuous  success"* && "$md" == *"1024 bins"* ]] && echo 1 || echo 0)
  shcheck X10 "status → done; the Markdown export has the hypothesis, the run with its log, and the notes" $okmd "$(sql "select status from experiments where id='$E'") · $(echo "$md" | wc -l | tr -d ' ') lines"
  click '[data-testid=experiment-export]'; sleep 1
  check X11 "Export Markdown in the page saves the file under the experiment's name" 'await waitFor(()=>/Saved/.test(toastTxt())); return [/Saved swap-roi-pooling.*\.md/.test(toastTxt()), toastTxt()];'
  shot X11-done
  ;;

M)  # Modal on FakeModal: settings, spending, an experiment run through the cost drawer, the cap, the sweep
  go /preferences/compute; sleep 2
  check M1 "Compute shows Spending this month (RunPod and Modal against their caps) and a Modal card, not set up" '
    await waitFor(()=>q("[data-testid=modal-runner]")); const rows=qa("[data-testid=spend-row]").map(r=>norm(r.innerText));
    return [rows.length===2 && /^RunPod/.test(rows[0]) && /^Modal/.test(rows[1]) && /not set up/.test(txt("[data-testid=modal-runner]")), rows.join(" | ")];'
  js 'setVal(q("[data-testid=md-tid]"),"ak-fake-test"); setVal(q("[data-testid=md-sec]"),"as-fake-test"); setVal(q("[data-testid=md-budget]"),"2"); setVal(q("[data-testid=md-cap]"),"10"); return "ok";' >/dev/null; sleep 0.5
  click '[data-testid=md-save]'
  check M2 "Save and test: connected to the workspace; both token fields are cleared and the secret appears nowhere" '
    await waitFor(()=>/connected/.test(txt("[data-testid=modal-runner]")), 20000); const c=txt("[data-testid=modal-runner]");
    return [/fake-workspace/.test(c) && q("[data-testid=md-tid]").value==="" && q("[data-testid=md-sec]").value==="" && !document.body.innerHTML.includes("as-fake-test"), c.slice(0,90)];'
  check M3 "the default machine lists each GPU with its hourly rate (CPU only first), and the rates' date" '
    await waitFor(()=>q("#d-modal-gpu"), 15000); const o=qa("#d-modal-gpu option").map(x=>x.textContent); return [o.length>=5 && o.filter(x=>!/CPU only/.test(x)).every(x=>/\$\d/.test(x)) && /CPU only/.test(o[0]) && /published prices of 20\d\d-/.test(txt("[data-testid=modal-runner]")), o.slice(0,3).join(" | ")];'
  shot M3-modal-settings
  E=$(apiSh POST /experiments '{"title":"Modal smoke on the fake","hypothesis":"The run comes back with its outputs.","paper_ids":[]}' | jid)
  MAINJS=$(python3 -c 'import json,sys;print(json.dumps({"path":"main.py","text":sys.argv[1]}))' "$MAIN")
  apiSh PUT /experiments/$E/file "$MAINJS" >/dev/null
  apiSh PUT /experiments/$E/file '{"path":"requirements.txt","text":""}' >/dev/null
  go "/journal/$E"; sleep 2.5
  js 'setSel(q("[data-testid=exp-runner]"), "modal"); return "ok";' >/dev/null; sleep 1.5
  check M4 "choosing Modal turns Run into Run… (see cost); nothing has run yet" '
    await waitFor(()=>/see cost/.test(txt("[data-testid=exp-run]"))); const n=(await api("/runs")).body.runs.filter(r=>r.runner_kind==="modal").length;
    return [n===0 && /confirm the most it can cost/.test(txt("[data-testid=run-card]")), txt("[data-testid=exp-run]")+" · modal runs: "+n];'
  click '[data-testid=exp-run]'
  check M5 "the drawer shows the rate per second and hour, the longest run, the most it can cost, the limit, the month, what closing does, and the rates date" '
    await waitFor(()=>q("[data-testid=paid-numbers]"), 15000); const t=txt("[data-testid=paid-estimate]");
    return [/up to \$0\.\d{5}\/s/.test(t) && /\/hr/.test(t) && /Longest run/.test(t) && /At most/.test(t) && /Per-run limit/.test(t) && /This month/.test(t) && /close PaperPath/.test(t) && /published rates of/.test(t) && !!q("a[href=\"https://modal.com/settings/usage\"]") && !q("[data-testid=paid-confirm]").disabled, t.slice(0,200)];'
  shot M5-modal-confirm
  click '[data-testid=paid-confirm]'
  check M6 "Start: the console streams from the sandbox and the run succeeds; its journal entry says Modal with a cost" '
    const ok=await waitFor(()=>q("[data-testid=experiment-journal] [data-kind=run]") && /succeeded/.test(txt("[data-testid=experiment-runs]")), 120000);
    const e=q("[data-testid=experiment-journal] [data-kind=run]"); return [!!ok && /Modal/.test(e?.innerText) && /continuous/.test(e?.innerText) && /\$\d/.test(e?.innerText), norm(e?.innerText||txt("[data-testid=run-card]")).slice(0,140)];'
  shot M6-modal-done
  R=$(sql "select id from impl_runs where experiment_id='$E' order by created_at desc limit 1")
  okout=$([ -f "$HOMEDIR/experiments/$E/runs/$R/outputs/continuous.json" ] && echo 1 || echo 0)
  vol=$(ls -d $WORKDIR_FAKE/volumes/*/runs/$R 2>/dev/null | head -1)
  shcheck M7 "the outputs came back into the experiment folder; the run's folder on the Volume was dropped" $([ $okout = 1 ] && [ -z "$vol" ] && echo 1 || echo 0) "runs/$R/outputs · volume folder ${vol:-gone}"
  go /runs; sleep 2
  check M8 "Runs: the Modal row shows its GPU and cost; Modal this month shows in the header" '
    await waitFor(()=>q("[data-testid=run-row]")); const r=qa("[data-testid=run-row]").find(x=>/Modal/.test(x.innerText));
    return [!!r && /\$\d/.test(r.innerText) && /Modal this month/.test(txt("header")), norm(r?.innerText).slice(0,120)+" · "+txt("header").slice(0,80)];'
  apiSh PUT /runners/modal '{"monthly_cap": 0.5}' >/dev/null
  go "/journal/$E"; sleep 2.5; click '[data-testid=exp-run]'
  check M9 "a run that could take Modal over its monthly cap is refused in the drawer: Start disabled, the reason given" '
    await waitFor(()=>/Can.t start/.test(txt("[data-testid=paid-estimate]")), 15000); const t=txt("[data-testid=paid-estimate]");
    return [q("[data-testid=paid-confirm]").disabled && /month/.test(t), (t.match(/Can.t start this run.{0,160}/)||[t.slice(0,160)])[0]];'
  shot M9-modal-cap
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  apiSh PUT /runners/modal '{"monthly_cap": 10}' >/dev/null
  go /preferences/compute; sleep 2; click '[data-testid=md-sweep]'; sleep 1
  check M10 "Check for leftover sandboxes: none left behind by the run" '
    await waitFor(()=>/leftover/i.test(toastTxt())); return [/No leftover PaperPath sandboxes/.test(toastTxt()), toastTxt()];'
  check M11 "the spending table now shows the Modal run's cost against its cap" '
    const r=qa("[data-testid=spend-row]").find(x=>/^Modal/.test(norm(x.innerText))); const m=r?.querySelector("[role=meter]");
    return [!!r && /<\$0\.01|\$0\.\d\d/.test(r.innerText) && !/^Modal\s+\$0\.00/.test(norm(r.innerText)) && Number(m?.getAttribute("aria-valuenow"))>=0 && (await api("/runs")).body.spent.modal>0, norm(r?.innerText)+" · spent "+(await api("/runs")).body.spent.modal];'
  ;;

G)  # M9a-4 on FakeModal: Compute's default machine, Where it runs in Start experiment, the Run card's Change, the confirmation
  apiSh PUT /runners/modal '{"token_id":"ak-fake-test","token_secret":"as-fake-test","budget":2,"monthly_cap":10}' >/dev/null
  go /preferences/compute; sleep 2.5
  check G1 "Compute: Modal's default machine is the shared picker: every GPU up to B300 with its own rate, cores and memory, and the price split" '
    const m=await waitFor(()=>q("[data-testid=modal-default-machine] [data-testid=machine-modal]"), 15000); await waitFor(()=>q("[data-testid=modal-default-machine] [data-testid=mp-split]"), 15000);
    const o=qa("#d-modal-gpu option").map(x=>norm(x.textContent)); const s=txt("[data-testid=modal-default-machine] [data-testid=mp-split]");
    return [["T4","RTX PRO 6000","H200","B200","B300"].every(g=>o.some(x=>x.startsWith(g))) && o.filter(x=>x!=="CPU only").every(x=>/\$\d/.test(x)) && !!q("#d-modal-cpu") && !!q("#d-modal-mem") && /GPU .*\+ CPU and memory up to .*= up to/.test(s), o.length+" GPUs · "+s.slice(0,120)];'
  js 'setSel(q("#d-modal-gpu"), ""); return "ok";' >/dev/null; sleep 1.2
  js 'setSel(q("#d-modal-cpu"), "1"); return "ok";' >/dev/null; sleep 1.2
  js 'setSel(q("#d-modal-mem"), "2"); return "ok";' >/dev/null; sleep 1.2
  click '[data-testid=md-save]'; sleep 2
  check G2 "saving the default machine: CPU only, 1 core, 2 GiB is what Modal now starts from" '
    const s=(await api("/runners")).body.modal; return [s.machine.gpu==="" && s.machine.cpu===1 && s.machine.memory_gib===2, JSON.stringify(s.machine)];'
  shot G2-compute-default
  go "/research?view=journal"; sleep 2; click '[data-testid=new-experiment]'; sleep 1.5
  fill '#exp-title' 'Machine choice on the fake'
  js 'btnByText("Modal", q("[data-testid=start-where]")).click(); return "ok";' >/dev/null; sleep 2
  check G3 "Start experiment: Where it runs lists the runners; choosing Modal shows the picker preset from the Compute defaults" '
    await waitFor(()=>q("[data-testid=start-where] [data-testid=machine-modal] #se-gpu"), 15000); const w=txt("[data-testid=start-where]");
    return [/This Mac|Local/.test(w) && /Modal/.test(w) && q("#se-gpu").value==="" && q("#se-cpu").value==="1" && q("#se-mem").value==="2" && /defaults in Compute/.test(w), w.slice(0,160)];'
  js 'setSel(q("#se-gpu"), "T4"); return "ok";' >/dev/null; sleep 2
  check G4 "picking T4 re-prices the machine from the server: the GPU part appears in the split" '
    await waitFor(()=>/GPU \$0\.5\d\/hr/.test(txt("[data-testid=start-where] [data-testid=mp-split]")), 10000); return [true, txt("[data-testid=start-where] [data-testid=mp-split]").slice(0,110)];'
  shot G4-start-where
  click '[data-testid=create-experiment]'; sleep 3
  E=$(sql "select id from experiments where title='Machine choice on the fake' and deleted_at is null")
  check G5 "Create: the experiment runs on Modal with the chosen machine saved; the Run card says it, without the defaults pill" '
    await waitFor(()=>q("[data-testid=exp-machine]") && /T4/.test(txt("[data-testid=exp-machine]")), 15000); const e=(await api("/experiments/'$E'")).body;
    return [e.runner_id==="modal" && e.machines.modal.gpu==="T4" && e.machines.modal.cpu===1 && e.machines.modal.memory_gib===2 && !/Compute defaults/.test(txt("[data-testid=exp-machine]")), txt("[data-testid=exp-machine]")+" · "+JSON.stringify(e.machines)];'
  SLOWJS=$(python3 -c 'import json;print(json.dumps({"path":"main.py","text":"import time\nfor i in range(8):\n    print(\"tick\", i, flush=True)\n    time.sleep(1)\n"}))')
  apiSh PUT /experiments/$E/file "$SLOWJS" >/dev/null
  apiSh PUT /experiments/$E/file '{"path":"requirements.txt","text":""}' >/dev/null
  click '[data-testid=exp-machine-change]'; sleep 2
  js 'setSel(q("#em-mem"), "4"); return "ok";' >/dev/null; sleep 1.2
  click '[data-testid=exp-machine-save]'; sleep 2
  check G6 "Change opens the same picker; Save stores 4 GiB for the next runs and the line updates" '
    await waitFor(()=>/4 GiB/.test(txt("[data-testid=exp-machine]")), 10000); const e=(await api("/experiments/'$E'")).body;
    return [e.machines.modal.memory_gib===4 && /saved/i.test(toastTxt()+txt("[data-testid=run-card]")), txt("[data-testid=exp-machine]")];'
  click '[data-testid=exp-run]'
  check G7 "Run… (see cost): the confirmation shows the experiment machine, the split, at most, and that Start saves a change" '
    await waitFor(()=>q("[data-testid=paid-numbers]") && q("#pc-gpu"), 15000); const t=txt("[data-testid=paid-estimate]");
    return [q("#pc-gpu").value==="T4" && q("#pc-cpu").value==="1" && q("#pc-mem").value==="4" && /up to \$0\.\d{5}\/s/.test(t) && /At most/.test(t) && /saved for this experiment when you press Start/.test(t) && /worst case against your cap/.test(t), t.slice(0,180)];'
  js 'setSel(q("#pc-cpu"), "2"); return "ok";' >/dev/null; sleep 2
  $AB press Escape >/dev/null 2>&1; sleep 1
  check G8 "a change in the confirmation, then Cancel: the experiment keeps its machine (estimates never save)" '
    const e=(await api("/experiments/'$E'")).body; return [e.machines.modal.cpu===1, JSON.stringify(e.machines.modal)];'
  click '[data-testid=exp-run]'; waitJs 15 'q("#pc-budget")'
  js 'const b=q("#pc-budget"); setVal(b,"0.05"); b.dispatchEvent(new Event("blur")); b.dispatchEvent(new FocusEvent("focusout",{bubbles:true})); return "ok";' >/dev/null; sleep 2.5
  check G9 "a per-run limit that buys less than the time limit says when the run stops, and Start stays allowed" '
    await waitFor(()=>/stops after/.test(txt("[data-testid=pc-longest]")), 10000); return [/stops after \d+ min: your per-run limit of \$0\.05/.test(txt("[data-testid=pc-longest]")) && !q("[data-testid=paid-confirm]").disabled, txt("[data-testid=pc-longest]")];'
  shot G9-stops-after
  js 'const b=q("#pc-budget"); setVal(b,"2"); b.dispatchEvent(new FocusEvent("focusout",{bubbles:true})); b.dispatchEvent(new Event("blur")); return "ok";' >/dev/null; sleep 2
  js 'setSel(q("#pc-cpu"), "2"); return "ok";' >/dev/null; sleep 2.5
  click '[data-testid=paid-confirm]'
  check G10 "Start saves the confirmed machine (2 cores) and the run keeps it; Change waits while the run is going" '
    await waitFor(()=>q("[data-testid=exp-machine-change]")?.disabled, 20000); const e=(await api("/experiments/'$E'")).body; const r=(await api("/impl/runs/"+e.live_run)).body;
    return [e.machines.modal.cpu===2 && r.remote?.machine?.cpu===2 && r.remote?.machine?.memory_gib===4 && /next run/.test(txt("[data-testid=run-card]")), JSON.stringify(r.remote?.machine)+" · "+txt("[data-testid=exp-machine]")];'
  shot G10-live
  check G11 "the run succeeds on that machine and the Runs page names it" '
    await waitFor(()=>/succeeded/.test(txt("[data-testid=experiment-runs]")), 90000); const rr=(await api("/runs")).body.runs.find(x=>x.experiment?.id==="'$E'");
    return [!!rr && /T4 · 2 cores · 4 GiB/.test(rr.remote?.machine_name||""), rr?.remote?.machine_name];'
  ;;
J)  # the Journal page: nav, timeline by day, filters, a free note about a paper, the experiments list
  go /; sleep 1.5
  js 'qa("nav a").find(a=>norm(a.innerText)==="Research").click(); return "ok";' >/dev/null; sleep 2
  click '[data-testid=view-journal]'; sleep 1.5
  check J1 "Research is in the nav after Library (no Questions or Journal items); its Journal view opens the timeline, grouped by day" '
    await waitFor(()=>q("[data-testid=journal-timeline] [data-testid=journal-entry]")); const nav=qa("nav[aria-label=Main] a").map(a=>norm(a.innerText));
    return [location.pathname==="/research" && /view=journal/.test(location.search) && nav.indexOf("Research")===nav.indexOf("Library")+1 && !nav.includes("Questions") && !nav.includes("Journal") && /^today$/i.test(txt("[data-testid=journal-timeline] h3")), nav.join(",")];'
  js 'btnByText("Runs", q("[data-testid=journal-timeline] [role=group]")).click(); return "ok";' >/dev/null; sleep 1.5
  check J2 "Runs shows only run entries" '
    await waitFor(()=>qa("[data-testid=journal-timeline] [data-testid=journal-entry]").length>0); const k=qa("[data-testid=journal-timeline] [data-testid=journal-entry]").map(e=>e.dataset.kind);
    return [k.length>0 && k.every(x=>x==="run"), k.join(",")];'
  js 'btnByText("All", q("[data-testid=journal-timeline] [role=group]")).click(); return "ok";' >/dev/null; sleep 1
  js 'btnByText("About a paper", q("[data-testid=journal-composer]")).click(); return "ok";' >/dev/null; sleep 0.8
  fill '[data-testid=journal-composer] [data-testid=paper-search] input' 'grid'; sleep 2
  js 'const b=q("[data-testid=journal-composer] [data-testid=paper-search] li button"); if(!b) return "none"; b.click(); return "ok";' >/dev/null; sleep 0.8
  js 'setVal(q("[data-testid=journal-composer] textarea"), "Every bottleneck question here is about where precision is lost."); q("[data-testid=journal-add]").click(); return "ok";' >/dev/null; sleep 1.5
  check J3 "a free note, about a paper, lands at the top of Today" '
    await waitFor(()=>/precision is lost/.test(txt("[data-testid=journal-timeline] [data-testid=journal-entry]"))); const e=q("[data-testid=journal-timeline] [data-testid=journal-entry]");
    return [/precision is lost/.test(e.innerText) && /note/.test(e.innerText) && e.querySelectorAll("a[href^=\"/read/\"]").length===1, norm(e.innerText).slice(0,120)];'
  check J4 "the experiments list shows it with its status and its last entry" '
    const c=q("[data-testid=experiment-card]"); return [!!c && /RoIAlign/.test(c.innerText) && /done/.test(c.innerText) && /last entry today/.test(c.innerText), norm(c?.innerText)];'
  shot J4-journal
  js 'setSel(q("[aria-label=Experiment]"), q("[aria-label=Experiment] option:nth-child(2)").value); return "ok";' >/dev/null; sleep 1.5
  check J5 "filtering by experiment hides the free note" '
    await waitFor(()=>!/precision is lost/.test(txt("[data-testid=journal-timeline]"))); return [qa("[data-testid=journal-timeline] [data-testid=journal-entry]").length===2, qa("[data-testid=journal-timeline] [data-testid=journal-entry]").length+" entries"];'
  click '[data-testid=new-experiment]'; sleep 1
  check J6 "New experiment opens a blank form (title, hypothesis, papers)" '
    await waitFor(()=>q("[data-testid=start-experiment]")); return [q("#exp-title").value==="" && q("[data-testid=create-experiment]").disabled, txt("[role=dialog] h2")];'
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  ;;

R)  # the Runs page lists the experiment run and links to it; spend per paid provider
  go /runs; sleep 2
  check R1 "Runs lists the experiment's run as a Command, linked to the experiment; RunPod spend shows" '
    await waitFor(()=>q("[data-testid=run-row]")); const r=q("[data-testid=run-row]"); const a=r.querySelector("a[href^=\"/journal/exp-\"]");
    return [!!a && /experiment/.test(r.innerText) && /Command/.test(r.innerText) && /finished/.test(r.innerText) && /RunPod this month/.test(txt("header")), norm(r.innerText).slice(0,120)];'
  shot R1-runs
  ;;

D)  # removing an experiment moves its folder aside; it leaves the journal; its idea goes back to Start experiment
  E=$(EXP); go "/journal/$E"; sleep 2.5
  js 'btnByText("Remove").click(); return "ok";' >/dev/null; sleep 0.6
  click '[data-testid=experiment-remove-confirm]'; sleep 0.8
  rm_toast=$(js 'return toastTxt();')
  check D1 "Remove → Research, Journal view; the toast names where the folder went" '
    await waitFor(()=>location.pathname==="/research" && /view=journal/.test(location.search)); return [/moved to .*\.trash-/.test('"'$rm_toast'"'), '"'$rm_toast'"'.slice(0,140)];'
  moved=$(ls -d $HOMEDIR/experiments/$E.trash-* 2>/dev/null | head -1)
  okm=$([ -n "$moved" ] && [ -f "$moved/main.py" ] && [ ! -e "$HOMEDIR/experiments/$E" ] && echo 1 || echo 0)
  shcheck D2 "the folder was moved aside with its files, not deleted" $okm "${moved:-missing}"
  check D3 "its entries and card are gone; the free note stays" '
    await waitFor(()=>!q("[data-testid=experiment-card]")); return [/precision is lost/.test(txt("[data-testid=journal-timeline]")) && qa("[data-testid=journal-timeline] [data-testid=journal-entry]").length===1, qa("[data-testid=journal-entry]").length+" entries"];'
  ;;

N)  # the M7 notes export (a plain link sent no token: 403) now saves through the shared download
  P=$(sql "select paper_id from paper_files limit 1"); go "/read/$P"; sleep 3
  click '[data-testid=export-menu]'; sleep 0.6
  js 'btnByText("Notes & passes (Markdown)").click(); return "ok";' >/dev/null; sleep 1.2
  saved=$(js 'return toastTxt();')
  check N1 "Reader → Export → Notes & passes (Markdown) saves the file (no 403)" 'return [/Saved .*\.notes\.md/.test('"'$saved'"'), '"'$saved'"'];'
  ;;

A)  # alignment: no sideways scroll at 1280 and 390 px; screenshots for review
  E=$(apiSh POST /experiments '{"title":"Alignment check: a long experiment title that has to wrap on a phone","hypothesis":"Long text wraps.","paper_ids":[]}' | jid)
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    for p in "/research?view=journal" "/journal/$E" /research /runs /preferences/compute; do
      go "$p"; sleep 2.5
      n=$(echo "$p" | tr '/?=' '___')
      check "A$w$n" "no horizontal scroll at ${w}px on $p, and nothing spills out of a card" 'await sleep(500);
        const spill=qa(".card").flatMap(c=>{const r=c.getBoundingClientRect(); return [...c.querySelectorAll("*")].filter(x=>{const b=x.getBoundingClientRect(); return b.width>0 && b.right>r.right+1 && getComputedStyle(x).position!=="fixed" && !x.closest(".overflow-auto,.overflow-x-auto,.cm-editor,[class*=overflow-hidden]");}).map(x=>x.tagName+"."+(x.className||"").toString().slice(0,30));});
        return [document.documentElement.scrollWidth<=innerWidth+1 && spill.length===0, document.documentElement.scrollWidth+"/"+innerWidth+(spill.length?" spill: "+spill.slice(0,3).join(", "):"")];'
      shot "A-$w$n"
    done
  done
  $AB set viewport 1280 900 >/dev/null 2>&1
  ;;
esac
