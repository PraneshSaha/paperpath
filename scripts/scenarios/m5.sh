#!/bin/zsh
# M5 acceptance scenarios (docs/testing/M5-scenarios.md), driven through a real, headed browser.
# Usage: m5.sh <section>   run order: S A E W T H D B C L Z   (O: live Claude Code on impl, last)
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (server data folder), PDFS (M2 fixture PDFs).
# The server runs with PAPERPATH_DEV=1 PAPERPATH_SCHOLAR=synthetic; uv must be on PATH (exercise envs).
set -u
HERE=${0:A:h}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const lvl=async(id)=>(await api('/impl/levels/'+id)).body;
const node=async(id)=>(await api('/impl/node/'+id)).body;
const editor=()=>window.monaco_last;
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
waitJs() {  # waitJs SECS '<expr>'
  local i r; for i in $(seq 1 $(( $1 / 2 ))); do
    r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2
  done; return 1
}
sql() { sqlite3 "$DB" "$1"; }
PATHID() { sql "select id from paths where status='active' order by created_at desc limit 1"; }
NODE1() { sql "select id from path_nodes where path_id='$(PATHID)' order by order_idx limit 1"; }
PAPER1() { sql "select paper_id from path_nodes where id='$(NODE1)'"; }
LEVEL() { sql "select l.id from impl_levels l join impl_exercises e on e.id=l.exercise_id where e.path_node_id='$(NODE1)' and l.level=$1"; }
IMPL() { echo "/paths/$(PATHID)/papers/$(NODE1)/reproduce${1:+?level=$1}"; }   # Guided reproduction (M16)
# type into Monaco through the page: select all, then replace with the given text (as a paste would)
setCode() {  # setCode '<js string expression>'
  js "const ed = await waitFor(()=>window.__ppEditor); ed.focus(); ed.setValue($1); return 'ok';" >/dev/null
  sleep 1.2  # the autosave debounce is 800 ms
}
solution() {  # the dev fake's reference solution for level $1, as a JS string literal
  (cd "$HERE/../.." && uv run python -c "
import json,sys; from paperpath.llm.dev_fakes import impl_level
d=impl_level('Write level $1 why your previous attempt failed validation'); print(json.dumps(d['solution'][0]['content']))")
}

case $SEC in
S)  # setup through the API (the same calls the UI makes): fake model, synthetic topic path, finalise, a PDF
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$(PAPER1)/upload >/dev/null
  for i in $(seq 1 30); do s=$(sql "select parse_status from paper_files where paper_id=$(PAPER1) order by id desc limit 1"); [ "$s" = parsed ] && break; sleep 2; done
  sql "update path_nodes set implementability='full' where id='$(NODE1)'"
  shcheck S1 "setup: active path, first paper has a parsed PDF and is tagged fully implementable" $([ "$s" = parsed ] && echo 1 || echo 0) "path $P, parse $s, impl $(sql "select implementability from path_nodes where id='$(NODE1)'")"
  ;;
A)  # authoring: open level 1, it is written and waits for its environment
  go "$(IMPL)"; sleep 1.5
  check A1 "Guided reproduction (optional): the stepper shows Read · Quiz with the Reproduce chip beside it, three level pills, and Level 1 offers to be written (4 points)" '
    await waitFor(()=>q("[data-testid=open-level]"));
    const s = txt("nav.psteps"); const pills = qa("[data-testid^=lvl-]").map(b=>norm(b.innerText)+(b.disabled?"(off)":""));
    return [/Read.*Quiz/.test(s) && /Guided reproduction · optional/.test(txt("[data-testid=guided-label]")) && !!q("[data-testid=reproduce-chip]") && pills.length===3 && pills[1].includes("(off)") && /focus points \(4\)/.test(txt("[data-testid=open-level]")), s+" · "+pills.join(", ")];'
  shot A1-open-level
  click '[data-testid=open-level-btn]'
  waitJs 60 'q("[data-testid=env-confirm]")'
  L1=$(LEVEL 1)
  check A2 "the level is written by the model and validated once its environment exists: it asks for that environment first" '
    const L = q("[data-testid=level-status]")?.dataset.status; const v = await lvl("'$L1'");
    return [L==="needs_env" && v.status==="needs_env" && v.attempts===1 && v.solution===null, "status "+L+", attempts "+v.attempts];'
  ;;

E)  # env confirm + install
  check E1 "env confirmation: pinned packages, all on the usual list, a size line, the not-a-sandbox sentence, and Install" '
    const c = q("[data-testid=env-confirm]"); const pk = qa("[data-testid=pkg]").map(e=>norm(e.innerText));
    return [pk.join(",")==="numpy==2.5.5,pytest==9.2.0" && qa("[data-testid=pkg][data-allowlisted=false]").length===0 && /isn.t a security sandbox/.test(c.innerText) && !!q("[data-testid=env-size]") && !!q("[data-testid=env-install]"), pk.join(", ")+" · "+txt("[data-testid=env-size]")];'
  shot E1-env-confirm
  click '[data-testid=env-install]'
  sleep 2
  check E2 "Install streams uv output into a console while it runs" '
    const ok = await waitFor(()=>q("[data-testid=env-log]") || q("[data-testid=code-editor]"), 30000);
    return [!!ok, q("[data-testid=env-log]") ? norm(q("[data-testid=env-log]").innerText).slice(-120) : "finished before the first screenshot"];'
  waitJs 120 'q("[data-testid=code-editor]")'
  L1=$(LEVEL 1)
  H=$(sql "select env_hash from impl_levels where id='$L1'")
  check E3 "after install the level is validated (tests pass on the solution, fail on the skeleton) and opens: the env lives in envs/<hash>" '
    const v = await lvl("'$L1'"); return [v.status==="ready" && v.env.status==="ready" && v.env.size_bytes>1e6 && !!q("[data-testid=code-editor]"), "status "+v.status+", env "+v.env.status+" "+Math.round(v.env.size_bytes/1e6)+" MB"];'
  shcheck E4 "the env folder exists under the data folder with its own python" $([ -x "$HOMEDIR/envs/$H/bin/python" ] && echo 1 || echo 0) "$HOMEDIR/envs/$H"
  shot E3-workspace
  ;;

W)  # workspace: tabs, tests read-only, autosave, reload, reset, refused paths
  L1=$(LEVEL 1)
  check W1 "file tabs: ops.py and the read-only test file; the spec, checklist and the paper passage" '
    const tabs = qa("[data-testid=ftab]").map(b=>norm(b.innerText)); const tt = qa("[data-testid=ftab-test]").map(b=>norm(b.innerText));
    return [tabs.join()==="ops.py" && tt.join()==="tests/test_ops.py" && qa("[data-testid=spec] input[type=checkbox]").length===4 && /From the paper/i.test(txt("[data-testid=spec]")), tabs+" · "+tt];'
  click '[data-testid=ftab-test]'; sleep 1.5
  check W2 "the tests tab shows the hidden tests and refuses edits" '
    const ed = await waitFor(()=>window.__ppEditor); const ro = ed.getRawOptions().readOnly; const v = ed.getValue();
    return [ro===true && /def test_iou_half_overlap/.test(v), "readOnly "+ro+", "+v.split("\n").length+" lines"];'
  shot W2-tests-readonly
  click '[data-testid=ftab]'; sleep 1.5
  setCode '"# my attempt\n" + window.__ppEditor.getValue()'
  waitJs 10 'norm(q("[data-testid=save-state]")?.innerText)==="Saved"'
  WS=$(sql "select w.dir_path from impl_workspaces w join impl_levels l on l.exercise_id=w.exercise_id where l.id='$L1'")
  shcheck W3 "typing autosaves (800 ms debounce) to the workspace on disk" $(head -1 "$WS/ops.py" | grep -q "my attempt" && echo 1 || echo 0) "$(head -1 "$WS/ops.py") · $WS/ops.py"
  go "$(IMPL 1)"; sleep 2
  check W4 "a reload keeps the edit" '
    const ed = await waitFor(()=>window.__ppEditor && q("[data-testid=code-editor]") && window.__ppEditor);
    await waitFor(()=>/^# my attempt/.test(ed.getValue()), 5000);
    return [/^# my attempt/.test(ed.getValue()), ed.getValue().split("\n")[0]];'
  click '[data-testid=reset-file]'; sleep 1.5
  check W5 "Reset file brings the skeleton back (with a toast)" '
    const v = window.__ppEditor.getValue(); return [!/my attempt/.test(v) && /TODO/.test(v) && /back to the skeleton/.test(toastTxt()), toastTxt()];'
  check W6 "paths outside the workspace, hidden files, other extensions and the tests are refused" '
    const bad = ["../x.py","/etc/passwd","tests/test_ops.py",".env","run.sh","a/b/c/d.py"]; const r = [];
    for (const p of bad) r.push((await api("/impl/levels/'$L1'/files",{method:"PUT",json:{path:p,content:"x"}})).status);
    return [r.every(x=>x===400), bad.map((b,i)=>b+"→"+r[i]).join(" ")];'
  ;;

T)  # tests: fail → diff → Explain → fix → pass → points; Stop
  L1=$(LEVEL 1)
  go "$(IMPL 1)"; sleep 2
  click '[data-testid=reset-file]'; sleep 1  # start from the skeleton
  click '[data-testid=run-tests]'
  waitJs 60 'q("[data-testid=run-summary]")'
  check T1 "Run tests on the skeleton: six failing tests, each with its description and the assertion text" '
    const rows = qa("[data-testid=test-row]"); const f = rows.filter(r=>r.dataset.outcome==="failed");
    return [rows.length===6 && f.length===6 && f.every(r=>r.querySelector(".diff") && r.querySelector("[data-testid=explain]")) && /0 \/ 6 passing/.test(txt("[data-testid=run-summary]")), txt("[data-testid=run-summary]")];'
  shot T1-failing
  click '[data-testid=side-console]'; sleep 0.8
  check T2 "the console keeps the pytest output" '
    const c = txt("[data-testid=console]"); return [/failed/.test(c) && /NotImplementedError/.test(c), c.slice(-100)];'
  click '[data-testid=side-tests]'; sleep 0.5
  click '[data-testid=explain]'
  waitJs 30 'q("[data-testid=hint][data-kind=explain]")'
  check T3 "Explain this failure: a conceptual explanation in the Hints tab, not the fix" '
    const h = q("[data-testid=hint][data-kind=explain]"); return [!!h && /Why test_iou_identical_boxes fails/i.test(h.innerText) && !/def iou/.test(h.innerText), norm(h?.innerText).slice(0,140)];'
  shot T3-explain
  SOL1=$(solution 1)
  click '[data-testid=ftab]'; sleep 1
  setCode "$SOL1"
  waitJs 10 'norm(q("[data-testid=save-state]")?.innerText)==="Saved"'
  click '[data-testid=side-tests]'; sleep 0.3
  click '[data-testid=run-tests]'
  waitJs 60 'q("[data-testid=run-summary]") && /6 \/ 6/.test(txt("[data-testid=run-summary]"))'
  check T4 "write the answer: 6 / 6 passing, the level shows passed · +4 and its pill turns green" '
    await waitFor(()=>/passed/.test(document.body.innerText));
    const v = await lvl("'$L1'"); return [/6 \/ 6 passing/.test(txt("[data-testid=run-summary]")) && v.passed && v.points_awarded===4 && q("[data-testid=lvl-1]").classList.contains("done"), txt("[data-testid=run-summary]")+" · awarded "+v.points_awarded];'
  shot T4-passing
  go "/"; sleep 2
  check T5 "Today: the legend has Implementation · 1 level with 4 points" '
    await waitFor(()=>q("[data-testid=legend] [data-kind=impl]")); const t = norm(q("[data-testid=legend] [data-kind=impl]").innerText);
    return [/Implementation · 1 level/.test(t) && /4/.test(t), t];'
  go "$(IMPL 1)"; sleep 2
  setCode '"import time\ntime.sleep(60)\n" + window.__ppEditor.getValue()'
  waitJs 10 'norm(q("[data-testid=save-state]")?.innerText)==="Saved"'
  click '[data-testid=run-tests]'
  waitJs 20 'q("[data-testid=stop-run]")'
  sleep 2
  T0=$(date +%s)
  click '[data-testid=stop-run]'
  waitJs 20 'q("[data-testid=run-summary]") && /Stopped/.test(txt("[data-testid=run-summary]"))'
  check T6 "Stop ends a run that would sleep for a minute: the process group is killed, the result says Stopped" '
    return [/Stopped/.test(txt("[data-testid=run-summary]")) && !!q("[data-testid=run-tests]"), txt("[data-testid=run-summary]")+" after '$(( $(date +%s) - T0 ))' s"];'
  setCode "$SOL1"
  ;;

H)  # hints and the solution on level 2 (whose first draft fails validation)
  go "$(IMPL 2)"; sleep 1.5
  click '[data-testid=open-level-btn]'
  waitJs 120 'q("[data-testid=code-editor]")'
  L2=$(LEVEL 2)
  check H1 "level 2 reuses the same env (no confirmation) and its first draft failed validation: the second one is used" '
    const v = await lvl("'$L2'"); return [v.status==="ready" && v.attempts===2 && v.env.status==="ready" && /\[\[5, 7\], \[13, 15\]\]/.test(v.tests[0].content), "attempts "+v.attempts];'
  click '[data-testid=side-hints]'; sleep 0.5
  for i in 1 2 3; do click '[data-testid=get-hint]'; waitJs 20 "qa('[data-testid=hint][data-kind=hint]').length===$i"; done
  check H2 "hints escalate: conceptual, then the line, then a partial snippet; then no more hints" '
    const h = qa("[data-testid=hint][data-kind=hint]").map(e=>norm(e.querySelector(".label").innerText));
    return [h.length===3 && /conceptual/i.test(h[0]) && /line/i.test(h[1]) && /snippet/i.test(h[2]) && !!qa("[data-testid=hint]")[2].querySelector("pre,code") && !q("[data-testid=get-hint]"), h.join(" | ")];'
  shot H2-hints
  click '[data-testid=show-solution]'
  check H3 "Show solution asks first and says the level then counts as assisted (half points)" '
    return [/assisted \(half points\)/.test(txt("[data-testid=hints-panel]")) && !!q("[data-testid=confirm-solution]"), txt("[data-testid=hints-panel]").slice(-90)];'
  click '[data-testid=confirm-solution]'
  waitJs 10 'q("[data-testid=ftab-solution]")'
  check H4 "the solution opens read-only in its own tab and the level is marked assisted" '
    const ed = await waitFor(()=>window.__ppEditor); await waitFor(()=>ed.getRawOptions().readOnly===true && /def roi_pool/.test(ed.getValue()), 5000); const v = await lvl("'$L2'");
    return [v.solution_seen && v.assisted && ed.getRawOptions().readOnly===true && /def roi_pool/.test(ed.getValue()) && /assisted/.test(txt("[data-testid=lvl-2]")), "assisted "+v.assisted];'
  shot H4-solution
  SOL2=$(solution 2)
  click '[data-testid=ftab]'; sleep 1
  setCode "$SOL2"
  waitJs 10 'norm(q("[data-testid=save-state]")?.innerText)==="Saved"'
  click '[data-testid=side-tests]'; sleep 0.3
  click '[data-testid=run-tests]'
  waitJs 60 'q("[data-testid=run-summary]") && /4 \/ 4/.test(txt("[data-testid=run-summary]"))'
  check H5 "passing an assisted level earns half: +3 instead of 6" '
    const v = await waitFor(async()=>{ const x = await lvl("'$L2'"); return x.passed && x; }, 5000) || await lvl("'$L2'"); return [v.passed && v.points_awarded===3, "awarded "+v.points_awarded];'
  ;;

H2)  # re-check H2 on the hints already given
  go "$(IMPL 2)"; sleep 2
  click '[data-testid=side-hints]'; sleep 1
  check H2 "hints escalate: conceptual, then the line, then a partial snippet; then no more hints" '
    const h = qa("[data-testid=hint][data-kind=hint]").map(e=>norm(e.querySelector(".label").innerText));
    return [h.length===3 && /conceptual/i.test(h[0]) && /line/i.test(h[1]) && /snippet/i.test(h[2]) && !!qa("[data-testid=hint]")[2].querySelector("pre,code") && !q("[data-testid=get-hint]"), h.join(" | ")];'
  ;;

D)  # level 3: its own env (tensorboard), the synthetic subset, the picker, a gated set
  go "$(IMPL 3)"; sleep 1.5
  click '[data-testid=open-level-btn]'
  waitJs 60 'q("[data-testid=env-confirm]")'
  check D1 "level 3 needs a different env (adds tensorboard), so it asks again" '
    const pk = qa("[data-testid=pkg]").map(e=>norm(e.innerText)); return [pk.includes("tensorboard==2.21.0"), pk.join(", ")];'
  click '[data-testid=env-install]'
  waitJs 300 'q("[data-testid=code-editor]")'
  L3=$(LEVEL 3)
  check D2 "after install the synthetic set gets its default subset (400 samples), validation trains on it, the Dataset button shows it" '
    const v = await lvl("'$L3'"); return [v.status==="ready" && v.subset?.n_samples===400 && /Two blobs.*400 samples/.test(txt("[data-testid=dataset-btn]")), txt("[data-testid=dataset-btn]")];'
  click '[data-testid=dataset-btn]'; sleep 1
  pick '[data-testid=ds-name]' 'MNIST'
  fill '[data-testid=ds-n]' '600'; sleep 1.5
  check D3 "picker on MNIST: 600 samples is 1% of train; a 12 MB one-off download; the subset is an index, not a copy" '
    const e = txt("[data-testid=ds-estimate]"); return [/Download 12 MB/.test(e) && /index into it, not a copy/.test(e) && /Download 12 MB and use this subset/.test(txt("[data-testid=ds-go]")), e];'
  shot D3-picker-mnist
  pick '[data-testid=ds-name]' 'ImageNet'; sleep 1
  check D4 "ImageNet is gated: the terms, Attach folder instead of Download, disabled until a folder is given" '
    return [/Registration/.test(txt("[data-testid=dataset-picker]")) && /Attach folder/.test(txt("[data-testid=ds-go]")) && q("[data-testid=ds-go]").disabled && !!q("[data-testid=ds-folder]"), txt("[data-testid=ds-go]")];'
  pick '[data-testid=ds-name]' 'Two blobs (synthetic)'
  fill '[data-testid=ds-n]' '300'; sleep 1
  click '[data-testid=ds-go]'
  waitJs 30 '!q("[data-testid=dataset-picker]")'
  check D5 "choosing a subset (300 samples) indexes it and the drawer closes; the same choice again is the same index" '
    const v = await lvl("'$L3'"); const again = await api("/impl/levels/'$L3'/dataset",{method:"POST",json:{name:"Two blobs (synthetic)",n:300,seed:0}}); await sleep(1500); const v2 = await lvl("'$L3'");
    return [v.subset?.n_samples===300 && v2.subset.id===v.subset.id && /300 samples/.test(txt("[data-testid=dataset-btn]")), "subset "+v.subset?.id+" / "+v2.subset?.id];'
  IDX=$(sql "select index_path from dataset_subsets where id=(select subset_id from impl_levels where id='$L3')")
  shcheck D6 "the subset is an index file under the data folder (300 indices), not a copy" $(python3 -c "import json;d=json.load(open('$IDX'));print(1 if len(d['indices'])==300 else 0)") "$IDX"
  ;;

B)  # TensorBoard: training writes scalars, the embedded board shows them, idle shutdown
  L3=$(LEVEL 3); WSID=$(sql "select w.id from impl_workspaces w join impl_levels l on l.exercise_id=w.exercise_id where l.id='$L3'")
  go "$(IMPL 3)"; sleep 2
  click '[data-testid=side-tb]'; sleep 1
  check B1 "before any training the TensorBoard tab says there are no runs yet" '
    await waitFor(()=>q("[data-testid=tb-empty]")||q("[data-testid=tb-start]")); return [!!q("[data-testid=tb-empty]"), txt("[data-testid=tb-empty]")];'
  SOL3=$(solution 3)
  click '[data-testid=ftab]'; sleep 1
  setCode "$SOL3"
  waitJs 10 'norm(q("[data-testid=save-state]")?.innerText)==="Saved"'
  click '[data-testid=train]'
  waitJs 90 'q("[data-testid=run-tests]") && /final accuracy/.test(txt("[data-testid=console]"))'
  check B2 "Train runs train.py and its console shows the final accuracy" '
    const c = txt("[data-testid=console]"); return [/final accuracy 0\.\d+/.test(c), c.slice(-60)];'
  click '[data-testid=side-tb]'; sleep 1
  click '[data-testid=tb-start-btn]'
  waitJs 60 'q("[data-testid=tb-frame]")'
  sleep 6
  check B3 "TensorBoard starts on its own port and is embedded in a sandboxed iframe" '
    const f = q("[data-testid=tb-frame]"); const u = new URL(f.src);
    return [u.hostname==="127.0.0.1" && u.port!==location.port && f.getAttribute("sandbox")==="allow-scripts allow-same-origin", f.src+" sandbox="+f.getAttribute("sandbox")];'
  shot B3-tensorboard
  TBURL=$(js 'return q("[data-testid=tb-frame]").src;')
  shcheck B4 "the board serves the run's scalars (loss/train, accuracy/train)" $(curl -s "${TBURL}data/plugin/scalars/tags" | grep -q "loss/train" && echo 1 || echo 0) "$(curl -s "${TBURL}data/plugin/scalars/tags" | head -c 160)"
  go "/"; sleep 1
  for i in $(seq 1 30); do r=$(apiSh GET /tensorboard/$WSID | python3 -c "import sys,json;print(json.load(sys.stdin)['running'])"); [ "$r" = False ] && break; sleep 3; done
  shcheck B5 "with no viewer heartbeat it is stopped after the idle time (20 s in this run, 10 min normally)" $([ "$r" = False ] && echo 1 || echo 0) "running=$r after ~$((i*3)) s"
  go "$(IMPL 3)"; sleep 2
  click '[data-testid=run-tests]'
  waitJs 120 'q("[data-testid=run-summary]") && /2 \/ 2/.test(txt("[data-testid=run-summary]"))'
  check B6 "level 3 tests (the sanity threshold) pass: +10" '
    const v = await waitFor(async()=>{ const x = await lvl("'$L3'"); return x.passed && x; }, 5000) || await lvl("'$L3'"); return [v.passed && v.points_awarded===10, txt("[data-testid=run-summary]")+" · +"+v.points_awarded];'
  ;;

C)  # Preferences → Compute
  go "/preferences/compute"; sleep 2
  check C1 "Compute: the local runner (default), two environments on disk with their size, the folder" '
    await waitFor(()=>q("[data-testid=local-runner]")); return [/default/.test(txt("[data-testid=local-runner]")) && qa("[data-testid=env-row]").length===2 && /2 on disk/.test(txt("[data-testid=env-count]")), txt("[data-testid=env-count]")];'
  click '[data-testid=compute-test]'
  waitJs 30 'q("[data-testid=compute-test-result]")'
  check C2 "Test: the local runner works and names the device torch would use (cpu here: no torch in these envs)" '
    return [/Local runner works\. Device: (cpu|mps|cuda)/.test(txt("[data-testid=compute-test-result]")), txt("[data-testid=compute-test-result]")];'
  check C3 "Clean is off while every env is in use (and no M6 placeholder remains)" '
    return [q("[data-testid=compute-clean]").disabled && !/Coming in M\d/i.test(document.body.innerText), "clean disabled: "+q("[data-testid=compute-clean]").disabled];'
  # the folder is a local path: mask it before the screenshot goes into the repo
  js 'qa(".kv dd code").forEach(c=>c.textContent="$HOMEDIR/envs"); return "ok";' >/dev/null
  shot C1-compute
  go "/paths/$(PATHID)"; sleep 2
  check C4 "the path page: Reproduce is enabled for the implementable paper" '
    const t = await waitFor(()=>qa(".gnode, [data-node]").length); 
    const b = await waitFor(()=>q("[data-testid=node-reproduce]")) ; return [!!b && !b.disabled, b ? "enabled" : "no button (select a node first)"];'
  ;;

L)  # layout at phone and laptop widths
  for w in 390 1280; do
    $AB set viewport $w 860 >/dev/null 2>&1; go "$(IMPL 1)"; sleep 2.5
    check L$w "Guided reproduction at ${w}px: no horizontal page overflow; spec, editor and results all reachable" '
      await waitFor(()=>q("[data-testid=code-editor]")); const over = document.documentElement.scrollWidth - innerWidth;
      const vis = ["[data-testid=spec]","[data-testid=code-editor]",".side"].every(s=>q(s) && q(s).getBoundingClientRect().width>0);
      return [over<=1 && vis, "overflow "+over+"px"];'
    shot L-$w
  done
  $AB set viewport 1440 900 >/dev/null 2>&1
  ;;

Z)  # no page errors; nothing loaded from a CDN
  go "$(IMPL 1)"; sleep 3
  check Z1 "the editor and its worker load from the app itself (no CDN requests)" '
    const ext = performance.getEntriesByType("resource").map(e=>e.name).filter(u=>!u.startsWith(location.origin) && !u.startsWith("blob:") && !u.startsWith("data:"));
    return [ext.length===0 && !!window.__ppEditor, ext.length+" external: "+ext.slice(0,3).join(" ")];'
  n=$(page_errors)
  shcheck Z2 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors"
  ;;

O)  # live: Claude Code (haiku) routed to impl writes level 1 for the GridPool paper, validated; one Explain
  if ! command -v claude >/dev/null 2>&1; then shcheck O1 "live exercise on Claude Code" 0 "skipped: claude CLI not available"; exit 0; fi
  apiSh POST /providers '{"kind":"claude_code","model":"haiku","name":"Claude Code"}' >/dev/null
  CC=$(apiSh GET /providers | python3 -c "import json,sys; print(next(p['id'] for p in json.load(sys.stdin) if p['name']=='Claude Code'))")
  apiSh PUT /routing "{\"impl\": \"$CC\"}" >/dev/null
  N2=$(sql "select id from path_nodes where path_id='$(PATHID)' and is_on_spine=1 order by order_idx limit 1 offset 1")
  P2=$(sql "select paper_id from path_nodes where id='$N2'")
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$P2/upload >/dev/null
  for i in $(seq 1 30); do s=$(sql "select parse_status from paper_files where paper_id=$P2 order by id desc limit 1"); [ "$s" = parsed ] && break; sleep 2; done
  sql "update path_nodes set implementability='full' where id='$N2'"
  go "/paths/$(PATHID)/papers/$N2/reproduce"; sleep 2
  click '[data-testid=open-level-btn]'
  waitJs 600 'q("[data-testid=env-confirm]") || q("[data-testid=code-editor]") || /couldn.t be written/.test(document.body.innerText)' || echo "  (still authoring)"
  LV=$(sql "select l.id from impl_levels l join impl_exercises e on e.id=l.exercise_id where e.path_node_id='$N2' and l.level=1")
  check O1 "Claude Code writes level 1 from the paper: a spec, skeleton files and tests, with pinned requirements" '
    const v = await lvl("'$LV'"); const pk = (v.env?.packages||[]).map(p=>p.req);
    return [["needs_env","ready","validating"].includes(v.status) && !!v.title && pk.length>=2, v.status+" · "+v.title+" · "+pk.join(", ")+" · draft "+v.attempts];'
  shot O1-live-env
  if [ -n "$(js 'return q("[data-testid=env-install]") ? "y" : "";' | tr -d '"')" ]; then click '[data-testid=env-install]'; fi
  waitJs 1200 'q("[data-testid=code-editor]") || /couldn.t be written/.test(document.body.innerText)' || echo "  (still installing/validating)"
  check O2 "validated before it is shown: the tests passed on its solution and failed on its skeleton" '
    const v = await lvl("'$LV'"); return [v.status==="ready" && v.tests.length>=1 && v.files.length>=1, v.status+" after "+v.attempts+" draft(s) · files "+v.files.map(f=>f.path).join(",")+" · "+(v.error||"").slice(0,160)];'
  shot O2-live-workspace
  click '[data-testid=run-tests]'
  waitJs 180 'q("[data-testid=run-summary]")'
  click '[data-testid=explain]'
  waitJs 300 'q("[data-testid=hint][data-kind=explain]")' || echo "  (explain still running)"
  check O3 "Explain this failure on Claude Code: a conceptual explanation of a failing test" '
    const h = q("[data-testid=hint][data-kind=explain]"); return [!!h && norm(h.innerText).length>80, txt("[data-testid=run-summary]")+" · "+norm(h?.innerText).slice(0,200)];'
  shot O3-live-explain
  ;;
esac
