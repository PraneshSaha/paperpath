#!/bin/zsh
# M12 acceptance scenarios (docs/phases/M12.md §12.1, §12.9): Find answers, driven through a real, headed browser
# on the synthetic scholar world (PAPERPATH_SCHOLAR=synthetic) with the dev AI provider.
# Usage: m12.sh <section>   S F N W R Q P A
#   S setup · F Find answers from the Board: running line, the list by likelihood with quoted sentences
#   N Not relevant, Undo, Show dismissed · W Search more widely
#   R Read now on a paper with no PDF: the reader pins the question; Record answer cites the paper and answers it
#   Q a paper with a PDF opened for a question: the Questions tab opens with it pinned, and Find answers there
#   P no AI provider: ranked by similarity only · A alignment (1280 and 390 px)
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR (the scratch server's data folder), PDFS.
set -u
HERE=${0:A:h}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db
Q1="Does the fixed RoI pooling grid still help small objects at higher input resolution?"

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const btnByText=(t,root=document)=>[...root.querySelectorAll('button,a,[role=menuitem]')].find(b=>norm(b.innerText).startsWith(t));
const setVal=(el,v)=>{const P=el.tagName==='TEXTAREA'?HTMLTextAreaElement:HTMLInputElement; Object.getOwnPropertyDescriptor(P.prototype,'value').set.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};
const bcard=(re)=>qa('[data-testid=board-card]').find(x=>re.test(x.innerText));
const cands=()=>qa('[data-testid=answer-candidate]');
const cand=(re)=>cands().find(x=>re.test(x.innerText));
const drawer=()=>q('[data-testid=answers-drawer]');"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() { sqlite3 "$DB" "$1"; }
jid() { python3 -c "import sys,json;print(json.load(sys.stdin)['id'])"; }
waitPath() { local i st; for i in $(seq 1 60); do st=$(sql "select status from paths where id='$1'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done; }
GP() { sql "select paper_id from paper_files limit 1"; }
I1() { sql "select id from research_items where text like 'Does the fixed RoI%'"; }
I2() { sql "select id from research_items where text like 'Is a 4x4 grid%'"; }
Z2() { sql "select paper_id from answer_candidates where json_extract(record_json,'\$.title') like 'Notes on adaptive pooling%' and paper_id is not null"; }
waitDone() { local i; for i in $(seq 1 60); do [ "$(sql "select status from answer_searches where item_id='$1'")" != running ] && break; sleep 1; done; }

case $SEC in
S)  # a path (puts Fast R-CNN in the database), an imported paper, a question from Fast R-CNN and one from it
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  A=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jid)
  waitPath $A; apiSh POST /paths/$A/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/import >/dev/null
  for i in $(seq 1 30); do [ -n "$(GP)" ] && break; sleep 1; done
  F=$(sql "select id from papers where title='Fast R-CNN' limit 1"); P=$(GP)
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"$Q1\",\"path_id\":\"$A\",\"source_paper_id\":$F,\"source_quote\":\"RoI pooling divides every region into a 7 by 7 grid and max-pools inside each cell.\"}" >/dev/null
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"Is a 4x4 grid enough for small-object recall?\",\"path_id\":\"$A\",\"source_paper_id\":$P,\"paper_ids\":[$P]}" >/dev/null
  shcheck S1 "setup: Fast R-CNN is known, GridPool is imported, two questions" $([ -n "$F" ] && [ -n "$P" ] && [ "$(sql 'select count(*) from research_items')" = 2 ] && echo 1 || echo 0) "fast-rcnn=$F gridpool=$P"
  ;;

F)  # Find answers from the Board
  go /research; sleep 2
  check F1 "each question card offers Find answers; nothing has been searched" '
    await waitFor(()=>bcard(/fixed RoI pooling/)); const b=qa("[data-testid=board-card] [data-testid=find-answers]");
    return [b.length===2 && /Find answers/.test(norm(b[0].innerText)) && /OpenAlex/.test(b[0].title), b.length+" buttons · "+b[0].title.slice(0,60)];'
  js 'window.__seen=[]; const o=new MutationObserver(()=>{const l=bcard(/fixed RoI pooling/)?.querySelector("[data-testid=answers-line]"); if(l && l.querySelector(".spin")) window.__seen.push(norm(l.innerText));}); o.observe(document.body,{subtree:true,childList:true,characterData:true}); return 1;' >/dev/null
  js 'bcard(/fixed RoI pooling/).querySelector("[data-testid=find-answers]").click(); return 1;' >/dev/null
  waitJs 60 'bcard(/fixed RoI pooling/)?.querySelector("[data-testid=answers-open]")' >/dev/null
  check F2 "the card showed the search running (a spinner and a step), then N possible answers with how many may answer" '
    const l=bcard(/fixed RoI pooling/).querySelector("[data-testid=answers-line]"); const t=norm(l.innerText);
    return [window.__seen.length>0 && /\d+ possible answers/.test(t) && /\d+ may answer/.test(t) && /looked just now/.test(t), "seen: "+[...new Set(window.__seen)].slice(0,3).join(" / ")+" · now: "+t];'
  shot F2-card
  js 'window.__count=Number(norm(bcard(/fixed RoI pooling/).querySelector("[data-testid=answers-open]").innerText).match(/\d+/)[0]); bcard(/fixed RoI pooling/).querySelector("[data-testid=answers-open]").click(); return 1;' >/dev/null; sleep 1.5
  check F3 "Possible answers opens with the question, May answer it first, then Related; the URL says so" '
    await waitFor(()=>drawer() && cands().length); const h=qa("[data-testid=answers-list] h3").map(x=>norm(x.innerText));
    const n=Number((txt("[data-testid=show-unlikely]").match(/\d+/)||[0])[0]);
    return [/answers=1/.test(location.search) && /fixed RoI pooling/.test(drawer().innerText) && /^may answer it$/i.test(h[0]) && h.some(x=>/^related$/i.test(x)) && cands().length===window.__count, h.join(" | ")+" · "+cands().length+" papers shown (card said "+window.__count+"), "+n+" unlikely hidden"];'
  check F4 "a may-answer paper has a reason (AI) and a quoted sentence from its abstract; title-only papers say so and carry no quote" '
    const m=cands().filter(c=>c.dataset.likely==="may_answer"); const noAbs=cands().filter(c=>/No abstract available/.test(c.innerText));
    return [m.length>0 && m.every(c=>c.querySelector("[data-testid=evidence]") && /from the abstract/.test(c.innerText) && /AI/.test(c.innerText)) && noAbs.every(c=>!c.querySelector("[data-testid=evidence]") && c.dataset.likely!=="may_answer"), m.length+" may answer · "+noAbs.length+" title-only · "+norm(m[0]?.querySelector("[data-testid=evidence]")?.innerText).slice(0,70)];'
  check F5 "each paper says what it cites, its PDF state, and offers Read now and Not relevant; the preprint and published versions show once" '
    const all=cands(); const t=all.map(c=>norm(c.innerText)); const pair=t.filter(x=>/^Region pooling at higher input resolution/.test(x));
    return [all.every(c=>c.querySelector("[data-testid=read-now]") && c.querySelector("[data-testid=not-relevant]")) && t.every(x=>/cites Fast R-CNN|wider search/.test(x) && /In your library|PDF may be available|No PDF found/.test(x)) && pair.length===1, t.length+" cards; pair="+pair.length];'
  check F6 "the footer says when it looked, how many cite Fast R-CNN, that reasons are by your AI provider; and offers wider and again" '
    const f=txt("[data-testid=answers-foot]"); return [/Looked just now/.test(f) && /\d+ cite Fast R-CNN/.test(f) && /reasons by your AI provider/.test(f) && !q("[data-testid=search-wider]").disabled && !!q("[data-testid=search-again]"), f];'
  shot F6-drawer
  ;;

N)  # Not relevant, Undo, Show dismissed
  go "/research?item=$(I1)&answers=1"; sleep 2
  js 'await waitFor(()=>cands().length); window.__n=cands().filter(c=>!/dismissed/.test(c.innerText)).length; window.__t=norm(cands().at(-1).querySelector("b").innerText); cands().at(-1).querySelector("[data-testid=not-relevant]").click(); return window.__t;' >/dev/null; sleep 1.2
  check N1 "Not relevant takes it off the list and offers Undo" '
    await waitFor(()=>cands().length===window.__n-1); return [!cand(new RegExp(window.__t.slice(0,20))) && /Dismissed/.test(toastTxt()) && /Undo/.test(toastTxt()), toastTxt()];'
  js 'btnByText("Undo", q("[role=status]").parentElement).click(); return 1;' >/dev/null; sleep 1.5
  check N2 "Undo puts it back" 'await waitFor(()=>cands().length===window.__n); return [!!cand(new RegExp(window.__t.slice(0,20))), cands().length+" papers"];'
  js 'cand(new RegExp(window.__t.slice(0,20))).querySelector("[data-testid=not-relevant]").click(); return 1;' >/dev/null; sleep 1.5
  click '[data-testid=show-dismissed]'; sleep 1.5
  check N3 "Show 1 dismissed brings it back greyed, marked dismissed, with Undo" '
    const c=await waitFor(()=>cand(new RegExp(window.__t.slice(0,20)))); return [!!c && /dismissed/.test(c.innerText) && !!c.querySelector("[data-testid=undismiss]") && /Hide 1 dismissed/.test(txt("[data-testid=show-dismissed]")), norm(c?.innerText).slice(0,80)];'
  shot N3-dismissed
  ;;

W)  # Search more widely
  go "/research?item=$(I1)&answers=1"; sleep 2
  js 'await waitFor(()=>cands().length); window.__n=cands().length; return 1;' >/dev/null
  click '[data-testid=search-wider]'; sleep 1
  waitDone $(I1); sleep 1.5
  check W1 "Search more widely keeps the list and adds papers marked wider search; it can't be pressed again" '
    await waitFor(()=>qa("[data-testid=answer-candidate]").some(c=>/wider search/.test(c.innerText))); const f=txt("[data-testid=answers-foot]");
    return [cands().length>window.__n && /from a wider search/.test(f) && q("[data-testid=search-wider]").disabled, window.__n+" → "+cands().length+" · "+f];'
  shot W1-wider
  ;;

R)  # Read now on a paper with no PDF; Record answer from it
  go "/research?item=$(I1)&answers=1"; sleep 2
  js 'await waitFor(()=>cand(/Notes on adaptive pooling/)); cand(/Notes on adaptive pooling/).querySelector("[data-testid=read-now]").click(); return 1;' >/dev/null; sleep 3
  check R1 "Read now adds it to the library and opens it for the question: no PDF found, Upload PDF, the question pinned" '
    await waitFor(()=>q("[data-testid=reading-for]")); return [/\/read\/\d+/.test(location.pathname) && /item=/.test(location.search) && /No PDF found/.test(document.body.innerText) && !!q("[data-testid=upload-pdf]") && /fixed RoI pooling/.test(txt("[data-testid=reading-for]")), location.pathname+location.search];'
  shot R1-no-pdf
  click '[data-testid=record-answer]'; sleep 1
  check R2 "Record answer: the finding form cites this paper and is ticked as answering the question" '
    await waitFor(()=>q("[data-testid=reading-for] [data-testid=finding-paper]")); return [/Notes on adaptive pooling/.test(txt("[data-testid=finding-paper]")) && q("[data-testid=finding-answers]").checked, txt("[data-testid=finding-paper]")];'
  js 'btnByText("supported", q("[data-testid=reading-for] [role=group]")).click(); setVal(q("#finding-body"), "Their table shows the grid still adds 2 points on small objects at 1333px."); return 1;' >/dev/null; sleep 0.4
  shot R2-record
  click '[data-testid=save-finding]'; sleep 1.5
  check R3 "saved: the pinned box shows the answer; the question is Answered with a finding citing the paper" '
    await waitFor(()=>q("[data-testid=recorded-answer]")); const i=(await api("/research-items/'$(I1)'")).body; const f=i.findings.at(-1);
    return [i.stage==="answered" && f.answers && /Notes on adaptive pooling/.test(f.paper?.title||"") && /Answer recorded/.test(toastTxt()) && i.papers.some(p=>p.id===f.paper.id), i.stage+" · "+(f.paper?.title||"")];'
  shot R3-answered
  click '[data-testid=back-to-answers]'; sleep 2
  check R4 "Back to possible answers: that paper is In your library and offers Open; the card is under Answered with Find more" '
    await waitFor(()=>cand(/Notes on adaptive pooling/)); const c=cand(/Notes on adaptive pooling/);
    return [/In your library/.test(c.innerText) && norm(c.querySelector("[data-testid=read-now]").innerText)==="Open" && !!bcard(/fixed RoI pooling/)?.closest("[data-testid=column-answered]"), norm(c.innerText).slice(0,90)];'
  ;;

Q)  # a paper with a PDF, opened for a question
  P=$(GP); go "/read/$P?item=$(I2)"; sleep 3
  check Q1 "the Questions tab opens with the question pinned (Record answer, Back to possible answers)" '
    await waitFor(()=>q("[data-testid=reading-for]")); return [/Is a 4x4 grid/.test(txt("[data-testid=reading-for]")) && !!q("[data-testid=record-answer]") && !!q("[data-testid=back-to-answers]") && !!q(".reader-pages, [data-testid=reader-pages], canvas"), txt("[data-testid=reading-for]").slice(0,80)];'
  check Q2 "the paper's question in the tab offers Find answers" '
    const r=qa("[data-testid=reader-question]").find(x=>/Is a 4x4 grid/.test(x.innerText)); return [!!r?.querySelector("[data-testid=find-answers]"), norm(r?.innerText).slice(0,90)];'
  shot Q1-reader-pinned
  js 'qa("[data-testid=reader-question]").find(x=>/Is a 4x4 grid/.test(x.innerText)).querySelector("[data-testid=find-answers]").click(); return 1;' >/dev/null
  waitDone $(I2); sleep 2
  check Q3 "it searches from the reader (GridPool isn't on OpenAlex: a topic search) and its line links to the list" '
    const r=await waitFor(()=>qa("[data-testid=reader-question]").find(x=>/Is a 4x4 grid/.test(x.innerText) && x.querySelector("[data-testid=answers-open], [data-testid=find-answers]"))); const s=(await api("/research-items/'$(I2)'/answers")).body.search;
    return [s.status==="done" && s.seeds.length && !s.seeds[0].found, s.status+" · seeds "+JSON.stringify(s.seeds).slice(0,80)+" · "+norm(r?.querySelector("[data-testid=answers-line]")?.innerText)];'
  ;;

P)  # no AI provider: similarity only
  for id in $(apiSh GET /providers | python3 -c 'import sys,json; d=json.load(sys.stdin); print(" ".join(p["id"] for p in (d["providers"] if isinstance(d,dict) else d)))'); do apiSh DELETE /providers/$id >/dev/null; done
  go "/research?item=$(I1)&answers=1"; sleep 2
  click '[data-testid=search-again]'; sleep 1
  waitDone $(I1); sleep 2
  check P1 "with no provider it ranks by similarity only, says how to get reasons, and shows no AI reasons or quotes" '
    await waitFor(()=>q("[data-testid=ranked-similarity]")); return [/Ranked by similarity only/.test(txt("[data-testid=ranked-similarity]")) && !q("[data-testid=evidence]") && !q("[data-testid=likely]") && cands().some(c=>/similarity 0\./.test(c.innerText)), txt("[data-testid=ranked-similarity]")];'
  check P2 "the dismissed and read papers are kept across a new search" '
    const d=(await api("/research-items/'$(I1)'/answers?include_dismissed=true")).body.candidates; return [d.some(c=>c.dismissed) && d.some(c=>c.paper_id && /Notes on adaptive/.test(c.title)), d.filter(c=>c.dismissed).length+" dismissed"];'
  shot P1-similarity
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  ;;

A)  # alignment
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    for p in /research "/research?item=$(I1)&answers=1" "/read/$(Z2)?item=$(I1)" "/read/$(GP)?item=$(I2)"; do
      go "$p"; sleep 3
      n=$(echo "$p" | tr '/?=&' '____' | cut -c1-40)
      check "A$w$n" "no horizontal scroll at ${w}px on $p, and nothing spills out of a card or the drawer" 'await sleep(500);
        const boxes=qa(".card,[data-testid=answer-candidate],[data-testid=reading-for],[role=dialog]");
        const spill=boxes.flatMap(c=>{const r=c.getBoundingClientRect(); return [...c.querySelectorAll("*")].filter(x=>{const b=x.getBoundingClientRect(); return b.width>0 && b.right>r.right+1 && getComputedStyle(x).position!=="fixed" && !x.closest(".overflow-auto,.overflow-x-auto,.overflow-y-auto,[class*=overflow-hidden]");}).map(x=>x.tagName+"."+(x.className||"").toString().slice(0,30));});
        const dlg=q("[role=dialog]")?.getBoundingClientRect();
        return [document.documentElement.scrollWidth<=innerWidth+1 && spill.length===0 && (!dlg || (dlg.left>=-1 && dlg.right<=innerWidth+1)), document.documentElement.scrollWidth+"/"+innerWidth+(spill.length?" spill: "+spill.slice(0,3).join(", "):"")];'
      shot "A-$w$n"
    done
  done
  $AB set viewport 1280 900 >/dev/null 2>&1
  ;;
esac
