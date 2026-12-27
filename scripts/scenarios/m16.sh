#!/bin/zsh
# M16 acceptance scenarios (docs/phases/M16.md §16.4): pass 4 is one core mechanism in code; Reproduce is its own
# optional goal. A real, headed browser on the synthetic scholar with the dev fake models.
# Usage: m16.sh <section>   up S G P R W C F X L N A down
#   up/down  the scratch server (its own home, port and static build: never the live app)
#   S setup: a finalised topic path; paper A (PDF, primary, tagged full) with passes 1–3 done and answered;
#     B and C primary too
#   G suggest: 3 cards; a page chip opens the reader; the made-up quote shows "no page"; a Builds on chip
#   P pick: Use this fills mechanism and plan (caret after "Why this one:"), result untouched; scores
#   R replace: Keep mine writes nothing; Replace, then Undo, restores the answers
#   W write my own: the suggestions collapse and the mechanism box is focused
#   C code: Mark done off; Start an experiment; an erroring cell, the notice's install, the untouched scaffold
#     command: still off; a working cell: on, pass 4 done; B: an edited command run counts; a forced PUT refused
#   F finish: pass 5, the quiz, Finish; no Implement step anywhere
#   X Reproduce: the chip, the goal, Guided reproduction at /reproduce (/implement is "Page not found"),
#     Mark reproduced with a note, the path page's count
#   L legacy: C's started pass 4 and an untagged experiment with ok cells: untouched until Use for pass 4
#   N no model: Suggest is off and says why
#   A alignment at 1280 and 390 px
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR, WORK, STATIC (a `make build-frontend-to OUT=` build), PDFS, BASE.
set -u
HERE=${0:A:h}
ROOT=${HERE:h:h}
: ${BASE:=http://127.0.0.1:7926}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const pp=async(id)=>(await api('/papers/'+id+'/passes')).body;
const box=(k)=>q('[data-answer=\"'+k+'\"]');
const setVal=(el,v)=>{const s=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set; s.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};
const done4=()=>q('[data-testid=done-4]');
const over=()=>document.documentElement.scrollWidth-innerWidth;"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
code() {  # code METHOD PATH [json] → the HTTP status only
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -o /dev/null -w '%{http_code}' -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -o /dev/null -w '%{http_code}' -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() { sqlite3 "$DB" "$1"; }
jget() { python3 -c "import sys,json; d=json.load(sys.stdin); print(eval('d'+sys.argv[1]))" "$1"; }
P1() { sql "select id from paths where status='active' order by created_at limit 1"; }
ANCHOR() { sql "select paper_id from path_nodes where path_id='$(P1)' and is_anchor=1 order by order_idx limit 1 offset $1"; }
NODE() { sql "select id from path_nodes where path_id='$(P1)' and paper_id=$1 limit 1"; }
PA() { ANCHOR 0; }
PB() { ANCHOR 1; }
PC() { ANCHOR 2; }
WIDE() { go "/read/$1/passes?path=$(P1)&pass=4"; sleep 2.5; }
ans() { apiSh GET /papers/$1/passes | jget "['answers'].get('$2','').replace(chr(10),' ')"; }   # one line
pass4() { apiSh GET /papers/$1/passes | jget "['pass4']$2"; }
cell_run() {  # cell_run EID REL SOURCE: put SOURCE in the first cell, run it, wait for it to end
  local c=$(first_cell $1 $2)
  apiSh PATCH "/experiments/$1/notebook?path=$2" "$(python3 -c 'import json,sys; print(json.dumps({"ops":[{"op":"set_source","id":sys.argv[1],"source":sys.argv[2]}]}))' $c "$3")" >/dev/null
  apiSh POST "/experiments/$1/notebook/run?path=$2" "{\"cells\":[\"$c\"]}" >/dev/null
  for i in $(seq 1 60); do
    st=$(sql "select r.state from notebook_requests r join notebook_sessions s on s.id=r.session_id where s.experiment_id='$1' and r.cell_id='$c' order by r.created_at desc, r.gen desc, r.seq desc limit 1")
    case $st in ok|error|aborted) echo $st; return 0;; esac; sleep 1
  done; echo timeout
}
cmd_run() {  # cmd_run EID: run the command on this Mac, wait for it to end
  apiSh POST /experiments/$1/run '{}' >/dev/null
  for i in $(seq 1 90); do
    st=$(sql "select status from impl_runs where experiment_id='$1' order by created_at desc limit 1")
    case $st in succeeded|failed|cancelled|timed_out) echo $st; return 0;; esac; sleep 1
  done; echo timeout
}

case $SEC in
up) server_up; echo "up: $BASE home=$HOMEDIR" ;;
down) server_down ;;

S)  # setup through the API (the same calls the UI makes)
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake model"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jget "['id']")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  A=$(PA) B=$(PB) C=$(PC)
  for p in $A $B; do curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$p/upload >/dev/null; done
  for p in $A $B $C; do apiSh PUT /paths/$P/primary/$p '{"value":true}' >/dev/null; done
  sql "update path_nodes set implementability='full' where path_id='$P' and paper_id=$A"
  for i in $(seq 1 60); do st=$(sql "select parse_status from paper_files where paper_id=$A order by id desc limit 1"); [ "$st" = parsed ] && break; sleep 2; done
  apiSh PUT /papers/$A/passes/answers/p1.problem '{"text":"Detectors run the backbone once per region, which is slow."}' >/dev/null
  apiSh PUT /papers/$A/passes/answers/p3.ablate '{"text":"Removing the shared features hurts the most."}' >/dev/null
  for n in 1 2 3; do apiSh PUT /papers/$A/passes/$n/done '{"done":true}' >/dev/null; apiSh PUT /papers/$B/passes/$n/done '{"done":true}' >/dev/null; apiSh PUT /papers/$C/passes/$n/done '{"done":true}' >/dev/null; done
  d=$(apiSh GET /papers/$A/passes | jget "['done']")
  shcheck S1 "setup: an active path; A primary, tagged full, parsed, passes 1–3 done; B and C primary" $([ "$d" = "[1, 2, 3]" ] && [ "$st" = parsed ] && echo 1 || echo 0) "path $P · A $A ($st, done $d) · B $B · C $C"
  ;;

G)  # suggestions
  A=$(PA); WIDE $A
  check G1 "pass 4 is \"Implement one core mechanism\": an empty Choose a mechanism and Mark done off with its reason" '
    await waitFor(()=>q("[data-testid=choose-empty]")); return [/Implement one core mechanism/.test(txt("[data-testid=wide-p4] h2")) && done4()?.disabled && /code/.test(done4()?.title||"") && !!q("[data-testid=pass4-need]"), txt("[data-testid=wide-p4] h2")+" · "+done4()?.title];'
  shot G1-empty
  click '[data-testid=suggest]'
  check G2 "Suggest: skeletons while it reads (or already done), then three cards" '
    const r = !!q("[data-testid=choose-running]"); await waitFor(()=>qa("[data-testid=mech]").length===3, 30000);
    return [qa("[data-testid=mech]").length===3, (r?"skeletons seen, ":"")+qa("[data-testid=mech] .mech-name").map(e=>e.innerText).join(" | ")];'
  shot G2-cards
  check G3 "a found quote gets its page chip (the quote as its title); the made-up one shows \"no page\"" '
    const pages = qa("[data-testid=mech-page]"), none = qa("[data-testid=mech-nopage]");
    return [pages.length===2 && none.length===1 && /^p\. \d+$/.test(norm(pages[0].innerText)) && pages[0].title.length>10, pages.map(p=>p.innerText+" ("+p.title.slice(0,30)+")").join(", ")];'
  check G4 "a Builds on chip names the pass 3 answer, and pressing it shows that answer (flash, or a toast when it is off-page)" '
    const chip = qa("[data-testid=mech-from]").find(c=>/ablation|remove|hurt/i.test(c.title)); chip?.click(); await sleep(300);
    const shown = q(".answer-flash") || /Builds on your answer/.test(txt("[role=status]"));
    return [!!chip && !!shown, chip ? chip.title.slice(0,80) : "no chip for p3.ablate"];'
  js 'q("[data-testid=mech-page]").click(); return 1;' >/dev/null; sleep 2.5
  check G5 "the page chip opens the reader at that page" 'return [/\/read\/\d+/.test(location.pathname) && /page=\d+/.test(location.search), location.pathname+location.search];'
  ;;

P)  # Use this, and how it's scored
  A=$(PA); WIDE $A
  js 'q("[data-testid=mech-use]").click(); return 1;' >/dev/null; sleep 1.5
  check P1 "Use this into empty answers: mechanism and plan filled, the caret after \"Why this one:\", What did you find untouched" '
    const m = box("p4.mechanism"), p = box("p4.plan"), r = box("p4.result");
    return [/Why this one: $/.test(m.value) && /Done when/.test(p.value) && !r.value && document.activeElement===m && m.selectionStart===m.value.length && !!q("[data-testid=from-suggestion]"), JSON.stringify(m.value.slice(-30))+" · focus "+(document.activeElement===m)];'
  shot P1-filled
  s1=$(code POST /papers/$A/passes/scores '{"pass_no":4}')
  shcheck P2 "Score with only the suggestion's words: refused, nothing is the learner's yet" $([ "$s1" = 409 ] && echo 1 || echo 0) "HTTP $s1"
  js 'const m=box("p4.mechanism"); setVal(m, m.value+"it is the step the speedup rests on."); m.blur(); return 1;' >/dev/null; sleep 2.5
  sid=$(apiSh POST /papers/$A/passes/scores '{"pass_no":4}' | jget "['score_id']")
  for i in $(seq 1 30); do [ "$(apiSh GET /pass-scores/$sid | jget "['status']")" != running ] && break; sleep 1; done
  card=$(apiSh GET /pass-scores/$sid)
  ok=$(echo "$card" | python3 -c 'import json,sys; c=json.load(sys.stdin); q={x["key"]:x for x in c["questions"]}; print(1 if q["p4.plan"]["score"] is None and q["p4.plan"].get("from_suggestion") and q["p4.mechanism"]["score"] is not None else 0)')
  shcheck P3 "with a reason typed: scored, and the unedited plan says not scored (from a suggestion)" $ok "$(echo "$card" | jget "['status']")"
  WIDE $A
  check P4 "the scorecard says why the plan has no score" 'await waitFor(()=>q("[data-testid=score-from-suggestion]"),8000); return [!!q("[data-testid=score-from-suggestion]") || /from a suggestion/.test(document.body.innerText), txt("[data-testid=score-from-suggestion]")];'
  ;;

R)  # Replace, Keep mine, Undo
  A=$(PA); WIDE $A
  before=$(ans $A p4.mechanism)
  js 'q("[data-testid=choose-change]").click(); return 1;' >/dev/null; sleep 0.8
  js 'qa("[data-testid=mech-use]")[1].click(); return 1;' >/dev/null; sleep 1.2
  check R1 "Use this over the learner's words asks first, with Keep mine focused" 'await waitFor(()=>q("[data-testid=replace-dialog]")); return [document.activeElement===q("[data-testid=replace-keep]") && /Yours now/.test(txt("[data-testid=replace-dialog]")), txt("[data-testid=replace-dialog] h2")];'
  shot R1-replace
  click '[data-testid=replace-keep]'; sleep 1.2
  shcheck R2 "Keep mine writes nothing" $([ "$(ans $A p4.mechanism)" = "$before" ] && echo 1 || echo 0) "$(ans $A p4.mechanism | cut -c1-60)"
  js 'q("[data-testid=choose-kept] button, [data-testid=choose-change]")?.click(); return 1;' >/dev/null; sleep 0.8
  js 'qa("[data-testid=mech-use]")[1].click(); return 1;' >/dev/null; sleep 1.2
  click '[data-testid=replace-ok]'; sleep 1.5
  after=$(ans $A p4.mechanism)
  check R3 "Replace writes the second mechanism and toasts Undo" 'return [/Answers replaced/.test(txt("[role=status]")) && /Undo/.test(txt("[role=status]")), txt("[role=status]")];'
  js 'qa("[role=status] button").find(b=>/Undo/.test(b.innerText))?.click(); return 1;' >/dev/null; sleep 2
  shcheck R4 "Undo puts the learner's words back" $([ "$after" != "$before" ] && [ "$(ans $A p4.mechanism)" = "$before" ] && echo 1 || echo 0) "replaced: $(echo $after | cut -c1-40) · now: $(ans $A p4.mechanism | cut -c1-40)"
  WIDE $A
  check R5 "the answer box shows the restored words without a reload" 'return [box("p4.mechanism").value.includes("speedup rests on"), box("p4.mechanism").value.slice(-40)];'
  ;;

W)  # Write my own
  B=$(PB); WIDE $B
  click '[data-testid=write-own]'; sleep 0.8
  check W1 "Write my own: the suggestions collapse and the mechanism box is focused" 'return [!!q("[data-testid=choose-own]") && !qa("[data-testid=mech]").length && document.activeElement===box("p4.mechanism"), "focus "+(document.activeElement?.dataset.answer||document.activeElement?.tagName)];'
  ;;

C)  # what counts as code
  A=$(PA) B=$(PB); WIDE $A
  check C1 "Mark done is off with no pass 4 experiment" 'return [done4()?.disabled && !qa("[data-testid=pass4-exp]").length, "disabled "+done4()?.disabled];'
  click '[data-testid=pass4-experiment]'; sleep 1
  check C2 "Start an experiment: the drawer is prefilled with the mechanism and says it is pass 4's" '
    const d = await waitFor(()=>q("[role=dialog]")); const t = d.querySelector("input")?.value || "";
    return [/^Pass 4: /.test(t) && /pass 4 experiment/.test(d.innerText) && /Done when/.test(d.querySelector("textarea")?.value||""), t];'
  shot C2-drawer
  click '[data-testid=create-experiment]'; sleep 2.5
  E=$(sql "select experiment_id from experiment_papers where paper_id=$A and purpose='pass4' limit 1")
  WIDE $A
  check C3 "the experiment is listed as pass 4's with \"no code run yet\"" 'await waitFor(()=>q("[data-testid=pass4-exp]")); return [!!q("[data-testid=pass4-exp] [data-testid=code-none]") && done4().disabled, txt("[data-testid=pass4-exp]")];'
  grep -q "Done when" $HOMEDIR/experiments/$E/main.py && dw=1 || dw=0
  shcheck C4 "main.py's docstring says when it's done" $dw "experiments/$E/main.py"
  R=$(nb_ready $E); kernel_up $E $R
  st=$(cell_run $E $R "1/0")
  shcheck C5 "a cell that errors doesn't count" $([ "$st" = error ] && [ "$(pass4 $A "['code']['ok']")" = False ] && echo 1 || echo 0) "cell $st · code ok $(pass4 $A "['code']['ok']")"
  apiSh PUT /experiments/$E/file '{"path":"requirements.txt","text":"numpy\nppzq-tool\n"}' >/dev/null
  apiSh POST "/experiments/$E/notebook/kernel/install?path=$R" >/dev/null
  for i in $(seq 1 60); do [ "$(apiSh GET "/experiments/$E/notebook?path=$R" | jget "['kernel']['install']['state']" 2>/dev/null)" = done ] && break; sleep 1; done
  ist=$(apiSh GET "/experiments/$E/notebook?path=$R" | jget "['kernel']['install']['state']" 2>/dev/null)
  shcheck C6 "the requirements notice's Install alone doesn't count" $([ "$(pass4 $A "['code']['ok']")" = False ] && echo 1 || echo 0) "install $ist · code ok $(pass4 $A "['code']['ok']")"
  apiSh PUT /experiments/$E/file '{"path":"requirements.txt","text":"numpy\n"}' >/dev/null
  run_env_ready $E
  rs=$(cmd_run $E)
  shcheck C7 "running the untouched scaffold command doesn't count" $([ "$rs" = succeeded ] && [ "$(pass4 $A "['code']['ok']")" = False ] && echo 1 || echo 0) "run $rs · code ok $(pass4 $A "['code']['ok']")"
  WIDE $A
  check C8 "…so Mark done is still off" 'return [done4().disabled && !!q("[data-testid=pass4-need]"), done4().title];'
  st=$(cell_run $E $R "print(6 * 7)")
  check C9 "a cell that works: \"✓ code ran\" and Mark done on, without a reload" 'const ok = await waitFor(()=>q("[data-testid=pass4-exp] [data-testid=code-ran]") && !done4().disabled, 15000); return [!!ok, txt("[data-testid=pass4-exp]")];'
  shot C9-code-ran
  kernel_down $E $R
  click '[data-testid=done-4]'; sleep 1.5
  dn=$(apiSh GET /papers/$A/passes | jget "['done']")
  shcheck C10 "pass 4 done" $([[ "$dn" == *4* ]] && echo 1 || echo 0) "done $dn"
  f=$(code PUT /papers/$B/passes/4/done '{"done":true}')
  shcheck C11 "a forced Mark done before code ran is refused by the server" $([ "$f" = 409 ] && echo 1 || echo 0) "HTTP $f"
  EB=$(apiSh POST /experiments "{\"title\":\"Pass 4: B's mechanism\",\"hypothesis\":\"\",\"pass4_paper_id\":$B}" | jget "['id']")
  apiSh PUT /experiments/$EB/file '{"path":"main.py","text":"print(sum(range(10)))\n"}' >/dev/null
  run_env_ready $EB
  rs=$(cmd_run $EB)
  shcheck C12 "on B, an edited main.py run counts (the command-run path)" $([ "$rs" = succeeded ] && [ "$(pass4 $B "['code']['how']")" = run ] && echo 1 || echo 0) "run $rs · how $(pass4 $B "['code']['how']")"
  ;;

F)  # finish
  A=$(PA); N=$(NODE $A)
  go "/read/$A/passes?path=$(P1)&pass=5"; sleep 2.5
  click '[data-testid=done-5]'; sleep 1.5
  sql "UPDATE path_nodes SET status='done' WHERE id='$N'"   # passing the quiz (graded by M4's flow)
  go "/read/$A?node=$N"; sleep 3
  check F1 "after the passes and the quiz, Finish is next; the steps are Passes › Quiz › Finish with no Implement" '
    const bar = await waitFor(()=>q("[data-testid=primary-steps]")); const ids = qa("[data-testid=primary-steps] [data-step]").map(e=>e.dataset.step);
    return [bar.dataset.next==="finish" && JSON.stringify(ids)===JSON.stringify(["passes","quiz","finish"]) && !/Implement/.test(bar.innerText) && !/[Ii]mplementation/.test(txt("[data-testid=step-cards]")), bar.dataset.next+" · "+ids.join(",")+" · cards: "+txt("[data-testid=step-cards]").slice(0,80)];'
  js 'q("[data-testid=primary-steps] [data-step=finish]").click(); return 1;' >/dev/null; sleep 1.5
  shot F1-finish
  check F2 "Finish marks it finished" 'await waitFor(()=>q("[data-testid=primary-steps]")?.dataset.next==="finished", 8000); return [q("[data-testid=primary-steps]")?.dataset.next==="finished", q("[data-testid=primary-steps]")?.dataset.next];'
  ;;

X)  # Reproduce
  A=$(PA); P=$(P1); N=$(NODE $A)
  WIDE $A
  check X1 "the Reproduce chip sits after the step bar, outside the steps, and says optional" 'const c = await waitFor(()=>q("[data-testid=reproduce-chip]")); return [!!c && !q("[data-testid=primary-steps]").contains(c) && /optional/.test(c.innerText) && c.getAttribute("data-s")==="none", norm(c?.innerText)];'
  click '[data-testid=reproduce-chip]'; sleep 0.8
  click '[data-testid=reproduce-set]'; sleep 1.5
  check X2 "Set a Reproduce goal: the chip reads active and Guided reproduction is offered with its levels" 'await waitFor(()=>q("[data-testid=guided]")); return [q("[data-testid=reproduce-chip]").getAttribute("data-s")==="active" && /\d+\/\d+/.test(txt("[data-testid=guided]")), txt("[data-testid=guided]")];'
  shot X2-goal
  click '[data-testid=guided-open]'; sleep 2.5
  check X3 "Guided reproduction opens at /reproduce, labelled optional, with a way back to the goal" 'await waitFor(()=>q("[data-testid=reproduce-page]")); return [/\/reproduce/.test(location.pathname) && /optional/.test(txt("[data-testid=guided-label]")) && !!q("[data-testid=back-to-goal]"), location.pathname];'
  shot X3-guided
  go "/paths/$P/papers/$N/implement"; sleep 2
  check X4 "the old /implement address is \"Page not found\" (no redirect)" 'return [/Page not found/.test(document.body.innerText) && /\/implement/.test(location.pathname), location.pathname];'
  WIDE $A
  click '[data-testid=reproduce-mark]'
  fill '[data-testid=reproduce-note]' "The pooling grid on a toy image matches the paper's figure."
  click '[data-testid=reproduce-done]'; sleep 1.5
  check X5 "Mark reproduced keeps the note; the chip reads ✓ Reproduced" 'return [/toy image/.test(txt("[data-testid=reproduce-note-shown]")) && q("[data-testid=reproduce-chip]").getAttribute("data-s")==="done", txt("[data-testid=reproduce-chip]")];'
  go "/paths/$P"; sleep 3
  check X6 "the path page counts it: · 1 reproduced" 'await waitFor(()=>q("[data-testid=path-reproduced]")); return [/1 reproduced/.test(txt("[data-testid=path-reproduced]")), txt("[data-testid=path-reproduced]")];'
  ;;

L)  # a pass 4 started before M16 (the learner's case): nothing moves until the learner says so
  C=$(PC)
  apiSh PUT /papers/$C/passes/answers/p4.mechanism '{"text":"A full reimplementation of the detector with my own data loader."}' >/dev/null
  apiSh PUT /papers/$C/passes/answers/p4.plan '{"text":"Train end to end on a subset and compare mAP."}' >/dev/null
  EC=$(pass4_code "$DB" $C)
  sql "UPDATE experiment_papers SET purpose = NULL WHERE experiment_id='$EC'"
  snap() { sqlite3 "$DB" "SELECT * FROM pass_answers WHERE paper_id=$C ORDER BY question_key; SELECT * FROM experiment_papers ORDER BY 1,2; SELECT count(*) FROM mechanism_suggestions WHERE paper_id=$C; SELECT * FROM pass_progress WHERE paper_id=$C ORDER BY 2;" | shasum | cut -c1-16; }
  h0=$(snap)
  WIDE $C
  check L1 "the answers are kept as they are, nothing is suggested unasked, and Mark done is off" '
    await waitFor(()=>q("[data-testid=choose-quiet]")); return [/full reimplementation/.test(box("p4.mechanism").value) && !qa("[data-testid=mech]").length && done4().disabled, txt("[data-testid=choose-quiet]").slice(0,80)];'
  check L2 "the untagged experiment is listed under Experiments on this paper, with its code" 'const d = q("[data-testid=pass4-other]"); return [!!d && /code ran/.test(d.innerText) && !!q("[data-testid=use-for-pass4]"), norm(d?.innerText).slice(0,120)];'
  shot L2-legacy
  h1=$(snap)
  shcheck L3 "opening it changed nothing in the database" $([ "$h0" = "$h1" ] && echo 1 || echo 0) "$h0 → $h1"
  click '[data-testid=use-for-pass4]'; sleep 1.5
  check L4 "Use for pass 4 turns Mark done on at once" 'const ok = await waitFor(()=>!done4().disabled, 8000); return [!!ok && !!q("[data-testid=pass4-exp] [data-testid=code-ran]"), "disabled "+done4().disabled];'
  ;;

N)  # no model
  B=$(PB)
  for id in $(apiSh GET /providers | python3 -c 'import json,sys; d=json.load(sys.stdin); print(" ".join(p["id"] for p in (d if isinstance(d,list) else d.get("providers",[]))))'); do apiSh DELETE /providers/$id >/dev/null; done
  go "/read/$B/passes?path=$(P1)&pass=4"; sleep 2.5
  js 'q("[data-testid=choose-own] .link")?.click(); return 1;' >/dev/null; sleep 0.5
  check N1 "no model: Suggest is off, with a line that says so and links Preferences" 'await waitFor(()=>q("[data-testid=suggest]")); return [q("[data-testid=suggest]").disabled && /Preferences/.test(txt("[data-testid=suggest-no-model]")), txt("[data-testid=suggest-no-model]")+" · "+q("[data-testid=suggest]").title];'
  shot N1-no-model
  ;;

A)  # alignment
  A=$(PA) C=$(PC)
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    WIDE $C
    check A$w "pass 4 at ${w}px: no sideways scroll; the chip in the step row; the code rows inside the card" '
      await waitFor(()=>q("[data-testid=pass4-code]")); const card = q("[data-testid=wide-p4]").getBoundingClientRect();
      const spill = qa("[data-testid=pass4-code] *").filter(e=>e.getBoundingClientRect().right > card.right+1 && !e.closest(".truncate"));
      const chip = q("[data-testid=reproduce-chip]"), rowEl = chip?.closest(".stepsrow");
      return [over()<=1 && !spill.length && !!rowEl && getComputedStyle(chip).borderStyle==="dashed", "overflow "+over()+" · spill "+spill.length+" · chip "+getComputedStyle(chip).borderStyle];'
    shot A$w-pass4
    WIDE $A
    check R$w "the Reproduce card at ${w}px: under the rail (wide) or after the pass card (narrow)" '
      const r = q("[data-testid=reproduce-card]").getBoundingClientRect(), p = q("[data-testid=wide-p4]").getBoundingClientRect(), rail = q("[data-testid=pass-rail]").getBoundingClientRect();
      const ok = innerWidth > 760 ? (Math.abs(r.left - rail.left) < 2 && r.top > rail.bottom - 1) : r.top >= p.bottom - 1;
      return [ok && over()<=1, "card "+Math.round(r.left)+","+Math.round(r.top)+" · pass "+Math.round(p.bottom)+" · rail "+Math.round(rail.left)];'
    shot A$w-reproduce
  done
  $AB set viewport 1440 900 >/dev/null 2>&1
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors$( [ "$n" != 0 ] && $AB errors 2>&1 | head -3 | tr '\n' ' ')"
  ;;
esac
