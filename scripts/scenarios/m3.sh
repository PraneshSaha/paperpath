#!/bin/zsh
# M3 acceptance scenarios (docs/testing/M3-scenarios.md), driven through a real, headed browser.
# Usage: m3.sh <section>   run order: N B F V D E X C P L R S Z   (O: live OpenAlex + Claude Code, own server)
# R and S make extra paths (a 2019+ one, finalised story and map ones): run them after the sections that
# read "the latest path" or count paths and downloads.
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (server data folder), PDFS (M2 fixture PDFs).
# The server runs with PAPERPATH_DEV=1 PAPERPATH_SCHOLAR=synthetic (the stubbed source) unless O.
set -u
source "${0:A:h}/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const steps=()=>qa('[aria-label=\"Build log\"] .step');
const stepOf=(id)=>q('[aria-label=\"Build log\"] [data-step='+id+']');
const pid=()=>location.pathname.split('/')[2];
const P=async()=>(await api('/paths/'+pid())).body;
const detail=()=>q('[aria-label=\"Paper details\"]');
const dtitle=()=>norm(detail()?.querySelector('.ptitle')?.innerText);
const nodes=()=>qa('.graph-box g.gnode');
const btnIn=(el,name)=>[...(el?.querySelectorAll('button,a')||[])].find(b=>norm(b.innerText)===name||b.getAttribute('aria-label')===name);
const toastTxt=()=>norm(q('[role=status]')?.innerText||qa('[data-sonner-toast],[role=status],.toast').map(e=>e.innerText).join(' '));"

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
# the newest path with this status (or any)
pathId() { sql "select id from paths ${1:+where status='$1'} order by created_at desc limit 1"; }
seg() { js "const b=qa('[role=radiogroup][aria-label=\"$1\"] [role=radio], [aria-label=\"$1\"] button').find(x=>norm(x.innerText).startsWith('$2')); if(!b) return 'missing'; b.click(); return 'ok';" >/dev/null; sleep $PAUSE; }
clickNode() {  # clickNode <title regex> : a real click on that node in the current graph
  local id=$(js "const n=(await P()).nodes.find(n=>new RegExp('$1','i').test(n.title)); return n?n.id:'';")
  [ -z "$id" ] && { echo "  (no node /$1/)"; return 1; }
  $AB scrollintoview "g[data-node=\"$id\"]" >/dev/null 2>&1
  click "g[data-node=\"$id\"]"; sleep 0.6
}
buildTopic() {  # buildTopic "<topic>" [depth label]  — through the form; waits for the build to end
  go /paths/new; sleep 1
  fill '#topic-in' "$1"
  [ -n "${2:-}" ] && seg Depth "$2"
  btn "Build path"
  waitJs 90 "q('[aria-label=\"Build log\"]') && /done|failed/.test(norm(q('[aria-label=\"Build log\"]').innerText.split('\n')[1]))" || echo "  (build didn't end)"
  sleep 1
}

case $SEC in
N)  # the new-path form, before and after a model is set up
  go /paths/new; sleep 1
  check N1 "no model: the form says why and links to Preferences; Build is disabled" '
    await waitFor(()=>q("form[aria-label=\"New path\"]"));
    const c = norm(qa("[role=alert],[role=note],.callout,div").find(d=>/needs an AI model/.test(d.innerText) && d.children.length<8)?.innerText);
    const b = qa("button").find(x=>norm(x.innerText)==="Build path");
    return [/needs an AI model/.test(c) && b?.disabled && !!q("a[href=\"/preferences/providers\"]"), c.slice(0,120)+" · build disabled="+b?.disabled];'
  shot N1-no-model
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  go /paths/new; sleep 1.5
  check N2 "with a model: the line names it, links to role routing, no subscription pill for an API model" '
    const t = norm(q("form[aria-label=\"New path\"]").innerText);
    return [/Path builder runs on Fake planner \(planner\)/.test(t) && !!q("form a[href=\"/preferences/roles\"]") && !/subscription/i.test(t), (t.match(/Path builder[^·]*·[^·]*/)||[""])[0]];'
  check N3 "tabs Topic / Papers / Folder; depth Quick ~5 / Standard ~12 / Deep 20+" '
    const t = norm(q("form[aria-label=\"New path\"]").innerText);
    return [/Topic\s*Papers\s*Folder/.test(t) && /Quick · ~5/.test(t) && /Standard · ~12/.test(t) && /Deep · 20\+/.test(t), t.slice(0,140)];'
  check N4 "side branches on; frontier window 12/24/36, default 24 (open problems are automatic since M6: no switch)" '
    const s = q("select[aria-label=\"Frontier window\"]");
    const sb = qa("label").find(l=>/side branches/i.test(l.innerText))?.querySelector("input");
    const op = qa("label").find(l=>/open problems/i.test(l.innerText));
    return [sb?.checked && !op && [...s.options].map(o=>o.value).join()==="12,24,36" && s.value==="24", "branches="+sb?.checked+" openProblemsSwitch="+!!op+" window="+s.value];'
  seg "Start from" Papers
  check N5 "Papers tab: a library picker and PDF upload" 'return [!!q("ul[aria-label=\"Library papers\"]") && qa("button").some(b=>/Upload PDFs/.test(b.innerText)), norm(q("form").innerText).slice(0,160)];'
  shot N5-papers-tab
  seg "Start from" Folder
  check N6 "Folder tab: a folder field and a watch option" 'return [!!q("#folder-in") && qa("label").some(l=>/Watch this folder/.test(l.innerText)), q("#folder-in")?.placeholder];'
  seg "Start from" Topic
  ;;

R)  # recency: Classics / Balanced / Recent and a From year, sent with the build and applied to it
  go /paths/new; sleep 1
  check R1 "Recency defaults to Balanced; the foundations box waits for a year" '
    const on = qa("[aria-label=\"Recency\"] [aria-checked=true], [aria-label=\"Recency\"] [aria-pressed=true]").map(b=>norm(b.innerText));
    const keep = qa("label").find(l=>/Keep 1–2 foundations/.test(l.innerText))?.querySelector("input");
    return [on.join()==="Balanced" && keep?.disabled && keep?.checked, "on="+on+" keep.disabled="+keep?.disabled];'
  fill '#topic-in' "R-CNN and how object detection got fast"
  fill '#from-year' "1700"
  check R2 "an impossible year says why and blocks Build" '
    const b = qa("button").find(x=>norm(x.innerText)==="Build path"); const e = norm(q("#from-year-error")?.innerText);
    return [b?.disabled && /1900 to \d{4}/.test(e) && q("#from-year").getAttribute("aria-invalid")==="true", "build disabled="+b?.disabled+" · "+e];'
  fill '#from-year' "2019"
  seg Recency Recent
  js 'const i=qa("label").find(l=>/Keep 1–2 foundations/.test(l.innerText)).querySelector("input"); if(!i.disabled && i.checked) i.click(); return i.checked;' >/dev/null
  shot R2-recency-form
  btn "Build path"
  waitJs 60 "stepOf('done')?.dataset.status==='ok'" || echo "  (build didn't finish)"
  PR=$(pathId)
  check R3 "the path keeps the choice, every paper is from 2019 on, and the log says what was asked" '
    const p = (await api("/paths/'"$PR"'")).body; const ys = p.nodes.map(n=>n.year).filter(Boolean); const sel = norm(stepOf("select")?.innerText);
    return [p.options.recency==="recent" && p.options.from_year===2019 && p.options.keep_foundations===false && ys.length>0 && Math.min(...ys)>=2019 && /from 2019 on only/.test(sel), "years "+Math.min(...ys)+"–"+Math.max(...ys)+" · "+(sel.match(/focus:[^\n]*/)||[""])[0].slice(0,120)];'
  before=$(sql "select count(*) from agent_runs where agent='path_intent'")
  btn "Rebuild from scratch"
  sleep 1
  waitJs 60 "stepOf('done')?.dataset.status==='ok'" || echo "  (rebuild didn't finish)"
  sleep 1
  after=$(sql "select count(*) from agent_runs where agent='path_intent'")
  st=$(sql "select status from paths where id='$PR'")
  opts=$(sql "select json_extract(input_json,'$.from_year') from paths where id='$PR'")
  shcheck R4 "Rebuild on the build page asks the model for the topic again, keeps the options, ends as a draft" $([ "$after" -gt "$before" ] && [ "$st" = draft ] && [ "$opts" = 2019 ] && echo 1 || echo 0) "intent runs $before → $after · status $st · from_year $opts"
  ;;

S)  # shape: one method gets its story, a field gets a map with families to go deeper into
  go /paths/new; sleep 1
  check S1 "Shape defaults to Auto, with Story of a method and Map of a field" '
    const opts = qa("[aria-label=\"Shape\"] button").map(b=>norm(b.innerText)); const on = qa("[aria-label=\"Shape\"] [aria-pressed=true]").map(b=>norm(b.innerText));
    return [opts.join("|")==="Auto|Story of a method|Map of a field" && on.join()==="Auto", opts.join("|")+" · on="+on];'
  fill '#topic-in' "R-CNN"
  btn "Build path"
  waitJs 60 "stepOf('done')?.dataset.status==='ok'" || echo "  (build didn't finish)"
  check S2 "Auto on a single method: the topic step says story, centred on the method" '
    const t = norm(stepOf("intent")?.innerText); return [/shape: story of “Faster R-CNN/.test(t), (t.match(/shape:[^\n]*/)||[""])[0].slice(0,100)];'
  PS=$(pathId)
  go "/paths/$PS"; sleep 2
  check S3 "a story has no families strip" 'return [!q("[aria-label=\"Families of approaches\"]"), "ok"];'
  go /paths/new; sleep 1
  fill '#topic-in' "R-CNN"
  seg Shape Map
  btn "Build path"
  waitJs 60 "stepOf('done')?.dataset.status==='ok'" || echo "  (build didn't finish)"
  PM=$(pathId)
  go "/paths/$PM"; sleep 2
  check S4 "Map chosen by hand: a families strip lists each stage's family; Go deeper waits for finalise on a draft" '
    const box = q("[aria-label=\"Families of approaches\"]"); const rows = box ? [...box.querySelectorAll("li")] : [];
    const p = (await api("/paths/'"$PM"'")).body; const want = [...new Set(p.stages.map(s=>s.approach).filter(Boolean))];  // one row per family
    const shown = rows.map(r=>r.dataset.approach);
    return [rows.length>0 && shown.join("|")===want.join("|") && rows.every(r=>r.querySelector("button").disabled) && /finalise this path first/.test(norm(box.innerText)), shown.join(" | ")];'
  shot S4-families
  btn "Finalise path"; sleep 2
  js 'qa("[aria-label=\"Families of approaches\"] li button")[0]?.click(); return 1;' >/dev/null; sleep 3
  check S5 "Go deeper builds a path about that family" '
    const p = (await api("/paths/"+location.pathname.split("/")[2])).body;
    return [location.pathname.split("/")[2]!=="'"$PM"'" && /one family of approaches in/.test(p.title + " " + (p.options?.topic||"")), (p.options?.topic||p.title||"").slice(0,100)];'
  ;;

B)  # build from a topic: the log fills in live, then Review draft
  go /paths/new; sleep 1
  fill '#topic-in' "R-CNN and how object detection got fast"
  # record every state each step shows, from before the click (the synthetic build takes about a second)
  js 'window.__seen=[]; const rec=()=>steps().forEach(s=>{const k=s.dataset.step+":"+s.dataset.status; if(!window.__seen.includes(k)) window.__seen.push(k);}); new MutationObserver(rec).observe(document.body,{subtree:true,childList:true,attributes:true,attributeFilter:["data-status"]}); return 1;' >/dev/null
  btn "Build path"
  check B1 "the build log appears right away, with steps arriving live (running, then done)" '
    await waitFor(()=>stepOf("done")?.dataset.status==="ok", 30000);
    const seen = window.__seen; const running = seen.filter(x=>x.endsWith(":running")).length;
    const order = seen.filter(x=>x.endsWith(":ok")).map(x=>x.split(":")[0]);
    const dom = steps().map(s=>s.dataset.step);  // the step list the page shows, in its order
    return [dom.length>=10 && dom[0]==="intent" && dom.at(-1)==="done" && running>=3 && order.join()===dom.join(), dom.length+" steps; "+running+" seen running; done in order: "+(order.join()===dom.join())];'
  check B2 "every step done, each with its detail line (intent shows the TopicSpec)" '
    const ok = steps().filter(s=>s.dataset.status==="ok").length;
    const d = norm(stepOf("intent")?.querySelector(".det")?.innerText);
    const noDet = steps().filter(s=>s.dataset.step!=="done" && !norm(s.querySelector(".det")?.innerText)).map(s=>s.dataset.step);
    return [ok===steps().length && /^TopicSpec\{core:/.test(d) && noDet.length===0, ok+"/"+steps().length+" ok"+(noDet.length?" · missing detail: "+noDet:"")];'
  check B3 "seeds and expand say what was found (landmarks matched, pool size)" '
    const s = norm(stepOf("seeds").innerText), e = norm(stepOf("expand").innerText);
    return [/4 of 4 landmarks matched/.test(s) && /✓ Fast R-CNN/.test(s) && /pool: \d+ papers, \d+ citation edges/.test(e), (s.match(/\d of \d landmarks matched/)||[""])[0]+" · "+(e.match(/pool:[^\n]*/)||[""])[0]];'
  check B4 "the header names the model and source; Review draft path + nothing downloaded yet" '
    const h = norm(q("[aria-label=\"Build log\"] header, [aria-label=\"Build log\"] > div")?.innerText);
    const t = norm(q("[aria-label=\"Build log\"]").innerText);
    return [/done · Fake planner · planner · OpenAlex/.test(t) && qa("button").some(b=>norm(b.innerText)==="Review draft path") && /Nothing is downloaded until you finalise/.test(t), (t.match(/done · [^\n]*?OpenAlex/)||[""])[0]];'
  shot B4-build-log
  n=$(sql "select count(*) from jobs where kind='paper_fetch'")
  shcheck B5 "a draft queues no downloads" $([ "$n" = 0 ] && echo 1 || echo 0) "$n paper_fetch jobs"
  btn "Review draft path"; sleep 2
  check B6 "Review draft path opens the path page as a draft" 'await waitFor(()=>nodes().length); const p = await P(); return [/^\/paths\/path-/.test(location.pathname) && p.status==="draft" && nodes().length===p.nodes.length, location.pathname+" · "+p.status+" · "+nodes().length+" nodes"];'
  ;;

F)  # a failed step says why; Retry reuses what the model already did
  buildTopic "flaky R-CNN detection"
  check F1 "the failing step is marked, and the reason is a sentence" '
    const s = stepOf("pedagogy"); const t = norm(q("[aria-label=\"Build log\"]").innerText);
    return [s?.dataset.status==="error" && /dropped the connection/.test(t) && qa("button").some(b=>norm(b.innerText)==="Retry"), "pedagogy="+s?.dataset.status+" · "+(t.match(/RuntimeError[^.]*|dropped[^.]*/)||[""])[0]];'
  check F2 "steps before the failure stay done; the failing step is pedagogy; nothing after it ran" '
    const all = steps().map(s=>[s.dataset.step, s.dataset.status]); const i = all.findIndex(([,st])=>st==="error");
    const before = all.slice(0, i).every(([,st])=>st==="ok"), after = all.slice(i+1).every(([,st])=>st!=="ok");
    return [i>0 && all[i][0]==="pedagogy" && before && after, all.map(x=>x.join(":")).join(" ")];'
  shot F2-failed
  P_FAIL=$(pathId failed)
  before=$(sql "select group_concat(agent||'='||n) from (select agent, count(*) n from agent_runs where agent in ('path_intent','path_concepts') group by agent order by agent)")
  btn "Retry"
  waitJs 40 "stepOf('done')?.dataset.status==='ok'" || echo "  (retry didn't finish)"
  after=$(sql "select group_concat(agent||'='||n) from (select agent, count(*) n from agent_runs where agent in ('path_intent','path_concepts') group by agent order by agent)")
  st=$(sql "select status from paths where id='$P_FAIL'")
  shcheck F3 "Retry finishes the build without asking the model again for topic or concepts" $([ "$before" = "$after" ] && [ "$st" = draft ] && echo 1 || echo 0) "intent/concepts runs before: $before · after: $after · status $st"
  shot F3-retried
  ;;

V)  # the four views of the draft from B
  P_ID=$(sql "select id from paths where title like 'R-CNN and how%' order by created_at limit 1")
  go "/paths/$P_ID"; sleep 2
  check V1 "Path view: one node per paper, one band per stage, spine solid and branches dashed" '
    const p = await P(); const bands = qa(".graph-box .stage-band").length;
    const solid = qa(".graph-box path.gedge.spine:not([stroke-dasharray])").length, dashed = qa(".graph-box path.gedge[stroke-dasharray]").length;
    const spineE = p.edges.filter(e=>e.kind==="spine").length;
    return [nodes().length===p.nodes.length && bands===p.stages.length && solid===spineE && dashed===p.edges.length-spineE && dashed>0, nodes().length+" nodes, "+bands+" bands, "+solid+" spine + "+dashed+" branch edges"];'
  check V2 "…the spine reads left to right in path order" '
    const p = await P(); const xs = p.nodes.filter(n=>n.spine).sort((a,b)=>a.order-b.order).map(n=>q("g[data-node=\""+n.id+"\"] rect").getBBox().x);
    return [xs.every((x,i)=>i===0||x>xs[i-1]), xs.map(Math.round).join(" < ")];'
  shot V2-path-view
  seg View "Citation graph"
  check V3 "Citation graph: a year axis and node size growing with citations" '
    const p = await P(); const ticks = qa(".graph-box text.axis-t").map(t=>+t.textContent).filter(Boolean);
    const r = p.nodes.map(n=>[n.citations, +q("g[data-node=\""+n.id+"\"] circle").getAttribute("r")]).sort((a,b)=>a[0]-b[0]);
    const mono = r.every((x,i)=>i===0||x[1]>=r[i-1][1]);
    return [nodes().length===p.nodes.length && ticks.length>=3 && mono, ticks.length+" year ticks ("+ticks[0]+"–"+ticks.at(-1)+"), radius rises with citations: "+mono];'
  shot V3-citation-graph
  seg View "Concept map"
  check V4 "Concept map: every concept, prerequisite arrows, all \"not yet seen\"" '
    const p = await P(); const c = qa(".graph-box g.cnode").length, a = qa(".graph-box line[marker-end]").length;
    return [c===p.concepts.length && c>0 && a===p.concept_edges.length && /not yet seen/.test(q(".graph-box").textContent), c+" concepts, "+a+" arrows"];'
  shot V4-concept-map
  seg View "List"
  check V5 "List: a row per paper in reading order" 'const p = await P(); const rows = qa("table tbody tr").map(r=>norm(r.cells[1].innerText)); return [rows.length===p.nodes.length && rows[0].startsWith(p.nodes[0].title.slice(0,20)), rows.length+" rows; first: "+rows[0].slice(0,50)];'
  shot V5-list
  seg View "Path"
  ;;

D)  # the detail card
  P_ID=$(sql "select id from paths where title like 'R-CNN and how%' order by created_at limit 1")
  go "/paths/$P_ID"; sleep 2
  clickNode "^Fast R-CNN$"
  check D1 "clicking a node opens its card: stage · spine, title, why / focus, source" '
    const t = norm(detail()?.innerText);
    return [dtitle()==="Fast R-CNN" && /Stage \d · (SPINE|spine)/i.test(t) && /Why read this/i.test(t) && /Focus:/.test(t) && /doi:10\.5555\/dev\./.test(t), t.slice(0,140)];'
  check D2 "score breakdown: five rows with their weights, total = Σ score × weight" '
    const p = await P(); const n = p.nodes.find(x=>x.title==="Fast R-CNN");
    const rows = qa("[aria-label=\"Paper details\"] .score-row").map(r=>norm(r.innerText));
    const tot = Object.entries(p.weights).reduce((s,[k,w])=>s+(n.scores[k]||0)*w,0).toFixed(2);
    return [rows.length===5 && rows.every(r=>/×\d\.\d\d/.test(r)) && norm(detail().innerText).includes(tot), rows.join(" | ").slice(0,160)+" · total "+tot];'
  check D3 "influence shows n/a on OpenAlex (no counts there)" 'const r = qa("[aria-label=\"Paper details\"] .score-row").find(r=>/Influence/.test(r.innerText)); return [/n\/a/.test(r?.innerText)&&/×0\.00/.test(r?.innerText), norm(r?.innerText)];'
  shot D3-detail
  $AB focus "g[data-node]" >/dev/null 2>&1; $AB press Tab >/dev/null; $AB press Tab >/dev/null; $AB press Enter >/dev/null; sleep 0.8
  check D4 "keyboard: Tab to a node and Enter selects it" 'const a = document.activeElement; return [a?.matches("g.gnode") && a.getAttribute("aria-pressed")==="true" && dtitle()===a.querySelector("title").textContent, "focused: "+a?.getAttribute("aria-label")?.slice(0,60)+" · card: "+dtitle().slice(0,40)];'
  clickNode "^Fast R-CNN$"
  js 'qa("[aria-label=\"Paper details\"] button.chip")[0].click(); return 1;' >/dev/null; sleep 1.5
  check D5 "a concept chip opens the concept card: description, papers, mastery not yet seen" '
    const d = qa("[role=dialog]").find(x=>/Introduced by|Used by/i.test(x.innerText)); const t = norm(d?.innerText);
    return [!!d && /not yet seen/i.test(t) && /Introduced by|Used by/i.test(t) && /On your paths/i.test(t), t.slice(0,140)];'
  shot D5-concept-card
  $AB press Escape >/dev/null; sleep 0.5
  check D6 "on a draft, Read/Quiz/Implement are all off until the path is finalised" '
    const b = (n)=>btnIn(detail(),n); const st = (await P()).status;
    return [st==="draft" && ["Read","Quiz","Implement"].every(n=>b(n)?.disabled), "status "+st+" · disabled: "+["Read","Quiz","Implement"].filter(n=>b(n)?.disabled)];'
  ;;

E)  # draft edits: remove, add back, move, implementability, add by DOI, regenerate
  P_ID=$(sql "select id from paths where title like 'R-CNN and how%' order by created_at limit 1")
  go "/paths/$P_ID"; sleep 2
  BR=$(js 'const n=(await P()).nodes.find(n=>!n.spine && !n.anchor); return n?n.title:"";')
  echo "  branch paper: $BR"
  N0=$(js 'return (await P()).nodes.length;')
  clickNode "^${BR:0:30}"
  js 'btnIn(detail(),"Remove from path").click(); return 1;' >/dev/null; sleep 2
  check E1 "Remove: the paper leaves the graph and is listed under Why weren't these included?" "
    const p = await P(); const gone = !p.nodes.some(n=>n.title.startsWith('${BR:0:30}'));
    q('details summary')?.click();
    const w = await waitFor(()=>q('details')?.open && qa('details li').find(li=>li.innerText.startsWith('${BR:0:30}')), 3000);
    return [gone && nodes().length===$N0-1 && !!w, 'nodes '+nodes().length+'; why-not reason: '+norm(w?.querySelector('.text-xs')?.innerText).slice(0,80)];"
  check E2 "every why-not entry has a reason sentence" 'const w = (await P()).why_not; const r = qa("details li .text-xs").map(x=>norm(x.innerText));
    // each entry shows the reason the server stored for that paper, in the same order; reasons are per paper, not one boilerplate line
    const same = w.length>0 && r.length===w.length && w.every((x,i)=>!!norm(x.reason) && norm(x.reason)===r[i]);
    return [same && new Set(w.map(x=>x.reason)).size>1, w.length+" api / "+r.length+" shown; e.g. "+r[1]?.slice(0,90)];'
  shot E2-why-not
  js "btnIn(qa('details li').find(li=>li.innerText.startsWith('${BR:0:30}')),'Add as branch').click(); return 1;" >/dev/null; sleep 2
  check E3 "Add as branch puts it back on the path" "const p = await P(); return [p.nodes.some(n=>n.title.startsWith('${BR:0:30}')) && nodes().length===$N0, nodes().length+' nodes'];"
  # move: try side papers, latest first, through the stage select, until one move is allowed
  ok_mv=""; bad_mv=""
  for t in "${(@f)$(js 'return (await P()).nodes.filter(n=>!n.spine).sort((a,b)=>b.order-a.order).map(n=>n.title.slice(0,30)).join("\n");')}"; do
    clickNode "^$t"
    for st in ${=$(js 'const s=q("#move-stage"); return s ? [...s.options].map(o=>o.value).filter(v=>v!==s.value).join(" ") : "";')}; do
      pick '#move-stage' "$st"; sleep 1.2
      cur=$(js "return (await P()).nodes.find(n=>n.title.startsWith('$t')).stage;")
      if [ "$cur" = "$st" ]; then ok_mv="“$t” → stage $(( st + 1 ))"; break 2; fi
      bad_mv="$(js 'return norm(q("[aria-label=\"Paper details\"] [role=alert]")?.innerText);')"
    done
  done
  PIN=$(sql "select count(*) from path_nodes where path_id='$P_ID' and json_extract(focus_json,'$.stage') is not null")
  shcheck E4 "Move to stage: a move the order allows is applied (and pinned)" $([ -n "$ok_mv" ] && [ "$PIN" -ge 1 ] && echo 1 || echo 0) "${ok_mv:-no move allowed} · pinned nodes: $PIN${bad_mv:+ · a refusal on the way: ${bad_mv:0:110}}"
  # a move the DAG forbids: a branch paper moved before a paper it builds on
  RF=$(js "const p=await P(); const pos=Object.fromEntries(p.nodes.map(n=>[n.id,n])); for (const n of p.nodes.filter(n=>!n.spine)) { const r = await api('/paths/'+pid()+'/nodes/'+n.id,{method:'PATCH',json:{stage:0}}); if (r.status>=400) return r.status+' '+(r.body.detail||''); } return 'none refused';")
  shcheck E5 "a move the DAG forbids is refused with the reason" $([[ "$RF" == 4* ]] && echo 1 || echo 0) "$RF"
  go "/paths/$P_ID"; sleep 1.5
  clickNode "^Fast R-CNN$"
  $AB find role button click --name "Change implementability" >/dev/null 2>&1; sleep 0.6
  js 'qa("[role=menuitem]").find(b=>/Theory only/.test(b.innerText)).click(); return 1;' >/dev/null; sleep 1.5
  check E6 "Change implementability" 'const p = await P(); const n = p.nodes.find(x=>x.title==="Fast R-CNN"); return [n.impl==="theory" && n.impl_override && /Theory only/.test(detail().innerText), "impl="+n.impl+" override="+n.impl_override];'
  # add by DOI: a world paper that isn't on the path
  # two off-path pool papers: one to find by search, one to add by its DOI
  NOT_ON=$(js 'const p=await P(); return p.why_not[0]?.title||"";')
  DOI=$(sql "select doi from papers where id=$(js 'const p=await P(); return p.why_not.at(-1)?.paper_id||0;')")
  btn "Add paper"; sleep 0.8
  fill 'input[aria-label="Search titles…"], #add-q' "${NOT_ON:0:12}"; sleep 1.2
  check E7 "Add paper drawer: search finds pool candidates with their reason" "const li = qa('ul[aria-label=\"Papers you can add\"] li'); return [li.length>0 && /candidate ·/.test(li[0].innerText), li.length+' hits; '+norm(li[0]?.innerText).slice(0,90)];"
  shot E7-add-drawer
  N1=$(js 'return (await P()).nodes.length;')
  fill '#add-ident' "$DOI"; js 'btnIn(q("[role=dialog]"),"Add").click(); return 1;' >/dev/null; sleep 2.5
  check E8 "…or by DOI ($DOI): resolved, placed, drawer closes" "const p = await P(); const e = norm(q('[role=dialog] [role=alert]')?.innerText); return [p.nodes.length===$N1+1 || /already on this path/i.test(e), p.nodes.length+' nodes'+(e?' · '+e:'')];"
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  # regenerate the last stage
  LAST=$(js 'return (await P()).stages.length-1;')
  CNT=$(js "return (await P()).nodes.filter(n=>n.stage===$LAST).length;")
  pick 'select[aria-label="Stage to regenerate"]' "$LAST"
  btn "Regenerate stage $(( LAST + 1 )) with more depth"
  waitJs 40 "(await P()).nodes.filter(n=>n.stage===$LAST).length>$CNT" || echo "  (regenerate didn't add)"
  check E9 "Regenerate stage n adds 2–3 papers to that stage, each with a note" "const p = await P(); const s = p.nodes.filter(n=>n.stage===$LAST); const add = s.length-$CNT; return [add>=2 && add<=3 && s.every(n=>n.why), 'stage '+($LAST+1)+': $CNT → '+s.length+' papers'];"
  check E9 "the draft bar says the regeneration finished and names the papers it added" 'const el = await waitFor(()=>{ const e=q("[data-testid=regen-status]"); return e && e.dataset.status==="succeeded" && e; }, 15000);
    const t = el ? norm(el.innerText) : ""; return [!!el && /Stage \d+ regenerated · added /.test(t) && t.split(",").length>=2, t.slice(0,120) || "no status line"];'
  shot E9-regenerated
  ;;

X)  # finalise
  P_ID=$(sql "select id from paths where title like 'R-CNN and how%' order by created_at limit 1")
  go "/paths/$P_ID"; sleep 2
  btn "Finalise path"; sleep 2.5
  check X1 "Finalise: the path is active, stage-1 papers are available, later ones locked" '
    const p = await P(); const s0 = p.nodes.filter(n=>n.stage===0), rest = p.nodes.filter(n=>n.stage>0);
    return [p.status==="active" && s0.every(n=>n.status==="available") && rest.every(n=>n.status==="locked") && !/Draft\./.test(document.body.innerText), p.status+": "+s0.length+" available, "+rest.length+" locked"];'
  n=$(sql "select count(*) from jobs where kind='paper_fetch'")
  s0=$(js 'const p=await P(); return p.nodes.filter(n=>n.stage===0 && !n.in_library).length;')
  shcheck X2 "…and queues a download for each stage-1 paper not in the library" $([ "$n" -ge 1 ] && [ "$n" -le "$s0" ] && echo 1 || echo 0) "$n paper_fetch jobs for $s0 stage-1 papers (the synthetic world has no PDFs, so they fail after)"
  shot X2-finalised
  LOCK=$(js 'const n=(await P()).nodes.find(n=>n.status==="locked"); return n.title;')
  clickNode "^${LOCK:0:25}"
  check X3 "a locked paper names the earlier spine paper whose quiz unlocks it" '
    const t = norm(detail().innerText); const p = await P();
    const own = norm(detail().querySelector("h2,h3")?.innerText);
    const earlier = p.nodes.filter(n=>n.spine && norm(n.title)!==own).map(n=>norm(n.title)).filter(x=>t.includes(x));
    return [/locked/i.test(t) && earlier.length>0, (t.match(/Unlocks when[^.]*/)||[""])[0]];'
  check X4 "draft-only controls are gone (Remove, Add paper, Regenerate)" 'return [!btnIn(detail(),"Remove from path") && !qa("button").some(b=>/Add paper|Regenerate stage|Finalise/.test(b.innerText)), "ok"];'
  ;;

C)  # a concept chip in an Ask answer opens the concept card
  TOK=$(tokcurl)
  curl -s -H "x-paperpath-token: $TOK" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/import >/dev/null
  for i in $(seq 1 30); do [ "$(sql "select count(*) from paper_files where parse_status='parsed'")" -ge 1 ] && break; sleep 2; done
  CN=$(sql "select name from concepts order by id limit 1")
  PAPER=$(sql "select paper_id from paper_files order by rowid desc limit 1")
  go "/read/$PAPER"; sleep 3
  $AB find role button click --name "Threads" >/dev/null 2>&1; sleep 0.8
  fill 'textarea[aria-label=Question]' "What is the concept: $CN?"; $AB press Enter >/dev/null
  waitJs 30 "q('[data-ref-kind=concept]')" || echo "  (no concept chip)"
  check C1 "the answer carries a concept chip ($CN), now clickable" 'const c = q("[data-ref-kind=concept]"); return [c?.tagName==="BUTTON", norm(c?.innerText)+" <"+c?.tagName+">"];'
  js 'q("[data-ref-kind=concept]").click(); return 1;' >/dev/null; sleep 1.5
  check C2 "…clicking it opens the concept card" "const d = qa('[role=dialog]').find(x=>/not yet seen/.test(x.innerText)); return [!!d && norm(d.innerText).toLowerCase().includes('${CN:l}'), norm(d?.innerText).slice(0,100)];"
  shot C2-ask-concept
  $AB press Escape >/dev/null
  ;;

P)  # the paths list
  go /paths; sleep 1.5
  check P1 "cards with status, mini spine and counts; filter counts add up" '
    const cards = qa("[data-path]"); const seg = norm(q("[aria-label=\"Filter paths\"]")?.innerText);
    const spines = qa("[data-path] .mini-spine").length;
    return [cards.length===2 && spines===2 && /All · 2/.test(seg) && /Active · 1/.test(seg) && /Draft · 1/.test(seg), cards.length+" cards, "+spines+" mini spines · "+seg];'
  check P2 "the active path’s spine shows stage-1 papers as open" 'const a = qa("[data-path]").find(c=>/active/.test(c.innerText)); return [a?.querySelectorAll(".mini-spine b.open").length>=1, (a?.querySelectorAll(".mini-spine b.open").length)+" open of "+a?.querySelectorAll(".mini-spine b").length];'
  shot P2-paths
  js 'btnIn(qa("[data-path]").find(c=>/flaky/i.test(c.innerText)),"Archive").click(); return 1;' >/dev/null; sleep 1.5
  seg "Filter paths" Archived
  check P3 "Archive moves it to Archived" 'const c = qa("[data-path]"); return [c.length===1 && /flaky/i.test(c[0].innerText) && /archived/.test(c[0].innerText), c.length+" archived: "+norm(c[0]?.innerText).slice(0,50)];'
  js 'btnIn(q("[data-path]"),"Restore").click(); return 1;' >/dev/null; sleep 1.5
  seg "Filter paths" All
  js 'btnIn(qa("[data-path]").find(c=>/flaky/i.test(c.innerText)),"Delete").click(); return 1;' >/dev/null; sleep 0.6
  check P4 "Delete asks inline first" 'const c = qa("[data-path]").find(c=>/flaky/i.test(c.innerText)); return [/Papers stay in your library/.test(c?.innerText) && !!btnIn(c,"Keep"), norm(c?.innerText).slice(-80)];'
  js 'btnIn(qa("[data-path]").find(c=>/flaky/i.test(c.innerText)),"Delete").click(); return 1;' >/dev/null; sleep 1.5
  check P5 "…then deletes" 'return [qa("[data-path]").length===1 && !qa("[data-path]").some(c=>/flaky/i.test(c.innerText)), qa("[data-path]").length+" left"];'
  ;;

L)  # layout at phone and laptop widths
  P_ID=$(sql "select id from paths where title like 'R-CNN and how%' order by created_at limit 1")
  for w in 390 1280; do
    h=$([ $w = 390 ] && echo 844 || echo 800)
    $AB set viewport $w $h >/dev/null; sleep 0.5
    for pg in /paths/new /paths "/paths/$P_ID"; do
      go "$pg"; sleep 1.5
      check L$w "${w}px $pg: no sideways page scroll (graphs scroll inside their box)" 'return [document.scrollingElement.scrollWidth<=innerWidth+1, "page "+document.scrollingElement.scrollWidth+"/"+innerWidth+"px"];'
    done
    shot L$w-path
  done
  $AB set viewport 1400 900 >/dev/null
  ;;

O)  # live: the OpenAlex route with Claude Code routed to path_builder (own server; a handful of calls)
  if ! command -v claude >/dev/null 2>&1; then shcheck O1 "live build on OpenAlex with Claude Code" 0 "skipped: claude CLI not available"; exit 0; fi
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  apiSh POST /providers '{"kind":"claude_code","model":"haiku","name":"Claude Code"}' >/dev/null
  CC=$(apiSh GET /providers | python3 -c "import json,sys; print(next(p['id'] for p in json.load(sys.stdin) if p['name']=='Claude Code'))")
  apiSh PUT /routing "{\"path_builder\": \"$CC\"}" >/dev/null
  go /paths/new; sleep 1.5
  check O1 "routed to Claude Code (not the default): the form shows it with the subscription pill" 'const t = norm(q("form[aria-label=\"New path\"]").innerText); const d = (await api("/providers")).body.find(p=>p.is_default); return [/runs on Claude Code/.test(t) && /subscription/i.test(t) && d?.name!=="Claude Code", (t.match(/Path builder runs on[^·]*/)||[""])[0]+" · default: "+d?.name];'
  fill '#topic-in' "R-CNN"
  seg Depth "Quick"
  btn "Build path"
  waitJs 400 "/done|failed/.test(norm(q('[aria-label=\"Build log\"]')?.innerText.split('\n')[1]||''))" || echo "  (live build still running)"
  check O2 "live build on OpenAlex with Claude Code finishes a draft" 'const t = norm(q("[aria-label=\"Build log\"]").innerText); return [steps().filter(s=>s.dataset.status==="ok").length===10 && /OpenAlex/.test(t), (t.split(" 1.")[0]).slice(0,90)+" · "+steps().filter(s=>s.dataset.status==="ok").length+"/10 ok"];'
  shot O2-live-log
  btn "Review draft path"; sleep 2.5
  check O3 "…the draft has a spine of landmarks, stages named by the model, notes on every paper" '
    const p = await P(); const sp = p.nodes.filter(n=>n.spine).map(n=>n.title);
    return [sp.length>=3 && p.stages.every(s=>s.title && !/^Stage \d+$/.test(s.title)) && p.nodes.every(n=>n.why.length>20) && sp.some(t=>/R-CNN|Rich feature/i.test(t)), p.stages.map(s=>s.title).join(" / ")+" · spine: "+sp.map(t=>t.slice(0,22)).join(" → ")];'
  shot O3-live-path
  ;;

Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors$( [ "$n" != 0 ] && $AB errors 2>&1 | head -3 | tr '\n' ' ')"
  ;;
esac
