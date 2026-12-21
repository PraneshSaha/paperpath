#!/bin/zsh
# M11-2 acceptance scenarios (docs/phases/M11.md §11.4, §11.5), driven through a real, headed browser.
# Usage: m11.sh <section>   S B F J X P R A
#   S setup · B the Board: tick two questions → Test in an experiment → Questions under test
#   F findings on the experiment: one question, then both (one finding each); answered moves stage
#   J the Journal view's Findings filter · X an existing experiment: add a question, stop testing it
#   P the shared paper filter · R the reader's Questions tab shows the verdict · A alignment (1280 and 390 px)
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR (the scratch server's data folder), PDFS.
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
const setSel=(el,v)=>{el.value=v; el.dispatchEvent(new Event('change',{bubbles:true}));};
const bcard=(re)=>qa('[data-testid=board-card]').find(x=>re.test(x.innerText));
const bcol=(id)=>qa('[data-testid=column-'+id+'] [data-testid=board-card]');
const items=async()=>(await api('/research-items')).body.items;"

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
GP() { sql "select paper_id from paper_files limit 1"; }

case $SEC in
S)  # a path, an imported paper, two questions about that paper and an experiment idea
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  A=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jid)
  waitPath $A; apiSh POST /paths/$A/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/import >/dev/null
  for i in $(seq 1 30); do [ -n "$(GP)" ] && break; sleep 1; done
  P=$(GP)
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"Does a 4x4 pooling grid keep small-object recall?\",\"path_id\":\"$A\",\"paper_ids\":[$P]}" >/dev/null
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"Is the speed gain from pooling or from the smaller head?\",\"path_id\":\"$A\",\"paper_ids\":[$P]}" >/dev/null
  apiSh POST /research-items "{\"kind\":\"experiment\",\"text\":\"Try a 3x3 grid on small objects only\",\"path_id\":\"$A\"}" >/dev/null
  n=$(sql "select count(*) from research_items")
  shcheck S1 "setup: an active path, an imported paper, two questions about it and an experiment idea" $([ "$n" = 3 ] && [ -n "$P" ] && echo 1 || echo 0) "A=$A paper=$P"
  ;;

B)  # tick two → Test in an experiment → a new experiment testing both
  go /research; sleep 2
  check B1 "the Board opens by default with four columns; all three items are Open, none selected" '
    await waitFor(()=>bcol("open").length===3); const h=qa("[data-testid=board] h3").map(x=>norm(x.innerText));
    return [h.length===4 && /^open/i.test(h[0]) && /^testing/i.test(h[1]) && /^answered/i.test(h[2]) && /^dropped/i.test(h[3]) && !q("[data-testid=selection-bar]"), h.join(" | ")];'
  js 'bcard(/4x4 pooling grid/).querySelector("input[type=checkbox]").click(); bcard(/speed gain/).querySelector("input[type=checkbox]").click(); return 1;' >/dev/null; sleep 0.6
  check B2 "ticking two shows the selection bar: 2 selected, Test in an experiment" '
    return [/2 selected/.test(txt("[data-testid=selection-bar]")) && !!q("[data-testid=test-selected]"), txt("[data-testid=selection-bar]")];'
  shot B2-selected
  click '[data-testid=test-selected]'; sleep 2
  check B3 "the drawer lists both questions to test; the title is prefilled; their paper is ticked" '
    await waitFor(()=>q("[data-testid=test-questions]")); const li=qa("[aria-label=\"Questions to test\"] li").map(x=>norm(x.innerText));
    return [li.length===2 && /Test in an experiment/.test(txt("[role=dialog] h2")) && q("#exp-title").value.length>0 && qa("[data-testid=start-experiment] input[type=checkbox]:checked").length===1, li.join(" | ").slice(0,120)];'
  shot B3-test-drawer
  fill '#exp-title' 'Pooling grid size'
  click '[data-testid=create-experiment]'; sleep 0.8
  made=$(js 'return toastTxt();')
  check B4 "Create opens the experiment; the toast says 2 questions are under test; both are listed there, stage testing" '
    await waitFor(()=>/\/journal\/exp-/.test(location.pathname) && qa("[data-testid=test-row]").length===2);
    const st=qa("[data-testid=test-row] [data-testid=item-stage]").map(x=>norm(x.innerText));
    return [/2 questions under test/.test('"'$made'"') && st.every(x=>x==="testing"), st.join(",")+" · "+'"'$made'"'];'
  shot B4-under-test
  go /research; sleep 2
  check B5 "back on the Board: both under Testing with the experiment named; the selection is cleared" '
    await waitFor(()=>bcol("testing").length===2); return [bcol("open").length===1 && bcol("testing").every(c=>/Tested in Pooling grid size/.test(norm(c.innerText))) && !q("[data-testid=selection-bar]"), bcol("testing").length+" testing"];'
  ;;

F)  # findings: one question (stays testing), then both at once (answers them)
  E=$(EXP); go "/journal/$E"; sleep 2.5
  js 'qa("[data-testid=test-row]").find(r=>/4x4/.test(r.innerText)).querySelector("[data-testid=row-record]").click(); return 1;' >/dev/null; sleep 1.2
  check F1 "Record finding on a row: the form is about that question; Save waits for a verdict and your words" '
    await waitFor(()=>q("[data-testid=finding-form]")); const f=q("[data-testid=finding-form]"); const boxes=qa("[data-testid=finding-form] [aria-label=Questions] input:checked");
    return [boxes.length===1 && q("[data-testid=save-finding]").disabled && /Pick a verdict/.test(f.innerText) && !!q("#finding-run"), boxes.length+" ticked · "+norm(f.innerText).slice(0,80)];'
  js 'btnByText("mixed", q("[data-testid=finding-form] [role=group]")).click(); return 1;' >/dev/null; sleep 0.3
  js 'setVal(q("#finding-body"), "Recall held on medium objects but dropped 3 points on small ones."); return 1;' >/dev/null; sleep 0.3
  click '[data-testid=save-finding]'; sleep 1.5
  check F2 "saved: the row shows the finding (mixed); the question is still testing" '
    await waitFor(()=>q("[data-testid=test-row] [data-testid=finding]")); const r=qa("[data-testid=test-row]").find(x=>/4x4/.test(x.innerText));
    return [/mixed/.test(txt("[data-testid=test-row] [data-testid=verdict]")) && /dropped 3 points/.test(r.innerText) && /testing/.test(r.querySelector("[data-testid=item-stage]").innerText) && /Finding saved/.test(toastTxt()), norm(r.innerText).slice(0,110)];'
  js 'btnByText("Record finding…", q("[data-testid=questions-under-test]")).click(); return 1;' >/dev/null; sleep 1.2
  check F3 "Record finding… from the card header offers both questions, both ticked" '
    await waitFor(()=>q("[data-testid=finding-form]")); return [qa("[data-testid=finding-form] [aria-label=Questions] input:checked").length===2, qa("[data-testid=finding-form] [aria-label=Questions] li").length+" listed"];'
  js 'btnByText("supported", q("[data-testid=finding-form] [role=group]")).click(); return 1;' >/dev/null; sleep 0.3
  js 'setVal(q("#finding-body"), "Over 3 seeds the 4x4 grid is within noise of 7x7 and the speed gain is from pooling."); return 1;' >/dev/null
  js 'q("[data-testid=finding-answers]").click(); return 1;' >/dev/null; sleep 0.3
  shot F3-form
  click '[data-testid=save-finding]'; sleep 1.5
  check F4 "one finding per ticked question; both now answered" '
    await waitFor(()=>qa("[data-testid=test-row] [data-testid=item-stage]").every(x=>/answered/.test(x.innerText)));
    const n=(await items()).filter(i=>i.kind==="question").map(i=>i.findings.length);
    return [/Finding saved for 2 questions/.test(toastTxt()) && ["1,2","2,1"].includes(n.join()), "findings per question "+n.join()];'
  shot F4-answered
  go /research; sleep 2
  check F5 "Board: both under Answered, showing the latest verdict, answers it" '
    await waitFor(()=>bcol("answered").length===2); return [bcol("answered").every(c=>/supported · answers it/.test(norm(c.innerText))) && bcol("testing").length===0, bcol("answered").length+" answered"];'
  js 'bcard(/4x4 pooling grid/).querySelector("[data-testid=board-open]").click(); return 1;' >/dev/null; sleep 1.2
  check F6 "opened, the question lists both findings; un-marking one moves it back to Testing" '
    await waitFor(()=>qa("[data-testid=bank-item] [data-testid=finding]").length===2);
    btnByText("Doesn", q("[data-testid=bank-item]")).click(); await waitFor(()=>bcol("testing").length===1);
    return [/testing/.test(txt("[data-testid=bank-item] [data-testid=item-stage]")), txt("[data-testid=bank-item] [data-testid=item-stage]")];'
  shot F6-item
  ;;

J)  # the Journal view: findings in the timeline, and the Findings filter
  go "/research?view=journal"; sleep 2
  js 'btnByText("Findings", q("[data-testid=journal-timeline] [role=group]")).click(); return 1;' >/dev/null; sleep 1.5
  check J1 "Findings shows only the three findings" '
    await waitFor(()=>qa("[data-testid=journal-timeline] [data-testid=journal-entry]").length>0); const k=qa("[data-testid=journal-timeline] [data-testid=journal-entry]").map(e=>e.dataset.kind);
    return [k.length===3 && k.every(x=>x==="finding"), k.join(",")];'
  shot J1-findings
  ;;

X)  # an existing experiment: add the idea from the Board, then stop testing it
  go /research; sleep 2
  js 'bcard(/3x3 grid/).querySelector("[data-testid=board-open]").click(); return 1;' >/dev/null; sleep 1.2
  click '[data-testid=bank-item] [data-testid=item-start]'; sleep 2
  js 'btnByText("Add to an existing one").click(); return 1;' >/dev/null; sleep 0.6
  check X1 "Test in an experiment offers an existing experiment" '
    return [q("#test-exp")?.selectedOptions[0]?.innerText==="Pooling grid size" && !!q("[data-testid=add-to-experiment]"), q("#test-exp")?.selectedOptions[0]?.innerText||"none"];'
  click '[data-testid=add-to-experiment]'; sleep 1.5
  check X2 "Add and open: the experiment now tests three questions" '
    await waitFor(()=>/\/journal\/exp-/.test(location.pathname) && qa("[data-testid=test-row]").length===3); return [/3x3/.test(txt("[data-testid=questions-under-test]")), qa("[data-testid=test-row]").length+" rows"];'
  js 'btnByText("Stop testing", qa("[data-testid=test-row]").find(r=>/3x3/.test(r.innerText))).click(); return 1;' >/dev/null; sleep 1.5
  check X3 "Stop testing takes it off; it goes back to Open on the Board" '
    await waitFor(()=>qa("[data-testid=test-row]").length===2); const i=(await items()).find(x=>/3x3/.test(x.text)); return [i.stage==="open" && i.experiments.length===0, i.stage];'
  ;;

P)  # the shared paper filter
  go /research; sleep 2
  js 'const s=q("select[aria-label=Paper]"); setSel(s, s.options[1].value); return 1;' >/dev/null; sleep 1.5
  check P1 "choosing the paper keeps only its two questions" '
    await waitFor(()=>qa("[data-testid=board-card]").length===2); return [!bcard(/3x3/), qa("[data-testid=board-card]").length+" shown"];'
  click '[data-testid=view-journal]'; sleep 1.5
  check P2 "the filter carries to the Journal view" 'return [q("select[aria-label=Paper]").value!=="", q("select[aria-label=Paper]").selectedOptions[0].innerText];'
  ;;

R)  # the reader's Questions tab shows each question's stage and latest verdict
  P=$(GP); go "/read/$P"; sleep 3
  js 'document.activeElement?.blur(); return 1;' >/dev/null; $AB press Q >/dev/null; sleep 1.2
  check R1 "the reader lists the paper's two questions with stage and verdict; each links to the Board" '
    await waitFor(()=>qa("[data-testid=reader-question]").length===2); const li=qa("[data-testid=reader-question]").map(x=>norm(x.innerText));
    return [li.some(x=>/answered/.test(x) && /supported/.test(x)) && li.some(x=>/testing/.test(x)) && qa("[data-testid=reader-question] a[href*=\"/research?item=\"]").length===2, li.join(" | ").slice(0,160)];'
  shot R1-reader
  ;;

A)  # alignment: no sideways scroll at 1280 and 390 px
  E=$(EXP)
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    for p in /research "/research?view=journal" "/research?view=discussions" "/journal/$E"; do
      go "$p"; sleep 2.5
      n=$(echo "$p" | tr '/?=' '___')
      check "A$w$n" "no horizontal scroll at ${w}px on $p, and nothing spills out of a card" 'await sleep(500);
        const spill=qa(".card").flatMap(c=>{const r=c.getBoundingClientRect(); return [...c.querySelectorAll("*")].filter(x=>{const b=x.getBoundingClientRect(); return b.width>0 && b.right>r.right+1 && getComputedStyle(x).position!=="fixed" && !x.closest(".overflow-auto,.overflow-x-auto,.cm-editor,[class*=overflow-hidden]");}).map(x=>x.tagName+"."+(x.className||"").toString().slice(0,30));});
        return [document.documentElement.scrollWidth<=innerWidth+1 && spill.length===0, document.documentElement.scrollWidth+"/"+innerWidth+(spill.length?" spill: "+spill.slice(0,3).join(", "):"")];'
      shot "A-$w$n"
    done
    go /research; sleep 2
    js 'bcard(/3x3/).querySelector("input[type=checkbox]").click(); return 1;' >/dev/null; sleep 0.6
    check "A$w-bar" "the selection bar fits at ${w}px" 'const b=q("[data-testid=selection-bar]").getBoundingClientRect(); return [b.left>=0 && b.right<=innerWidth+1, Math.round(b.left)+"…"+Math.round(b.right)];'
    shot "A-$w-bar"
  done
  $AB set viewport 1280 900 >/dev/null 2>&1
  ;;
esac
