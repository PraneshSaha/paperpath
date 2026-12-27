#!/bin/zsh
# M7 acceptance scenarios (docs/phases/M7.md §7.1–7.5), driven through a real, headed browser.
# Usage: m7.sh <section>   S P R W Q A
#   S setup · P path page (suggest / mark / dismiss / accept all / dimensions) · R reader Passes tab
#   W wide view (dimensions, critique, export) · Q question bank · A alignment (desktop + phone width)
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR (server data folder), PDFS (M2 fixture PDFs).
# Runs on the synthetic scholar and the fake model: nothing leaves this machine.
set -u
HERE=${0:A:h}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const btnByText=(t,root=document)=>[...root.querySelectorAll('button,a,[role=menuitem]')].find(b=>norm(b.innerText)===t);
const ctl=(st)=>qa('table [data-testid=primary-control]').filter(e=>e.dataset.state===st);
const selectIn=(ta,a,b)=>{ta.focus(); ta.setSelectionRange(a,b); const r=ta.getBoundingClientRect(); ta.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,clientX:r.left+60,clientY:r.top+10}));};
const setVal=(el,v)=>{const s=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set; s.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
waitJs() { local i r; for i in $(seq 1 $(( $1 / 2 ))); do r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2; done; return 1; }
sql() { sqlite3 "$DB" "$1"; }
PATHID() { sql "select id from paths where status='active' and parent_path_id is null order by created_at limit 1"; }
ANCHOR1() { sql "select paper_id from path_nodes where path_id='$(PATHID)' and is_anchor=1 order by order_idx limit 1"; }
NODEOF() { sql "select id from path_nodes where path_id='$(PATHID)' and paper_id=$1 limit 1"; }

case $SEC in
S)  # setup through the API (the calls the UI makes): fake model, a finalised topic path, the first landmark's PDF
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$(ANCHOR1)/upload >/dev/null
  n=$(sql "select count(*) from path_nodes where path_id='$P' and is_anchor=1")
  shcheck S1 "setup: an active topic path with landmarks, the first landmark's PDF in the library" $([ "$n" -ge 2 ] && echo 1 || echo 0) "path $P, $n landmarks"
  ;;

P)  # the path page: PaperPath suggests, the learner decides
  go "/paths/$(PATHID)"; sleep 2
  js 'btnByText("List")?.click(); return "ok";' >/dev/null; sleep 1
  check P1 "landmarks show Suggested with Mark primary and Dismiss; Accept all counts them; nothing is primary yet" '
    await waitFor(()=>ctl("suggested").length); const n=ctl("suggested").length; const a=txt("[data-testid=accept-all]");
    return [n>=2 && ctl("primary").length===0 && a.includes("("+n+")") && /Mark primary/.test(ctl("suggested")[0].innerText) && /Dismiss/.test(ctl("suggested")[0].innerText), n+" suggested · "+a];'
  shot P1-suggested
  n0=$(js 'return ctl("suggested").length;')
  js 'ctl("suggested")[0].querySelectorAll("button")[0].click(); return "ok";' >/dev/null; sleep 1.2
  marked_toast=$(js 'return toastTxt();')
  js 'ctl("suggested")[0].querySelectorAll("button")[1].click(); return "ok";' >/dev/null; sleep 1.5
  check P2 "Mark primary makes one paper primary (dots appear, toast says five passes); Dismiss hides another suggestion" '
    await waitFor(()=>ctl("primary").length===1); const row=ctl("primary")[0].closest("tr");
    return [ctl("primary").length===1 && row.querySelectorAll(".pdots i").length===5 && /five passes/.test('"'$marked_toast'"') && ctl("suggested").length==='"$n0"'-2, ctl("primary").length+" primary · "+ctl("suggested").length+" still suggested"];'
  check P3 "the dismissal is stored as the learner's choice (state none in the list, dismissed in the detail card)" '
    const r=await api("/paths/'"$(PATHID)"'"); const st=r.body.nodes.map(n=>n.primary); return [st.includes("dismissed") && st.includes("primary"), st.join(",")];'
  rest=$(js 'return ctl("suggested").length;')
  click '[data-testid=accept-all]'; sleep 2
  check P4 "Accept all marks every remaining suggestion primary and the button goes away" '
    await waitFor(()=>!q("[data-testid=accept-all]")); return [ctl("suggested").length===0 && ctl("primary").length==='"$(( rest + 1 ))"', ctl("primary").length+" primary · "+toastTxt()];'
  shot P4-accepted
  js 'btnByText("Dimensions").click(); return "ok";' >/dev/null; sleep 3
  check P5 "the Dimensions view compares primary papers by this path's dimensions (proposed once a paper was chosen)" '
    await waitFor(()=>q("[data-testid=comparison] table th:nth-child(3)"),20000); const ths=qa("[data-testid=comparison] th").length; const rows=qa("[data-testid=comparison] tbody tr").length;
    return [ths>=4 && rows==='"$(( rest + 1 ))"' && /not yet/.test(txt("[data-testid=comparison]")), (ths-1)+" dimensions × "+rows+" papers"];'
  shot P5-dimensions
  ;;

R)  # the reader's Passes tab: answers save, dots move, selection → question, discuss, export
  PID=$(ANCHOR1); NODE=$(NODEOF $PID)
  go "/read/$PID?node=$NODE"; sleep 3
  # M10a: a primary paper opens on its Passes tab; open it only if it isn't already
  js 'if(!q("[data-testid=passes]")) q("[data-testid=passes-button]").click(); return "ok";' >/dev/null; sleep 1.5
  check R1 "Passes tab: five passes, primary callout, no Concepts or Path context tab, the header shows Primary" '
    await waitFor(()=>q("[data-testid=passes]")); const tabs=qa("nav[aria-label=Panel] button").map(b=>norm(b.innerText));
    return [qa("[data-testid=passes] > *").length===5 && !tabs.includes("Concepts") && !tabs.includes("Path context") && /Primary paper/.test(document.body.innerText) && qa("header [data-testid=primary-control]")[0]?.dataset.state==="primary", tabs.join("/")];'
  shot R1-passes-tab
  click '[data-answer="p1.problem"]'
  $AB type '[data-answer="p1.problem"]' "Region proposals are slow: every box goes through the CNN on its own." >/dev/null 2>&1; sleep 2.5
  check R2 "an answer saves itself after a pause; pass 1 shows started, and it's stored with the paper" '
    await waitFor(async()=>(await api("/papers/'"$PID"'/passes")).body.answers["p1.problem"]); const d=(await api("/papers/'"$PID"'/passes")).body;
    return [/every box/.test(d.answers["p1.problem"]||"") && d.strip[0]==="started" && /started/.test(q("[data-testid=passes] details summary").innerText), d.strip.join(",")];'
  js 'selectIn(q("[data-answer=\"p1.problem\"]"),0,25); return "ok";' >/dev/null; sleep 0.8
  check R3 "selecting text in an answer offers → Question and → Experiment idea" '
    await waitFor(()=>q("[data-testid=to-bank]")); return [/→ Question/.test(txt("[data-testid=to-bank]")) && /Experiment idea/.test(txt("[data-testid=to-bank]")), txt("[data-testid=to-bank]")];'
  shot R3-to-bank
  js 'btnByText("→ Question").click(); return "ok";' >/dev/null; sleep 1.5
  check R4 "it lands in the bank as a question, with the quote, Pass 1 as source, the paper linked" '
    const r=(await api("/research-items")).body.items; const i=r.find(x=>/Region proposals/.test(x.text));
    return [!!i && i.kind==="question" && i.source.label==="Pass 1" && i.papers.some(p=>p.id==='"$PID"') && /Added to Research/.test(toastTxt()), i ? i.source.label+" · "+i.papers.length+" paper" : "missing"];'
  click '[data-testid=done-1]'; sleep 1.5
  check R5 "Mark done turns pass 1 done (✓) and its button becomes Reopen" '
    await waitFor(()=>/✓/.test(q("[data-testid=passes] summary")?.innerText||"")); return [/Reopen/.test(txt("[data-testid=done-1]")), txt("[data-testid=done-1]")];'
  click '[data-testid=discuss-1]'; sleep 1
  waitJs 40 'q("[aria-label=Conversation]") && /Pass 1 review/.test(document.body.innerText) && !q("[data-testid=thread-streaming] .spin") && qa("[aria-label=Conversation] p").length>0'
  check R6 "Discuss this pass opens a review thread titled Pass 1 review, inside the Passes tab" '
    await waitFor(()=>!qa("button").some(b=>norm(b.innerText)==="Stop"),30000); const t=(await api("/papers/'"$PID"'/threads")).body;
    return [t.some(x=>/^Pass 1 review/.test(x.title)) && /^Passes/.test(q("nav[aria-label=Panel] button.on")?.innerText||""), t.map(x=>x.title).join(" | ").slice(0,140)];'
  shot R6-pass-review
  # M14a: the review's score comes first; every paragraph about an answer carries a chip naming it
  check R6b "the pass review shows its score first: out of 10, a block per question with dots and ✓ ✗ ○ points" '
    const sc=await waitFor(()=>q("aside[aria-label=\"Reader panel\"] [data-testid=scorecard][data-state=done]"),30000); const conv=q("aside[aria-label=\"Reader panel\"] [aria-label=Conversation]");
    return [!!sc && conv.firstElementChild===sc && /\/ 10/.test(sc.innerText) && sc.querySelectorAll("[data-testid=score-question]").length===4 && !!sc.querySelector("[data-testid=score-right],[data-testid=score-wrong],[data-testid=score-missing]"), sc ? norm(sc.innerText).slice(0,120) : "no scorecard"];'
  check R6c "…the reviewer's paragraphs about an answer start with a chip naming its question, and no raw [[A1]] marker shows" '
    const conv=q("aside[aria-label=\"Reader panel\"] [aria-label=Conversation]"); const chips=[...conv.querySelectorAll("[data-testid=answer-chip]")];
    return [chips.length>=2 && chips.some(c=>/^On your answer to: What problem are the authors solving\?/.test(c.getAttribute("aria-label"))) && !/\[\[/.test(conv.innerText), chips.map(c=>c.getAttribute("aria-label")).join(" | ").slice(0,160)];'
  js 'q("aside[aria-label=\"Reader panel\"] [data-testid=answer-chip][data-ref=\"1\"]").click(); return "ok";' >/dev/null; sleep 0.8
  check R6d "…a chip in the reader opens the learner's answer read-only, with Open in the wide view landing on that answer" '
    const p=await waitFor(()=>q("[data-testid=answer-popover]")); const a=q("[data-testid=answer-open-wide]");
    return [!!p && /Your answer to: What problem are the authors solving/.test(p.innerText) && !p.querySelector("textarea") && /\/passes\?/.test(a.getAttribute("href")) && /answer_n=1/.test(a.getAttribute("href")) && /thread=/.test(a.getAttribute("href")), a ? a.getAttribute("href") : "no popover"];'
  shot R6d-answer-popover
  # M14b §14.6: Reply about this, and Edit answer with its way back (the draft and the link survive it)
  js 'const p=q("[data-testid=answer-popover]").parentElement; p.querySelector("[data-testid=answer-reply]").click(); return "ok";' >/dev/null; sleep 0.6
  check R6e "…Reply about this links the next reply to that answer (Replying about, above the reader's box)" '
    const s=await waitFor(()=>q("aside[aria-label=\"Reader panel\"] [data-testid=replying-about]"),4000); const c=s?.querySelector("[data-testid=answer-chip-static]");
    return [!!c && c.dataset.ref==="1" && !c.closest("button") && !q("[data-testid=answer-popover]"), s ? norm(s.innerText) : "no slot"];'
  js 'const t=q("aside[aria-label=\"Reader panel\"] textarea[aria-label=Question]"); setVal(t,"My draft about the problem."); return "ok";' >/dev/null; sleep 0.4
  js 'q("aside[aria-label=\"Reader panel\"] [data-testid=answer-chip][data-ref=\"1\"]").click(); return "ok";' >/dev/null; sleep 0.6
  js 'const p=q("[data-testid=answer-popover]").parentElement; p.querySelector("[data-testid=answer-edit]").click(); return "ok";' >/dev/null; sleep 0.3
  check R6f "…Edit answer opens the passes with that pass open and its box flashed, and a Back to Pass 1 review bar" '
    const t=await waitFor(()=>q("aside[aria-label=\"Reader panel\"] textarea.answer-flash"),4000); const b=q("[data-testid=back-to-review]");
    return [!!t && t.dataset.answer==="p1.problem" && t.closest("details")?.open && !!b && /Back to Pass 1 review/.test(b.innerText) && !q("aside[aria-label=\"Reader panel\"] [aria-label=Conversation]"), (t ? t.dataset.answer : "no flash")+" · "+(b ? norm(b.innerText) : "no bar")];'
  shot R6f-edit-answer
  check R6g "…the pass rows show the latest score beside the pass, in words for screen readers too" '
    const b=q("[data-testid=passes] summary [data-testid=score-badge-1]"); const s=(await api("/papers/'"$PID"'/passes")).body.scores["1"];
    return [!!b && b.querySelector("[aria-hidden]").textContent===s.overall.toFixed(1) && /score \d+\.\d of 10/.test(b.querySelector(".sr-only").textContent), b ? norm(b.innerText) : "no badge"];'
  js 'q("[data-testid=back-to-review] button").click(); return "ok";' >/dev/null; sleep 1
  check R6h "…Back returns to the review with the draft and Replying about kept" '
    const t=await waitFor(()=>q("aside[aria-label=\"Reader panel\"] textarea[aria-label=Question]"),4000); const c=q("aside[aria-label=\"Reader panel\"] [data-testid=replying-about] [data-testid=answer-chip-static]");
    return [!!t && t.value==="My draft about the problem." && c?.dataset.ref==="1" && !q("[data-testid=back-to-review]"), (t ? t.value : "no box")+" · "+(c ? c.dataset.ref : "no slot")];'
  js 'q("[data-testid=replying-about-clear]").click(); setVal(q("aside[aria-label=\"Reader panel\"] textarea[aria-label=Question]"),""); return "ok";' >/dev/null; sleep 0.3
  $AB press Escape >/dev/null 2>&1; sleep 0.4
  js 'q("[aria-label=\"All threads\"]").click(); return "ok";' >/dev/null; sleep 1
  click '[data-testid=export-menu]'; sleep 0.8
  check R7 "Export offers the annotated PDF and Notes & passes (Markdown); the Markdown has the answer" '
    const items=qa("[role=menuitem]").map(e=>norm(e.innerText)); const md=await (await fetch("/api/papers/'"$PID"'/notes.md",{headers:{"x-paperpath-token":tok()}})).text();
    return [items.includes("Annotated PDF") && items.includes("Notes & passes (Markdown)") && /every box/.test(md) && /Pass 1/.test(md), items.join(" / ")];'
  shot R7-export
  $AB press Escape >/dev/null 2>&1
  ;;

W)  # the wide view (§7.8): a rail of the five passes, one at a time, the same lock rule as the reader's tab
  PID=$(ANCHOR1)
  apiSh PUT /papers/$PID/passes/1/done '{"done":true}' >/dev/null   # R marks it too; W also runs alone
  go "/read/$PID/passes?path=$(PATHID)&pass=5"; sleep 2.5
  check W1 "a locked pass asked for shows the first open one (pass 2 with its dimensions); later passes are aria-disabled with after pass N" '
    await waitFor(()=>qa("[data-testid=dim-row]").length); const r=qa("[data-testid=pass-rail] button");
    return [r.length===5 && !!q("[data-testid=wide-p2]") && !q("[data-testid=wide-p5]") && /pass=2/.test(location.search) && r[2].getAttribute("aria-disabled")==="true" && /after pass 2/.test(r[2].getAttribute("aria-label")) && r[1].getAttribute("aria-current")==="page" && r[0].querySelector(".pnum").innerText==="✓" && txt("[data-testid=passes-title]").length>5, r.map(b=>b.getAttribute("aria-label")).join(" | ").slice(0,200)];'
  shot W1-wide-rail
  js 'q("[data-testid=rail-4]").click(); return "ok";' >/dev/null; sleep 0.8
  check W1 "…clicking a locked pass does nothing" 'return [!!q("[data-testid=wide-p2]") && /pass=2/.test(location.search), location.search];'
  n0=$(js 'return qa("[data-testid=dim-row]").length;')
  js 'btnByText("Add").click(); return "ok";' >/dev/null; sleep 0.6
  $AB fill 'input[placeholder="e.g. Action space"]' "Proposal source" >/dev/null 2>&1
  $AB fill 'input[placeholder^="e.g. How are actions"]' "Where do the candidate regions come from?" >/dev/null 2>&1
  js 'btnByText("Add dimension").click(); return "ok";' >/dev/null; sleep 1.5
  check W2 "Add puts the learner's own dimension on the path, marked yours" '
    await waitFor(()=>qa("[data-testid=dim-row]").length==='"$(( n0 + 1 ))"'); const r=qa("[data-testid=dim-row]").find(x=>/Proposal source/.test(x.innerText));
    return [!!r && /yours/.test(r.innerText), qa("[data-testid=dim-row]").length+" dimensions"];'
  js 'const r=qa("[data-testid=dim-row]").find(x=>/Proposal source/.test(x.innerText)); setVal(r.querySelector("textarea"),"Selective search, outside the network."); r.querySelector("textarea").blur(); return "ok";' >/dev/null; sleep 2
  js 'btnByText("Propose more").click(); return "ok";' >/dev/null
  waitJs 30 'qa("[data-testid=dim-suggestion]").length>0'
  check W3 "Propose more adds suggestions beside the dimensions and never replaces the learner's own" '
    const s=qa("[data-testid=dim-suggestion]").length; return [s>0 && qa("[data-testid=dim-row]").some(x=>/Proposal source/.test(x.innerText)), s+" suggestions"];'
  shot W3-suggestions
  js 'btnByText("Keep",q("[data-testid=dim-suggestion]")).click(); return "ok";' >/dev/null; sleep 1.5
  js 'const r=qa("[data-testid=dim-row]").find(x=>/Proposal source/.test(x.innerText)); btnByText("Remove",r).click(); return "ok";' >/dev/null; sleep 1.5
  check W4 "Keep makes a suggestion a dimension; Remove takes the learner's off the path and keeps the answer" '
    const d=(await api("/papers/'"$PID"'/passes?path_id='"$(PATHID)"'")).body; const kept=d.dimensions.length;
    return [!qa("[data-testid=dim-row]").some(x=>/Proposal source/.test(x.innerText)) && kept==='"$n0"'+1 && Object.values(d.answers).some(v=>/Selective search/.test(v)), kept+" dimensions · answer kept"];'
  js 'const t=q("[data-testid=dim-row] textarea"); setVal(t,"Two stages: proposals, then a CNN per box."); t.blur(); return "ok";' >/dev/null; sleep 2
  click '[data-testid=done-2]'; sleep 1.5
  check W5 "marking pass 2 done keeps it on screen, ticks it on the rail and opens pass 3" '
    await waitFor(()=>q("[data-testid=rail-2] .pnum")?.innerText==="✓"); return [!!q("[data-testid=wide-p2]") && q("[data-testid=rail-3]").getAttribute("aria-disabled")!=="true", location.search];'
  js 'q("[data-testid=rail-3]").click(); return "ok";' >/dev/null; sleep 1
  js 'const t=q("[data-testid=wide-p3] [data-answer=\"p3.assumptions\"]"); setVal(t,"Assumes proposals cover every object."); t.blur(); return "ok";' >/dev/null; sleep 2
  click '[data-testid=done-3]'; sleep 1.5
  js 'q("[data-testid=rail-4]").click(); return "ok";' >/dev/null; sleep 1
  check W6 "pass 4 has Start an experiment, which opens the journal's Start drawer with this paper attached as pass 4's" '
    await waitFor(()=>q("[data-testid=wide-p4]")); q("[data-testid=pass4-experiment]").click(); await waitFor(()=>q("[role=dialog]"));
    const d=q("[role=dialog]"); const ok=/Start an experiment/.test(d.innerText) && /From Pass 4/.test(d.innerText) && /pass 4 experiment/.test(d.innerText) && /^Pass 4: /.test([...d.querySelectorAll("input")].map(i=>i.value).join(" "));
    return [ok, norm(d.innerText).slice(0,140)];'
  $AB press Escape >/dev/null 2>&1; sleep 0.6
  E4=$(pass4_code "$DB" $PID)   # M16: Mark done on pass 4 needs code from a pass 4 experiment
  apiSh PUT /experiments/$E4/papers/$PID/purpose '{"purpose":"pass4"}' >/dev/null; sleep 1.5   # the page hears passes.changed
  click '[data-testid=done-4]'; sleep 1.5
  js 'q("[data-testid=rail-5]").click(); return "ok";' >/dev/null; sleep 1
  js 'setVal(qa("[data-testid=wide-p5] textarea")[4],"Swap the proposals for a learned head and compare speed."); qa("[data-testid=wide-p5] textarea")[4].blur(); return "ok";' >/dev/null; sleep 2
  check W7 "the critique saves, and Export Markdown saves the notes file (the shared download, M9a-2)" '
    const d=(await api("/papers/'"$PID"'/passes")).body; q("[data-testid=notes-export]").click();
    const saved=await waitFor(()=>/Saved .*\.notes\.md/.test(norm(qa("[role=status]").map(e=>e.innerText).join(" "))), 8000);
    return [qa("[data-testid=wide-p5] textarea").length===5 && /learned head/.test(d.answers["p5.next"]||"") && !!saved && d.strip[4]==="started" && d.done.join()==="1,2,3,4", d.strip.join(",")];'
  shot W7-critique
  # §7.9: Discuss stays in the wide view — a column beside the pass at 1280, a drawer at 390
  $AB set viewport 1280 860 >/dev/null 2>&1; sleep 0.6
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 40 'q("[data-testid=wide-discussion] [aria-label=Conversation]") && !q("[data-testid=thread-streaming] .stream-caret") && qa("[data-testid=wide-discussion] [aria-label=Conversation] p").length>0'
  check W10 "Discuss the critique opens the review beside the pass, staying on the wide view (thread in the URL)" '
    await waitFor(()=>!qa("[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop"),30000); const a=q("aside[data-testid=wide-discussion]");
    return [!!a && !a.closest("[role=dialog]") && /\/passes$/.test(location.pathname) && /thread=/.test(location.search) && /about=5/.test(location.search) && !!q("[data-testid=wide-p5]") && /Discussing pass 5/.test(a.innerText) && !q("[data-testid=wide-discussion] [aria-label=\"All threads\"]"), location.pathname+location.search];'
  shot W10-discuss-column
  check W10b "…the pass's Discuss button now reads Review open and goes to the review instead of starting a second one" '
    const n0=(await api("/papers/'"$PID"'/threads")).body.length; const b=q("[data-testid=discuss-5]"); const label=norm(b.innerText); b.click(); await sleep(1200);
    const n1=(await api("/papers/'"$PID"'/threads")).body.length; const inCol=!!document.activeElement?.closest("aside[data-testid=wide-discussion]");
    return [label==="Review open" && n1===n0 && inCol, label+", threads "+n0+"→"+n1+", focus in review "+inCol];'
  js 'const t=qa("[data-testid=wide-p5] textarea")[1]; setVal(t,"I disagree that the proposals are free."); t.blur(); return "ok";' >/dev/null; sleep 2
  check W11 "…the answer boxes stay editable while the review is open (the answer saves)" '
    const d=(await api("/papers/'"$PID"'/passes")).body; return [/proposals are free/.test(d.answers["p5.disagree"]||"") && !!q("aside[data-testid=wide-discussion]"), (d.answers["p5.disagree"]||"").slice(0,60)];'
  js 'const t=q("aside[data-testid=wide-discussion] textarea[aria-label=Question]"); setVal(t,"Which assumption breaks first?"); await sleep(200); q("aside[data-testid=wide-discussion] button[aria-label=Send]").click(); return "ok";' >/dev/null; sleep 1
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  check W11b "…a follow-up asked in the review streams in beside the pass and is saved to the thread (still on the wide view)" '
    const id=new URLSearchParams(location.search).get("thread"); const t=await waitFor(async()=>{const x=(await api("/threads/"+id)).body; return x.turns.length>=4 && x.turns.at(-1).role==="assistant" ? x : null;}, 20000);
    const a=q("aside[data-testid=wide-discussion]"); return [!!t && /Which assumption breaks first/.test(a.innerText) && /\/passes$/.test(location.pathname) && !q("[data-testid=thread-streaming] .stream-caret"), t ? t.turns.length+" turns" : "no answer saved"];'
  go "$(js 'return location.pathname+location.search;')"; sleep 2.5
  check W12 "…a reload keeps the review open with its conversation; it is the same thread as the reader's" '
    await waitFor(()=>qa("[data-testid=wide-discussion] [aria-label=Conversation] p").length>0); const id=new URLSearchParams(location.search).get("thread"); const t=(await api("/papers/'"$PID"'/threads")).body;
    return [t.some(x=>x.id===id && /^Pass 5 review/.test(x.title)), t.map(x=>x.title).join(" | ").slice(0,120)];'
  js 'q("[data-testid=rail-3]").click(); return "ok";' >/dev/null; sleep 1
  check W13 "…picking another pass keeps the review open" 'return [!!q("[data-testid=wide-p3]") && !!q("aside[data-testid=wide-discussion]") && /thread=/.test(location.search), location.search];'
  js 'q("[data-testid=rail-5]").click(); return "ok";' >/dev/null; sleep 1
  js 'q("[aria-label=\"Close discussion\"]").click(); return "ok";' >/dev/null; sleep 1
  check W14 "✕ closes it (the URL drops the thread; the pass stays)" 'return [!q("[data-testid=wide-discussion]") && !/thread=/.test(location.search) && !!q("[data-testid=wide-p5]"), location.search];'
  $AB set viewport 390 844 >/dev/null 2>&1; sleep 0.8
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 40 'q("[role=dialog] [data-testid=wide-discussion] [aria-label=Conversation]") && !q("[data-testid=thread-streaming] .stream-caret") && qa("[role=dialog] [aria-label=Conversation] p").length>0'
  check W15 "at 390px Discuss opens the review in a full-width drawer, still on the wide view" '
    await waitFor(()=>!qa("[role=dialog] button").some(b=>norm(b.innerText)==="Stop"),30000); const d=q("[role=dialog]"); const r=d?.getBoundingClientRect();
    return [!!d && !!d.querySelector("[data-testid=wide-discussion]") && r.width>=innerWidth-1 && /\/passes$/.test(location.pathname) && /Discussing pass 5/.test(d.innerText) && document.documentElement.scrollWidth<=innerWidth+1, r ? Math.round(r.width)+" of "+innerWidth : "no drawer"];'
  shot W15-discuss-drawer-390
  $AB press Escape >/dev/null 2>&1; sleep 0.8
  check W15b "…Esc closes the drawer and drops the thread from the URL" 'return [!q("[role=dialog]") && !/thread=/.test(location.search), location.search];'
  # the breakpoint: a column from 1200px, a (modal) drawer below it
  $AB set viewport 1200 860 >/dev/null 2>&1; sleep 0.8
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 40 'q("[data-testid=wide-discussion] [aria-label=Conversation] p")'
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  check W18 "at 1200px the review is a column beside the pass, and the pass card keeps room to write" '
    const a=q("aside[data-testid=wide-discussion]"), c=q("[data-testid=wide-p5]"); const w=c?.getBoundingClientRect().width||0;
    return [!!a && !a.closest("[role=dialog]") && w>=360 && document.documentElement.scrollWidth<=innerWidth+1, "pass card "+Math.round(w)+"px, review "+Math.round(a?.getBoundingClientRect().width||0)+"px"];'
  $AB set viewport 1100 860 >/dev/null 2>&1; sleep 1
  check W19 "at 1100px the same review is in a drawer over the pass (modal), the thread still in the URL" '
    const d=await waitFor(()=>q("[role=dialog] [data-testid=wide-discussion]")); return [!!d && !q("aside[data-testid=wide-discussion]") && /thread=/.test(location.search) && qa(".fixed.inset-0").some(e=>!e.closest("[role=dialog]")), location.search];'
  js 'q("[role=dialog] [aria-label=\"Rename thread\"]").click(); await waitFor(()=>q("[role=dialog] input[aria-label=\"Thread title\"]"),3000); q("[role=dialog] input[aria-label=\"Thread title\"]").focus(); return "ok";' >/dev/null
  $AB press Escape >/dev/null 2>&1; sleep 0.6
  check W19b "…Esc in the thread's title box cancels the rename but keeps the drawer open" 'return [!!q("[role=dialog] [data-testid=wide-discussion]") && !q("[role=dialog] input[aria-label=\"Thread title\"]"), "drawer "+!!q("[role=dialog]")+", title box "+!!q("input[aria-label=\"Thread title\"]")];'
  $AB press Escape >/dev/null 2>&1; sleep 0.8
  js 'const t=qa("[data-testid=wide-p5] textarea")[0]; setVal(t,"I learned the proposals cost nothing extra here."); t.blur(); return "ok";' >/dev/null; sleep 2
  check W11c "…below 1200px the drawer closes with Esc and the answer boxes are editable again (the answer saves)" '
    const d=(await api("/papers/'"$PID"'/passes")).body; return [!q("[role=dialog]") && /cost nothing extra/.test(d.answers["p5.learned"]||""), (d.answers["p5.learned"]||"").slice(0,60)];'
  # deleting the thread closes the review; its id in an old URL (or another paper's thread) closes with a note
  $AB set viewport 1280 860 >/dev/null 2>&1; sleep 0.6
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 40 'q("aside[data-testid=wide-discussion] [aria-label=Conversation] p")'
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  gone=$(js 'return new URLSearchParams(location.search).get("thread");')
  js 'q("aside[data-testid=wide-discussion] [aria-label=\"Delete thread\"]").click(); await sleep(300); btnByText("Delete", q("aside[data-testid=wide-discussion]")).click(); return "ok";' >/dev/null; sleep 1.5
  check W20 "deleting the thread from the review closes it (the URL drops it; the thread is gone)" '
    const t=(await api("/papers/'"$PID"'/threads")).body; return [!q("[data-testid=wide-discussion]") && !/thread=/.test(location.search) && !t.some(x=>x.id==="'"$gone"'"), location.search];'
  go "/read/$PID/passes?path=$(PATHID)&pass=5&thread=$gone&about=5"; sleep 0.3
  check W21 "an old link to that deleted review opens the pass with a note instead of a dead review" '
    const s=await waitFor(()=>/no longer exists/.test(norm(qa("[role=status]").map(e=>e.innerText).join(" "))), 8000);
    return [!!s && !q("[data-testid=wide-discussion]") && !/thread=/.test(location.search) && !!q("[data-testid=wide-p5]"), location.search];'
  OTHER=$(sql "select paper_id from path_nodes where path_id='$(PATHID)' and paper_id<>$PID limit 1")
  foreign=$(js 'const r=await api("/qa/ask",{method:"POST",json:{paper_id:'"$OTHER"',mode:"thread",question:"What is the main claim?"}}); return r.body.thread_id||"";')
  go "/read/$PID/passes?path=$(PATHID)&pass=5&thread=$foreign&about=5"; sleep 0.3
  check W22 "another paper's thread in the URL isn't shown under this paper: a note, and no review" '
    const s=await waitFor(()=>/belongs to another paper/.test(norm(qa("[role=status]").map(e=>e.innerText).join(" "))), 8000);
    return [!!s && !q("[data-testid=wide-discussion]") && !/thread=/.test(location.search), "'"$foreign"' · "+location.search];'
  $AB set viewport 1280 860 >/dev/null 2>&1; sleep 0.6
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 40 'q("aside[data-testid=wide-discussion] [aria-label=Conversation]") && qa("aside[data-testid=wide-discussion] [aria-label=Conversation] p").length>0'
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("aside[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  chip=$(js 'return !!q("aside[data-testid=wide-discussion] [data-ref-kind=section]");')
  if [ "$chip" = true ] || [ "$chip" = True ]; then
    js 'q("aside[data-testid=wide-discussion] [data-ref-kind=section]").click(); return "ok";' >/dev/null; sleep 2.5
    check W16 "a section chip in the review opens the reader at that page" 'return [/^\/read\/\d+$/.test(location.pathname) && /page=\d+/.test(location.search), location.pathname+location.search];'
    go "/read/$PID/passes?path=$(PATHID)&pass=5"; sleep 2
    js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
    waitJs 40 'q("aside[data-testid=wide-discussion] [aria-label=Conversation]") && qa("aside[data-testid=wide-discussion] [aria-label=Conversation] p").length>0'
  else
    shcheck W16 "a section chip in the review opens the reader at that page" 0 "no section chip in the fake's answer"
  fi
  tid=$(js 'return new URLSearchParams(location.search).get("thread");')
  click '[data-testid=review-in-reader]'; sleep 2.5
  check W17 "Open in the reader shows the same thread in the reader's Passes tab" '
    await waitFor(()=>q("[aria-label=Conversation]")); return [/^\/read\/\d+$/.test(location.pathname) && /^Passes/.test(q("nav[aria-label=Panel] button.on")?.innerText||"") && /Pass 5 review/.test(q("aside[aria-label=\"Reader panel\"]")?.innerText||""), location.pathname+" · "+(q("nav[aria-label=Panel] button.on")?.innerText||"")];'
  shot W17-in-reader
  js 'q("[aria-label=\"All threads\"]")?.click(); return "ok";' >/dev/null; sleep 0.8
  go "/read/$PID/passes?path=$(PATHID)&pass=5"; sleep 2
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-5]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 40 'q("[data-testid=wide-discussion] [aria-label=Conversation] p")'
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  js 'btnByText("Back to the paper").click(); return "ok";' >/dev/null; sleep 2.5
  check W23 "a review started in the wide view leaves the reader's panel as it was (its passes, no review opened in it)" '
    await waitFor(()=>q("nav[aria-label=Panel]")); await sleep(500); const on=norm(q("nav[aria-label=Panel] button.on")?.innerText);
    return [!q("aside[aria-label=\"Reader panel\"] [aria-label=Conversation]") && (!/^Passes/.test(on) || !!q("[data-testid=passes]")), "panel: "+on+", review in panel "+!!q("aside[aria-label=\"Reader panel\"] [aria-label=Conversation]")];'
  js 'if(!q("[data-testid=passes]")) q("[data-testid=passes-button]")?.click(); return "ok";' >/dev/null; sleep 1.5
  check W8 "the answer typed in the wide view is in the reader's Passes tab (same answers, no reload)" '
    await waitFor(()=>q("[data-testid=passes]")); const t=q("[data-answer=\"p3.assumptions\"]");
    return [!!t && /cover every object/.test(t.value), t ? t.value : "pass 3 box not shown"];'
  go "/paths/$(PATHID)"; sleep 2; js 'btnByText("Dimensions").click(); return "ok";' >/dev/null; sleep 2
  check W9 "the path's comparison now shows the learner's answers in their cells" '
    await waitFor(()=>q("[data-testid=comparison] tbody")); const b=txt("[data-testid=comparison] tbody");
    return [/Two stages: proposals/.test(b) && !/Selective search/.test(b), qa("[data-testid=comparison] tbody td:not(.empty)").length+" filled cells (titles included)"];'
  # M14a: the pass score in the wide view's review (1280: a column; 390: a drawer) and the answer chips
  $AB set viewport 1280 860 >/dev/null 2>&1; sleep 0.6
  go "/read/$PID/passes?path=$(PATHID)&pass=1"; sleep 2
  js 'await waitFor(()=>!qa("[role=status]").length, 8000); const b=q("[data-testid=discuss-1]"); b.scrollIntoView({block:"center"}); await sleep(300); b.click(); return "ok";' >/dev/null
  waitJs 60 'q("aside[data-testid=wide-discussion] [data-testid=scorecard][data-state=done]") && q("aside[data-testid=wide-discussion] [data-testid=answer-chip]")'
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("aside[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  check W24 "Discuss: the score lands first, at the top of the review's scroll area; the composer stays in the column below it" '
    const a=q("aside[data-testid=wide-discussion]"); const sc=a?.querySelector("[data-testid=scorecard]"); const conv=a?.querySelector("[aria-label=Conversation]"); const box=a?.querySelector("textarea[aria-label=Question]")?.getBoundingClientRect();
    return [!!sc && conv.contains(sc) && conv.firstElementChild===sc && /\/ 10/.test(sc.innerText) && /Pass 1/.test(sc.innerText) && !!box && box.bottom<=a.getBoundingClientRect().bottom+1 && box.top>=conv.getBoundingClientRect().bottom-1, sc ? norm(sc.querySelector(".score-h").innerText)+" · composer "+Math.round(box.top)+"–"+Math.round(box.bottom)+" in column to "+Math.round(a.getBoundingClientRect().bottom) : "no scorecard"];'
  shot W24-score-column
  check W25 "…Score again is off while the answers match the score, saying why" '
    const b=q("[data-testid=score-again]"), p=q("[data-testid=score-again-1]");
    return [b.disabled && /haven.t changed/.test(b.title) && !!p && p.disabled, b.title];'
  js 'const t=q("[data-testid=wide-p1] [data-answer=\"p1.contribution\"]"); setVal(t,"A pooling layer that shares features across every region."); t.blur(); return "ok";' >/dev/null; sleep 2
  check W26 "…an edited answer makes the score stale as you type; Score again is then on" '
    const st=await waitFor(()=>q("[data-testid=score-stale]"),8000); const b=q("[data-testid=score-again]");
    return [!!st && !b.disabled && !q("[data-testid=score-again-1]").disabled, st ? norm(st.innerText) : "not stale"];'
  first=$(js 'return q("aside[data-testid=wide-discussion] [data-testid=scorecard]").closest("[aria-label=Conversation]") && (await api("/papers/'"$PID"'/passes")).body.scores["1"].score_id;')
  click '[data-testid=score-again]'; sleep 1
  waitJs 40 'q("aside[data-testid=wide-discussion] [data-testid=scorecard][data-state=done]") && !q("[data-testid=score-stale]")'
  check W27 "…Score again scores the new answers: a new score in the card, no longer stale, Score again off again" '
    const s=(await api("/papers/'"$PID"'/passes")).body.scores["1"]; const sc=q("aside[data-testid=wide-discussion] [data-testid=scorecard]");
    return [s.score_id!=="'"$first"'" && !s.stale && !q("[data-testid=score-stale]") && q("[data-testid=score-again]").disabled && /Rescored since this review started/.test(sc.innerText), "'"$first"' → "+s.score_id];'
  js 'q("aside[data-testid=wide-discussion] [data-testid=answer-chip][data-ref=\"2\"]").click(); return "ok";' >/dev/null
  check W28 "a chip in the column shows that answer: its box is scrolled to, flashed and focused" '
    const t=await waitFor(()=>q("textarea.answer-flash"),4000); await sleep(200);
    return [!!t && t.dataset.answer==="p1.hypothesis" && document.activeElement===t && !/answer_n=/.test(location.search) && !!q("aside[data-testid=wide-discussion]"), t ? t.dataset.answer+" focused "+(document.activeElement===t) : "no flash"];'
  shot W28-chip-flash
  $AB set viewport 390 844 >/dev/null 2>&1; sleep 1
  waitJs 20 'q("[role=dialog] [data-testid=wide-discussion] [data-testid=answer-chip]")'
  check W29 "at 390px the review is a drawer with the score inside it; the composer stays on screen; nothing scrolls sideways" '
    const d=q("[role=dialog]"); const sc=d?.querySelector("[data-testid=scorecard]");
    const box=d?.querySelector("textarea[aria-label=Question]")?.getBoundingClientRect();
    return [!!sc && d.querySelector("[aria-label=Conversation]").contains(sc) && document.documentElement.scrollWidth<=innerWidth+1 && sc.getBoundingClientRect().right<=innerWidth+1 && !!box && box.bottom<=innerHeight+1, sc ? Math.round(sc.getBoundingClientRect().width)+"px card, composer bottom "+Math.round(box?.bottom||0)+" of "+innerHeight : "no card"];'
  shot W29-score-drawer-390
  js 'q("[role=dialog] [data-testid=answer-chip][data-ref=\"1\"]").click(); return "ok";' >/dev/null
  check W30 "…a chip in the drawer steps the drawer aside, flashes the box without focusing it, and offers Back to the discussion" '
    const t=await waitFor(()=>q("textarea.answer-flash"),4000); await sleep(200);
    return [!!t && t.dataset.answer==="p1.problem" && !q("[role=dialog]") && document.activeElement!==t && !!q("[data-testid=back-to-discussion]") && /thread=/.test(location.search), t ? t.dataset.answer : "no flash"];'
  shot W30-drawer-aside-390
  js 'q("[data-testid=back-to-discussion] button").click(); return "ok";' >/dev/null; sleep 1
  check W31 "…Back to the discussion reopens the drawer on the same review" '
    const d=await waitFor(()=>q("[role=dialog] [data-testid=wide-discussion]")); return [!!d && !q("[data-testid=back-to-discussion]"), location.search];'
  $AB press Escape >/dev/null 2>&1; sleep 0.6
  tid=$(sql "select id from threads where paper_id=$PID and pass_no=1 order by created_at desc limit 1")
  $AB set viewport 1280 860 >/dev/null 2>&1; sleep 0.6
  go "/read/$PID/passes?path=$(PATHID)&pass=5&thread=$tid&about=1&answer_n=3"; sleep 0.3
  check W32 "the reader's Open in the wide view link lands on that answer's pass with its box flashed" '
    const t=await waitFor(()=>q("textarea.answer-flash"),8000);
    return [!!t && t.dataset.answer==="p1.contribution" && !!q("[data-testid=wide-p1]") && !/answer_n=/.test(location.search), location.search];'
  # M14b §14.6: the trend, the badges, I disagree / Replying about (1280: column, 390: drawer)
  waitJs 20 'q("aside[data-testid=wide-discussion] [data-testid=scorecard][data-state=done]")'
  check W33 "after two scores the card's header shows the trend: two points, an arrow, and the scores in words" '
    const t=await waitFor(()=>q("aside[data-testid=wide-discussion] [data-testid=score-trend]"),8000); const pts=t?[...t.querySelectorAll("[data-testid=trend-point]")].map(e=>e.textContent):[];
    return [!!t && pts.length===2 && t.querySelector("svg")?.getAttribute("aria-hidden")==="true" && /^Scores: \S+, then \S+$/.test(t.querySelector(".sr-only").textContent) && !t.querySelector("[data-testid=trend-break]"), t ? pts.join(" → ")+" · "+t.querySelector(".sr-only").textContent : "no trend"];'
  shot W33-trend
  check W34 "the rail shows the pass's latest done score beside it, and in the button's name" '
    const r=q("[data-testid=rail-1]"); const b=r?.querySelector("[data-testid=score-badge-1]"); const s=(await api("/papers/'"$PID"'/passes")).body.scores["1"];
    return [!!b && b.dataset.stale==="false" && b.querySelector("[aria-hidden]").textContent===s.overall.toFixed(1) && /score \d+\.\d of 10/.test(r.getAttribute("aria-label")), b ? r.getAttribute("aria-label") : "no badge"];'
  js 'const t=q("[data-testid=wide-p1] [data-answer=\"p1.failed\"]"); t.focus(); setVal(t,(t.value||"")+" And it was slow."); return "ok";' >/dev/null
  check W35 "the badge goes stale while typing (no blur): muted, with the words saying the answers changed" '
    const b=await waitFor(()=>q("[data-testid=rail-1] [data-testid=score-badge-1][data-stale=true]"),8000);
    return [!!b && /answers changed since this score/.test(q("[data-testid=rail-1]").getAttribute("aria-label")) && document.activeElement?.dataset?.answer==="p1.failed" && getComputedStyle(b).textDecorationLine.includes("underline"), b ? q("[data-testid=rail-1]").getAttribute("aria-label") : "not stale"];'
  shot W35-badge-stale
  # the card is collapsed on a later visit to the same score: open its details first
  js 'const tg=q("aside[data-testid=wide-discussion] [data-testid=score-toggle]"); if(tg?.getAttribute("aria-expanded")==="false") tg.click(); (await waitFor(()=>q("aside[data-testid=wide-discussion] [data-testid=score-disagree]"),4000)).click(); return "ok";' >/dev/null; sleep 0.6
  check W36 "I disagree on a point links the reply to its answer (a chip that isn't a button) and prefills the box, with no question number" '
    const s=await waitFor(()=>q("aside[data-testid=wide-discussion] [data-testid=replying-about]"),4000); const c=s?.querySelector("[data-testid=answer-chip-static]"); const t=q("aside[data-testid=wide-discussion] textarea[aria-label=Question]");
    return [!!c && c.tagName!=="BUTTON" && !c.closest("button") && c.dataset.ref==="1" && /^About “.+” \((right|wrong|missing)\): I disagree — $/.test(t.value) && !/\bQ\d/.test(t.value) && document.activeElement===t && t.selectionStart===t.value.length && t.getAttribute("aria-describedby")===s.parentElement.id, t.value.slice(0,90)+" · "+norm(s?.innerText)];'
  shot W36-i-disagree
  $AB set viewport 390 844 >/dev/null 2>&1; sleep 1
  waitJs 20 'q("[role=dialog] [data-testid=wide-discussion]")'
  check W37 "at 390 the link and the prefilled reply survive the column becoming a drawer; the slot and the composer stay on screen" '
    const s=await waitFor(()=>q("[role=dialog] [data-testid=replying-about]"),6000); const t=q("[role=dialog] textarea[aria-label=Question]"); const r=t?.getBoundingClientRect(), sr=s?.getBoundingClientRect();
    return [!!s && /I disagree — $/.test(t.value) && r.bottom<=innerHeight+1 && sr.top>=0 && sr.right<=innerWidth+1 && document.documentElement.scrollWidth<=innerWidth+1, s ? "slot "+Math.round(sr.top)+"–"+Math.round(sr.bottom)+", box bottom "+Math.round(r.bottom)+" of "+innerHeight : "no slot"];'
  shot W37-slot-drawer-390
  js 'const t=q("[role=dialog] textarea[aria-label=Question]"); setVal(t,t.value+"the cost is bounded, not zero."); await sleep(200); q("[role=dialog] button[aria-label=Send]").click(); return "ok";' >/dev/null
  check W38 "…sent, the reply's turn shows the chip at once and the link clears" '
    const c=await waitFor(()=>{const u=qa("[role=dialog] [data-role=user]").filter(x=>/cost is bounded/.test(x.innerText)).at(-1); return u?.querySelector("[data-testid=answer-chip-static]");},3000);
    return [!!c && c.dataset.ref==="1" && !q("[role=dialog] [data-testid=replying-about]"), c ? norm(c.innerText) : "no chip"];'
  js 'return new Promise(r=>{const t=setInterval(()=>{if(!qa("[data-testid=wide-discussion] button").some(b=>norm(b.innerText)==="Stop")){clearInterval(t);r("ok")}},300);setTimeout(()=>{clearInterval(t);r("timeout")},30000)});' >/dev/null
  go "$(js 'return location.pathname+location.search;')"; sleep 2.5
  check W39 "…after a reload the turn still shows its chip; the server kept the link and the reviewer was told which answer" '
    const u=await waitFor(()=>qa("[data-testid=wide-discussion] [data-role=user]").filter(x=>/cost is bounded/.test(x.innerText)).at(-1),10000); const id=new URLSearchParams(location.search).get("thread"); const th=(await api("/threads/"+id)).body; const last=th.turns.filter(t=>t.role==="user").at(-1);
    return [!!u?.querySelector("[data-testid=answer-chip-static][data-ref=\"1\"]") && last.about==="1" && /\[\[A1\]\] On the answer you linked/.test(th.turns.at(-1).text), "about "+last.about];'
  shot W39-linked-turn-390
  $AB press Escape >/dev/null 2>&1; sleep 0.8
  check W40 "at 390 the rail is a row of numbered chips and the badge stays beside its number; nothing scrolls sideways" '
    const r=q("[data-testid=rail-1]"); const b=r?.querySelector("[data-testid=score-badge-1]"); const n=r?.querySelector(".pnum"); const bb=b?.getBoundingClientRect(), nb=n?.getBoundingClientRect();
    return [!!b && bb.width>0 && Math.abs((bb.top+bb.bottom)/2-(nb.top+nb.bottom)/2)<4 && bb.left>=nb.right-1 && bb.right<=r.getBoundingClientRect().right+1 && document.documentElement.scrollWidth<=innerWidth+1, b ? "badge "+Math.round(bb.left)+"–"+Math.round(bb.right)+" after number to "+Math.round(nb.right) : "no badge"];'
  shot W40-rail-badge-390
  $AB set viewport 1280 860 >/dev/null 2>&1; sleep 0.6
  ;;

Q)  # the question bank: the Research board (M11)
  go /research; sleep 2
  check Q1 "Research is in the nav; the pass question is on the board under Open with its source; opened, Extend (M8) and Test in an experiment are on" '
    await waitFor(()=>qa("[data-testid=board-card]").length, 45000); const c=qa("[data-testid=board-card]")[0];
    const inOpen=!!c.closest("[data-testid=column-open]"); c.querySelector("[data-testid=board-open]").click();
    await waitFor(()=>q("[data-testid=bank-item]")); const i=q("[data-testid=bank-item]");
    return [!!q("a[href=\"/research\"]") && inOpen && /Pass 1/.test(c.innerText) && !btnByText("Extend path from this",i).disabled && !btnByText("Test in an experiment",i).disabled && /item=/.test(location.search), norm(i.innerText).slice(0,140)];'
  go /research; sleep 1.5
  click '[data-testid=new-item]'; fill '#bank-text' "Would a learned proposal head close the speed gap on its own?"
  js 'btnByText("Experiment idea").click(); return "ok";' >/dev/null; sleep 0.4
  js 'btnByText("Add").click(); return "ok";' >/dev/null; sleep 1.5
  check Q2 "New question adds an experiment idea to Open; the column count follows" '
    await waitFor(()=>qa("[data-testid=column-open] [data-testid=board-card]").length===2); const h=txt("[data-testid=column-open] h3");
    return [/2/.test(h) && qa("[data-testid=board-card]").some(x=>/experiment idea/.test(x.innerText)), h];'
  js 'qa("[data-testid=board-card]").find(x=>/learned proposal head/.test(x.innerText)).querySelector("[data-testid=board-open]").click(); return "ok";' >/dev/null; sleep 1
  js 'const s=q("[data-testid=item-status]"); s.value="answered"; s.dispatchEvent(new Event("change",{bubbles:true})); return "ok";' >/dev/null
  sleep 1.2
  check Q3 "marking one answered moves it to the Answered column, and the drawer shows its stage" '
    await waitFor(()=>qa("[data-testid=column-answered] [data-testid=board-card]").length===1);
    return [/answered/.test(txt("[data-testid=item-stage]")) && qa("[data-testid=column-open] [data-testid=board-card]").length===1, txt("[data-testid=column-answered] h3")+" · "+txt("[data-testid=item-stage]")];'
  go /research; sleep 1.5
  js 'btnByText("Experiment ideas").click(); return "ok";' >/dev/null; sleep 1
  check Q4 "the kind filter shows only experiment ideas" '
    const it=qa("[data-testid=board-card]"); return [it.length===1 && /experiment idea/.test(it[0].innerText), it.length+" shown"];'
  shot Q4-questions
  js 'btnByText("All").click(); return "ok";' >/dev/null; sleep 1
  ;;

A)  # alignment: every M7 screen at desktop and phone width, no horizontal scroll, controls on one baseline
  PID=$(ANCHOR1)
  for w in 1280 390; do
    $AB set viewport $w 860 >/dev/null 2>&1; sleep 0.6
    for u in "/paths/$(PATHID)" "/read/$PID/passes?path=$(PATHID)" "/read/$PID/passes?path=$(PATHID)&pass=2" "/research"; do
      go "$u"; sleep 2
      check A-$w-${u//[^a-z]/} "no horizontal page scroll at ${w}px on $u" '
        return [document.documentElement.scrollWidth<=innerWidth+1, document.documentElement.scrollWidth+" ≤ "+innerWidth];'
      shot A-$w-${u//[^a-z]/}
    done
  done
  $AB set viewport 1280 860 >/dev/null 2>&1
  go "/paths/$(PATHID)"; sleep 2; js 'btnByText("List").click(); return "ok";' >/dev/null; sleep 1
  check A-ctl "the primary control's buttons share a height with the other small buttons" '
    const hs=qa("[data-testid=primary-control] button").map(b=>Math.round(b.getBoundingClientRect().height)); const ref=Math.round(btnByText("Rebuild").getBoundingClientRect().height);
    return [hs.length>0 && new Set(hs).size===1, "control "+[...new Set(hs)].join(",")+"px, toolbar "+ref+"px"];'
  ;;
esac
