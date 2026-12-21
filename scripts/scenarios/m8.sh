#!/bin/zsh
# M8 acceptance scenarios (docs/phases/M8.md), driven through a real, headed browser.
# Usage: m8.sh <section>   S Q E C T O A
#   S setup · Q question → path (drawer, read papers, Add back) · E the path page's Extend… entries
#   C combine paths · T carried quiz results and Retest · O open problem → Questions · A alignment
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR (the scratch server's data folder).
# Runs on the synthetic scholar and the fake model: nothing leaves this machine. Reading progress and quiz
# results are seeded straight into the scratch database (taking real quizzes is M4's scenario).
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
const btnByText=(t,root=document)=>[...root.querySelectorAll('button,a,[role=menuitem]')].find(b=>norm(b.innerText).startsWith(t));
const setVal=(el,v)=>{const P=el.tagName==='TEXTAREA'?HTMLTextAreaElement:HTMLInputElement; Object.getOwnPropertyDescriptor(P.prototype,'value').set.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};
const checked=(s)=>qa(s+' input[type=checkbox]').filter(x=>x.checked).length;"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
waitJs() { local i r; for i in $(seq 1 $(( $1 / 2 ))); do r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2; done; return 1; }
sql() { sqlite3 "$DB" "$1"; }
jid() { python3 -c "import sys,json;print(json.load(sys.stdin)['id'])"; }
waitPath() { local i st; for i in $(seq 1 60); do st=$(sql "select status from paths where id='$1'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done; }
A_() { sql "select id from paths where title like 'R-CNN%' and parent_path_id is null order by created_at limit 1"; }
B_() { sql "select id from paths where title like 'Region-based%' order by created_at limit 1"; }
QCHILD() { sql "select child_path_id from research_items where text like 'Why do region proposals%'"; }
CCHILD() { sql "select path_id from path_parents limit 1"; }

case $SEC in
S)  # two finalised topic paths; on the first: 3 papers read (one quiz failed), one primary, quiz results, a question
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  A=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jid)
  waitPath $A; apiSh POST /paths/$A/finalise >/dev/null
  B=$(apiSh POST /paths '{"kind":"topic","topic":"Region-based object detection","depth":"overview","branches":true,"frontier_months":24}' | jid)
  waitPath $B; apiSh POST /paths/$B/finalise >/dev/null
  T=$(sql "select title from paths where id='$A'")
  sql "update path_nodes set status='done' where id in (select id from path_nodes where path_id='$A' order by order_idx limit 2)"
  sql "update path_nodes set status='needs_review' where id = (select id from path_nodes where path_id='$A' order by order_idx limit 1 offset 2)"
  for o in 0 1; do sql "insert or replace into paper_quiz_best values ((select paper_id from path_nodes where path_id='$A' order by order_idx limit 1 offset $o), 0.8$o, datetime('now','-$o hours'), '$T')"; done
  sql "insert or replace into paper_quiz_best values ((select paper_id from path_nodes where path_id='$A' order by order_idx limit 1 offset 2), 0.62, datetime('now','-3 hours'), '$T')"
  KEEP=$(sql "select paper_id from path_nodes where path_id='$A' order by order_idx desc limit 1")
  apiSh PUT /paths/$A/primary/$KEEP '{"value":true}' >/dev/null
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"Why do region proposals stay the bottleneck once the features are shared?\",\"path_id\":\"$A\",\"paper_ids\":[$KEEP]}" >/dev/null
  apiSh POST /research-items "{\"kind\":\"experiment\",\"text\":\"Swap selective search for a learned proposal head and time both.\",\"path_id\":\"$A\"}" >/dev/null
  n=$(sql "select count(*) from paths where status='active'")
  shcheck S1 "setup: two active paths; 3 papers read on the first (one quiz below 70%), one primary, two questions" $([ "$n" = 2 ] && echo 1 || echo 0) "A=$A B=$B"
  ;;

Q)  # Questions → Extend path from this → the new path never repeats what you've read; Add back
  go /research; sleep 2
  check Q1 "both questions are Open on the board; opened, one offers Extend path from this and (since M11) Test in an experiment" '
    await waitFor(()=>qa("[data-testid=column-open] [data-testid=board-card]").length===2);
    qa("[data-testid=board-card]").find(x=>/region proposals/.test(x.innerText)).querySelector("[data-testid=board-open]").click();
    await waitFor(()=>q("[data-testid=bank-item] [data-testid=item-extend]")); const i=q("[data-testid=bank-item]");
    return [/region proposals/.test(i.innerText) && !btnByText("Extend path from this",i).disabled && !btnByText("Test in an experiment",i).disabled, norm(i.innerText).slice(0,90)];'
  click '[data-testid=bank-item] [data-testid=item-extend]'; sleep 2
  check Q2 "the drawer defaults to the question's path and lists the papers you've read, the linked one first; a failed quiz still counts" '
    await waitFor(()=>q("[data-testid=onward-known] li")); const sel=q("#onward-from"); const li=qa("[data-testid=onward-known] li").map(x=>norm(x.innerText));
    return [sel.value==="'"$(A_)"'" && li.length===4 && /linked to the question/.test(li[0]) && li.some(x=>/62%.*needs review/.test(x)) && checked("[data-testid=onward-known]")===4, li.length+" read · "+li[0].slice(0,60)];'
  shot Q2-drawer
  js 'const s=q("#onward-from"); s.value=""; s.dispatchEvent(new Event("change",{bubbles:true})); return "ok";' >/dev/null; sleep 1.5
  check Q3 "choosing None keeps only the question's own papers as read" '
    await waitFor(()=>qa("[data-testid=onward-known] li").length===1); return [/No parent path/.test(txt("[data-testid=extend-question]")), qa("[data-testid=onward-known] li").length+" read"];'
  js 'const s=q("#onward-from"); s.value="'"$(A_)"'"; s.dispatchEvent(new Event("change",{bubbles:true})); return "ok";' >/dev/null; sleep 1.5
  waitJs 10 'qa("[data-testid=onward-known] li").length===4' >/dev/null
  click '[data-testid=onward-build]'; sleep 0.8
  built_toast=$(js 'return toastTxt();')
  check Q4 "Build path opens the new path, building; the toast says the question is exploring" '
    await waitFor(()=>/\/paths\/path-/.test(location.pathname)); return [/exploring/.test('"'$built_toast'"') && location.pathname!=="/paths/'"$(A_)"'", location.pathname+" · "+'"'$built_toast'"'];'
  C=$(QCHILD); waitPath $C; go "/paths/$C"; sleep 3
  check Q5 "the draft shows where it came from and is built on the 4 read papers, none of which is on it" '
    await waitFor(()=>q("[data-testid=built-on] li")); const r=await api("/paths/'"$C"'"); const on=new Set(r.body.nodes.map(n=>n.paper_id));
    return [/Extended from .*toward your question/.test(txt("[data-testid=lineage]")) && /Built on 4 papers/.test(txt("[data-testid=built-on]")) && r.body.known.every(k=>!on.has(k.paper_id)) && qa("[data-testid=add-back]").length===4, txt("[data-testid=lineage]").slice(0,110)];'
  shot Q5-child
  js 'const li=qa("[data-testid=built-on] li").find(x=>/quiz 80%/.test(x.innerText)); li.querySelector("[data-testid=add-back]").click(); return "ok";' >/dev/null; sleep 2
  check Q6 "Add back puts a read paper on the draft; it leaves the Built-on list" '
    await waitFor(()=>qa("[data-testid=add-back]").length===3); return [/Added back/.test(toastTxt()) && /Built on 3 papers/.test(txt("[data-testid=built-on]")), txt("[data-testid=built-on] b")];'
  go /research; sleep 2
  check Q7 "the question is exploring, still under Open, and links to its path; the other is plain open" '
    await waitFor(()=>q("[data-testid=board-child]")); const c=q("[data-testid=board-child]").closest("[data-testid=board-card]"); const all=qa("[data-testid=column-open] [data-testid=board-card]");
    const r=(await api("/research-items")).body.items.find(x=>/region proposals/.test(x.text));
    return [c.dataset.stage==="exploring" && r.status==="open" && !!c.closest("[data-testid=column-open]") && all.filter(x=>x.dataset.stage==="open").length===1, norm(q("[data-testid=board-child]").innerText)];'
  shot Q7-questions
  ;;

E)  # the path page's Extend… menu: toward a question, combine
  go "/paths/$(A_)"; sleep 2
  click '[data-testid=extend]'; sleep 0.6
  check E1 "Extend… lists the two new entries under the M6 ones" '
    const m=qa("[role=menuitem]").map(x=>norm(x.innerText)); return [m.some(x=>/^Toward one of your questions/.test(x)) && m.some(x=>/^Combine with other paths/.test(x)) && !!q("[role=menu] hr"), m.join(" | ").slice(0,200)];'
  shot E1-menu
  js 'btnByText("Toward one of your questions").click(); return "ok";' >/dev/null; sleep 1.5
  check E2 "the picker lists this path's open question without a path yet (the extended one is gone)" '
    await waitFor(()=>q("[data-testid=toward-list]")); const t=txt("[data-testid=toward-list]"); return [/learned proposal head/.test(t) && !/stay the bottleneck/.test(t), t.slice(0,100)];'
  js 'btnByText("Choose",q("[data-testid=toward-list]")).click(); return "ok";' >/dev/null; sleep 2
  check E3 "Choose opens the same build drawer for that idea" '
    await waitFor(()=>q("[data-testid=extend-question]")); return [/learned proposal head/.test(txt("[data-testid=extend-question]")) && q("#onward-from").value==="'"$(A_)"'", txt("[role=dialog] h2")];'
  $AB press Escape >/dev/null 2>&1; sleep 0.8
  go "/paths/$(A_)"; sleep 2; click '[data-testid=extend]'; sleep 0.5
  js 'btnByText("Combine with other paths").click(); return "ok";' >/dev/null; sleep 2
  check E4 "Combine with other paths… opens New path on Combine with this path ticked" '
    await waitFor(()=>q("[data-testid=combine]")); const on=qa("[aria-label=\"Paths to combine\"] input:checked").length;
    return [location.pathname==="/paths/new" && on===1 && /Pick at least two/.test(txt("[data-testid=combine]")), location.search+" · "+on+" ticked"];'
  ;;

C)  # combine two paths
  go "/paths/new?combine=$(A_)"; sleep 2
  js 'const l=qa("[aria-label=\"Paths to combine\"] label").find(x=>/Region-based/.test(x.innerText)); l.querySelector("input").click(); return "ok";' >/dev/null; sleep 2
  check C1 "with two paths ticked: the unfinished primary paper is kept, the read papers are listed, a draft can't be ticked" '
    await waitFor(()=>q("[data-testid=combine-anchors] li")); const a=qa("[data-testid=combine-anchors] li").length; const k=qa("[data-testid=combine-known] li").length;
    const btn=btnByText("Build path"); return [a===1 && k===3 && btn.disabled, a+" kept · "+k+" read · Build disabled until a goal"];'
  js 'setVal(q("#combine-goal"),"Fast detectors end to end"); return "ok";' >/dev/null; sleep 0.6
  shot C1-combine
  js 'btnByText("Build path").click(); return "ok";' >/dev/null; sleep 3
  CC=$(CCHILD); waitPath $CC; sleep 2
  check C2 "Build path starts the combined build; the log ends with Review draft path" '
    await waitFor(()=>btnByText("Review draft path"),60000); return [true, "draft ready"];'
  go "/paths/$CC"; sleep 3
  check C3 "the combined draft: combined from both, built on the read papers, the kept paper on it and still primary" '
    await waitFor(()=>q("[data-testid=lineage]")); const r=await api("/paths/'"$CC"'"); const keep=r.body.nodes.find(n=>n.primary==="primary");
    return [/Combined from .*R-CNN.*Region-based/.test(txt("[data-testid=lineage]")) && /built from 2 combined paths/.test(txt("header")) && !!keep && /Built on 3 papers/.test(txt("[data-testid=built-on]")), txt("[data-testid=lineage]").slice(0,120)];'
  shot C3-combined
  go "/paths/$(A_)"; sleep 2
  check C4 "the parent links to the paths it was extended and combined into" '
    return [/Extensions:/.test(txt("[data-testid=lineage]")) && /Combined into/.test(txt("[data-testid=lineage]")), txt("[data-testid=lineage]").slice(0,140)];'
  ;;

T)  # carry-over: finalise the question's path; the added-back paper starts done, with Retest
  C=$(QCHILD)
  go "/paths/$C"; sleep 2
  js 'btnByText("Finalise path").click(); return "ok";' >/dev/null; sleep 3
  js 'btnByText("List").click(); return "ok";' >/dev/null; sleep 1
  check T1 "the added-back paper (quiz 80% on the first path) starts done, its row says where it was passed" '
    await waitFor(()=>q("table [data-testid=carried]")); const row=q("table [data-testid=carried]").closest("tr");
    return [/Passed on R-CNN.*80%/.test(txt("table [data-testid=carried]")) && /done/.test(row.innerText), norm(row.innerText).slice(0,140)];'
  js 'q("table [data-testid=carried]").closest("tr").click(); return "ok";' >/dev/null; sleep 1
  check T2 "its detail card shows the note and offers Retest (a lower score keeps the best)" '
    const d=q("[aria-label=\"Paper details\"]"); return [!!btnByText("Retest",d) && /lower keeps your best/.test(d.innerText) && !!d.querySelector("[data-testid=carried]"), d.querySelector("[data-testid=carried]").innerText];'
  shot T2-carried
  ;;

O)  # an open problem → Questions
  A=$(A_)
  sql "insert into open_problems values ('op-m8', '$A', 'Proposals still need a separate stage at inference.', '[]', '[]', 1, 0, 'Shared features help but the region step remains serial.', datetime('now'), NULL)"
  go "/paths/$A/open-problems"; sleep 2
  check O1 "a revealed problem offers Add to Research next to Build a path" '
    await waitFor(()=>q("[data-testid=op-to-bank]")); return [!!q("[data-testid=op-extend]"), norm(q("[data-testid=op-problem] .flex.flex-wrap.items-center")?.innerText ?? "").slice(0,80)];'
  click '[data-testid=op-to-bank]'; sleep 1.5
  check O2 "Add to Research puts it in the bank once (the button becomes a link)" '
    await waitFor(()=>q("[data-testid=op-in-bank]")); const r=await api("/research-items"); return [r.body.items.filter(i=>/separate stage at inference/.test(i.text)).length===1 && /Added to Research/.test(toastTxt()), txt("[data-testid=op-in-bank]")];'
  shot O2-problem
  ;;

A)  # alignment at desktop and phone width
  for w in 1280 390; do
    $AB set viewport $w 860 >/dev/null 2>&1; sleep 0.6
    for u in "/research" "/paths/$(QCHILD)" "/paths/$(CCHILD)" "/paths/new?combine=$(A_)" "/paths/$(A_)"; do
      go "$u"; sleep 2
      check A-$w-${u//[^a-z]/} "no horizontal page scroll at ${w}px on ${u%%\?*}" '
        return [document.documentElement.scrollWidth<=innerWidth+1, document.documentElement.scrollWidth+" ≤ "+innerWidth];'
      shot A-$w-${u//[^a-z]/}
    done
  done
  go /research; sleep 2
  js 'qa("[data-testid=board-card]").find(x=>x.dataset.stage==="open").querySelector("[data-testid=board-open]").click(); return "ok";' >/dev/null; sleep 1.2
  js 'q("[data-testid=bank-item] [data-testid=item-extend]").click(); return "ok";' >/dev/null; sleep 2
  check A-390-drawer "the build drawer fits a phone (full width, nothing cut off)" '
    const d=qa("[role=dialog]").pop().getBoundingClientRect(); return [d.width<=innerWidth+1 && document.documentElement.scrollWidth<=innerWidth+1, Math.round(d.width)+"px drawer"];'
  shot A-390-drawer
  $AB press Escape >/dev/null 2>&1
  $AB set viewport 1280 860 >/dev/null 2>&1
  go /research; sleep 2
  js 'qa("[data-testid=board-card]").find(x=>x.dataset.stage==="open").querySelector("[data-testid=board-open]").click(); return "ok";' >/dev/null; sleep 1.2
  check A-row "Extend path from this lines up with the other small buttons in the card's toolbar" '
    const b=q("[data-testid=item-extend]"); const o=btnByText("Test in an experiment",b.closest("[data-testid=bank-item]"));
    const r1=b.getBoundingClientRect(), r2=o.getBoundingClientRect(); return [Math.abs(r1.top-r2.top)<1 && Math.abs(r1.height-r2.height)<1, Math.round(r1.height)+"px both"];'
  ;;
esac
