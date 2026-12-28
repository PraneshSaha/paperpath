#!/bin/zsh
# M18 acceptance scenarios (docs/phases/M18.md §18.8): one paper table on the path page, and expanding a path from
# one paper toward a direction, driven through a real, headed browser on the synthetic scholar with the fake model.
# Usage: m18.sh <section>   up S T E D B L X A Z down     (W=1280 or 390: the viewport every section uses)
#   up/down  the scratch server (its own home, port and static build: never the live app)
#   S setup through the API: the fake provider; "R-CNN and fast object detection" built and finalised; Faster R-CNN
#     (A4) primary; an experiment on one paper and another paper finished with none; G2 done on a second path and
#     M1 finished in the library only (rows on the scratch database)
#   T one table: no per-paper rows in the card, its link opens the List view; the Experiments column
#   E entry points: node-expand on Faster R-CNN; Extend → From one paper… lists primary first; a pick opens the drawer
#   D the drawer: totals before suggestions (a delayed dev response), suggestions with counts, a pick fills the box,
#     the nothing and few callouts
#   B build "robotic grasping": steps ok, nodes exactly the expected G set, the lineage link back to the seed's node
#   L back on the parent: badge, chip and panel; a second direction; the same direction again refused
#   X refusals: Build path before the preview answers; no provider → Extend and node-expand disabled
#   A alignment and computed styles; no sideways page scroll
#   Z no page errors
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR, WORK, STATIC (a `make build-frontend-to OUT=` build), BASE.
# PAPERPATH_DEV_TOPICS_DELAY (seconds) in the environment of `up` delays the dev world's suggestions (D1).
set -u
HERE=${0:A:h}
ROOT=${HERE:h:h}
: ${BASE:=http://127.0.0.1:7928}
: ${W:=1280}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const tid=(t)=>q('[data-testid='+t+']');
const view=async(label)=>{await waitFor(()=>q('[aria-label=View] button')); qa('[aria-label=View] button').find(b=>norm(b.innerText)===label)?.click(); await sleep(300);};
const pressed=(label)=>qa('[aria-label=View] button').find(b=>norm(b.innerText)===label)?.getAttribute('aria-pressed')==='true';
const detailTitle=()=>txt('[aria-label=\"Paper details\"] .ptitle');
const setInput=(sel,v)=>{const t=q(sel); const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; s.call(t,v); t.dispatchEvent(new Event('input',{bubbles:true}));};"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() {
  case $DB in *"/.paperpath/"*) echo "  (sql: refusing the live database)" >&2; return 1;; esac
  sqlite3 "$DB" "$1"
}
jget() { python3 -c "import sys,json; d=json.load(sys.stdin); print(eval('d'+sys.argv[1]))" "$1"; }
P1() { sql "select id from paths where status='active' and input_kind='topic' and title!='Other reading' order by created_at limit 1"; }
OA() { sql "select id from papers where openalex_id='W9$1'"; }        # a dev-world paper's id
NODE() { sql "select id from path_nodes where path_id='$(P1)' and paper_id=$(OA $1) limit 1"; }
CHILD() { sql "select id from paths where parent_path_id='$(P1)' and extension_kind='expand' and json_extract(input_json,'$.direction')='$1' order by created_at desc limit 1"; }
NPATHS() { sql "select count(*) from paths"; }
now() { date -u +%Y-%m-%dT%H:%M:%S+00:00; }
# a dev-world paper row on the scratch database, made as a build would (title, OpenAlex id, DOI)
dev_paper() {
  local k=$1 r
  r=$(OA $k); [ -n "$r" ] && { echo $r; return; }
  (cd $ROOT && uv run python -c "
import sys
from paperpath.pathbuilder import devworld as d
k = sys.argv[1]
print((d.LINEAGE.get(k) or d.WORLD[k])[0].replace(\"'\", \"''\")); print(d.doi_of(k))" $k) > $WORK/dev_paper.txt
  local title=$(sed -n 1p $WORK/dev_paper.txt) doi=$(sed -n 2p $WORK/dev_paper.txt)
  sql "INSERT INTO papers(title, openalex_id, doi, created_at, updated_at) VALUES ('$title','W9$k','$doi','$(now)','$(now)')"
  OA $k
}
settled() {  # the preview answered and its callouts are drawn, so Build path stays where the click lands
  waitJs 12 'q("[data-testid=expand-found]") || q("[data-testid=expand-unchecked]")' || echo "  (no preview)"; sleep 0.5
}
expand_open() {  # select the paper (List view) and open the drawer from its details panel
  go "/paths/$(P1)"; sleep 2
  js 'await view("List"); return 1;' >/dev/null
  click "[data-testid=path-row-$(OA A4)] button"
  click "[data-testid=node-expand]"
  waitJs 10 'q("[data-testid=expand-drawer]")' || echo "  (no drawer)"
}

$AB set viewport $W 900 >/dev/null 2>&1

case $SEC in
up) server_up; echo "up: $BASE home=$HOMEDIR" ;;
down) server_down ;;

S)
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | jget "['id']")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  A4=$(OA A4)
  apiSh PUT /paths/$P/primary/$A4 '{"value":true}' >/dev/null
  # an experiment linked to one paper (not A4), and another paper finished with no experiment
  read X Y <<< "$(sql "select group_concat(paper_id,' ') from (select paper_id from path_nodes where path_id='$P' and paper_id!=$A4 order by order_idx limit 2)")"
  apiSh POST /experiments "{\"title\":\"Anchor sizes\",\"paper_ids\":[$X]}" >/dev/null
  sql "INSERT INTO reading_progress(paper_id, finished_at) VALUES ($Y,'$(now)') ON CONFLICT(paper_id) DO UPDATE SET finished_at=excluded.finished_at"
  # read elsewhere: G2 done on a second path, M1 finished in the library only
  G2=$(dev_paper G2) M1=$(dev_paper M1)
  sql "INSERT INTO paths(id, title, status, input_kind, created_at, updated_at) VALUES ('path-otherread','Other reading','active','topic','$(now)','$(now)');
       INSERT INTO path_nodes(id, path_id, paper_id, kind, stage_idx, order_idx, is_on_spine, is_anchor, status) VALUES ('pn-otherread-g2','path-otherread',$G2,'paper',0,0,1,0,'done');
       INSERT INTO reading_progress(paper_id, finished_at) VALUES ($M1,'$(now)')"
  echo "$X $Y" > $WORK/xy.txt
  ok=$([ "$(sql "select status from paths where id='$P'")" = active ] && [ -n "$A4" ] && [ -n "$(sql "select 1 from path_primary where path_id='$P' and paper_id=$A4 and is_primary=1")" ] && echo 1 || echo 0)
  shcheck S1 "setup: an active path with Faster R-CNN primary, an experiment, a finished paper, G2 and M1 read elsewhere" $ok "path $P · A4 $A4 · exp on $X · finished $Y · G2 $G2 · M1 $M1"
  ;;

T)
  read X Y < $WORK/xy.txt
  E=$(sql "select id from experiments where title='Anchor sizes'")
  go "/paths/$(P1)"; sleep 2
  check T1 "the Experiments card has counts but no per-paper rows" 'const c=await waitFor(()=>tid("path-experiments")); return [!!c && !c.querySelector("[data-testid^=xp-paper-]") && !!tid("xp-show-list"), txt("[data-testid=xp-counts]")];'
  click "[data-testid=xp-show-list]"
  check T2 "its link switches to the List view and scrolls the table into view" 'const t=await waitFor(()=>tid("paper-table")); await sleep(900); const r=t.getBoundingClientRect(); return [pressed("List") && r.top<innerHeight && r.bottom>0, "top "+Math.round(r.top)+" of "+innerHeight];'
  check T3 "the Experiments column: a chip, New experiment on the finished paper, none yet only on empty cells" '
    await waitFor(()=>tid("xp-chip-'"$E"'"),8000); const cells=qa("[data-testid^=xp-paper-]"); const empty=cells.filter(c=>/none yet/.test(norm(c.innerText)));
    const okEmpty=empty.every(c=>!c.querySelector("[data-testid^=xp-chip-],[data-testid^=xp-new-],[data-testid=expanded-chip]"));
    return [!!tid("xp-paper-'"$X"'").querySelector("[data-testid=xp-chip-'"$E"']") && !!tid("xp-new-'"$Y"'") && empty.length>0 && okEmpty, cells.length+" cells, "+empty.length+" none yet"];'
  shot T-table-$W
  click "[data-testid=xp-new-$Y]"
  check T4 "New experiment opens the drawer with that paper" 'const d=await waitFor(()=>q("[role=dialog]"),5000); const title=txt("[data-testid=path-row-'"$Y"'] .font-paper"); return [!!d && norm(d.innerText).includes(title.slice(0,20)), title.slice(0,40)];'
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  ;;

E)
  A4=$(OA A4)
  go "/paths/$(P1)"; sleep 2
  js 'await view("List"); return 1;' >/dev/null
  click "[data-testid=path-row-$A4] button"
  check E1 "Faster R-CNN's details panel has Expand from this paper…" 'const b=await waitFor(()=>tid("node-expand")); return [!!b && !b.disabled && /Faster R-CNN/.test(detailTitle()), detailTitle().slice(0,40)];'
  click "[data-testid=node-expand]"
  check E2 "it opens the expand drawer from that paper" 'const d=await waitFor(()=>tid("expand-drawer")); return [!!d && /Faster R-CNN/.test(norm(q("[role=dialog]").innerText)), norm(q("[role=dialog]")?.innerText).slice(0,80)];'
  shot E-drawer-$W
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  click "[data-testid=extend]"
  js 'const b=menuItem("From one paper"); b?.click(); return !!b;' >/dev/null; sleep 0.6
  check E3 "Extend → From one paper… lists the primary paper first" 'const l=await waitFor(()=>qa("[data-testid=extend-pick] button").length && qa("[data-testid=extend-pick] button")); return [!!l && l[0].dataset.testid==="pick-paper-'"$A4"'" && /primary/.test(norm(l[0].innerText)), l?l.slice(0,3).map(b=>b.dataset.testid).join(","):"none"];'
  shot E-picker-$W
  click "[data-testid=pick-paper-$A4]"
  check E4 "a pick selects the paper and opens the same drawer" 'const d=await waitFor(()=>tid("expand-drawer")); return [!!d && /Faster R-CNN/.test(detailTitle()), detailTitle().slice(0,40)];'
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  ;;

D)
  expand_open
  fill "[data-testid=expand-direction]" "robo"
  check D1 "the totals line shows while the suggestions are still loading, and typing works" '
    const t=await waitFor(()=>tid("expand-totals"),3000); const st=tid("expand-suggestions")?.dataset.state;
    return [!!t && st==="loading" && q("[data-testid=expand-direction]").value==="robo" && !tid("expand-build").disabled, st+" · "+txt("[data-testid=expand-totals]").slice(0,90)];'
  shot D-loading-$W
  check D2 "two or more suggested topics with counts" 'await waitFor(()=>tid("expand-suggestions")?.dataset.state==="ok",15000); const b=qa("[data-testid^=expand-topic-]"); return [b.length>=2 && b.every(x=>/\d+ citing papers/.test(norm(x.innerText))), b.map(x=>norm(x.innerText)).join(" | ").slice(0,140)];'
  click "[data-testid=expand-topic-T9201]"
  check D3 "a pick fills the box and is marked" 'return [q("[data-testid=expand-direction]").value===norm(tid("expand-topic-T9201").querySelector("span").innerText) && tid("expand-topic-T9201").getAttribute("aria-pressed")==="true", q("[data-testid=expand-direction]").value];'
  shot D-picked-$W
  fill "[data-testid=expand-direction]" "protein folding"
  check D4 "protein folding: the nothing callout, Build path disabled" 'const c=await waitFor(()=>tid("expand-nothing"),10000); return [!!c && tid("expand-build").disabled, txt("[data-testid=expand-found]")];'
  fill "[data-testid=expand-direction]" "lesion detection"
  check D5 "lesion detection: the few callout, Build path enabled" 'const c=await waitFor(()=>tid("expand-few"),10000); return [!!c && !tid("expand-build").disabled && !tid("expand-nothing"), txt("[data-testid=expand-found]")];'
  shot D-few-$W
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  ;;

B)
  expand_open
  fill "[data-testid=expand-direction]" "robotic grasping"
  settled
  click "[data-testid=expand-build]"
  waitJs 20 'location.pathname!=="/paths/'"$(P1)"'"' || echo "  (no navigation)"
  C=$(CHILD "robotic grasping")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$C'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  check B1 "the child: every build step reached ok, shown on its page" '
    const p=(await api("/paths/'"$C"'")).body; await waitFor(()=>tid("paper-table")||q("[aria-label=View]"),20000);
    return [location.pathname==="/paths/'"$C"'" && p.status==="draft" && p.steps.length>0 && p.steps.every(s=>s.status==="ok"), p.status+" · "+p.steps.map(s=>s.step+":"+s.status).join(" ")];'
  keys=$(sql "select group_concat(substr(p.openalex_id,3),',') from path_nodes n join papers p on p.id=n.paper_id where n.path_id='$C' order by 1")
  want="G1,G3,G4,G5,G7"
  got=$(echo $keys | tr ',' '\n' | sort | paste -sd, -)
  shcheck B2 "its papers are exactly the lineage's new matches (G7 in; G2, G6 and M1 out)" $([ "$got" = "$want" ] && echo 1 || echo 0) "$got"
  shot B-child-$W
  apiSh POST /paths/$C/finalise >/dev/null
  go "/paths/$C"; sleep 2
  check B3 "its lineage line links the seed to its node on the parent" 'const a=await waitFor(()=>tid("expanded-from-seed")); return [!!a && a.getAttribute("href").includes("node=") && /robotic grasping/.test(txt("[data-testid=expanded-from]")), txt("[data-testid=expanded-from]").slice(0,120)];'
  # a click on the link's first line: at 390 px the title wraps, and the centre of a wrapped inline link's box
  # can fall between its lines
  js 'const a=tid("expanded-from-seed"); a.scrollIntoView({block:"center"}); const r=a.getClientRects()[0]; const el=document.elementFromPoint(r.left+4,r.top+r.height/2); (el?.closest("a")||a).click(); return el?.closest("a")===a;' >/dev/null; sleep 1
  check B4 "the link opens the parent with Faster R-CNN selected" 'await waitFor(()=>location.pathname==="/paths/'"$(P1)"'" && detailTitle()); return [location.pathname==="/paths/'"$(P1)"'" && /Faster R-CNN/.test(detailTitle()), location.pathname+location.search+" · "+detailTitle().slice(0,40)];'
  ;;

L)
  A4=$(OA A4)
  check L1 "without a reload: the graph badge, and the panel lists the child" '
    await view("Path"); const b=await waitFor(()=>q("[data-testid=expand-badge]")); const panel=tid("detail-expanded");
    return [b?.dataset.count==="1" && !!panel && /robotic grasping/i.test(norm(panel.innerText)), "badge "+b?.dataset.count+" · "+norm(panel?.innerText).slice(0,80)];'
  check L2 "the paper table's chip says the same" 'await view("List"); const c=await waitFor(()=>q("[data-testid=xp-paper-'"$A4"'] [data-testid=expanded-chip]")); return [c?.dataset.count==="1", norm(c?.innerText)];'
  shot L-parent-$W
  expand_open
  fill "[data-testid=expand-direction]" "lesion detection"
  settled
  click "[data-testid=expand-build]"
  waitJs 20 'location.pathname!=="/paths/'"$(P1)"'" || q("[data-testid=expand-error]")'
  r=$(js 'return q("[data-testid=expand-error]") ? "refused" : "built";')
  if [ "$r" = refused ]; then
    shcheck L3 "a second direction (lesion detection): refused because every match is skipped" 1 "refused"
  else
    C2=$(CHILD "lesion detection")
    for i in $(seq 1 60); do st=$(sql "select status from paths where id='$C2'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
    go "/paths/$(P1)"; sleep 2
    check L3 "a second direction (lesion detection) gives → 2" 'await view("List"); const c=await waitFor(()=>q("[data-testid=xp-paper-'"$A4"'] [data-testid=expanded-chip]")?.dataset.count==="2" && q("[data-testid=xp-paper-'"$A4"'] [data-testid=expanded-chip]")); return [c?.dataset.count==="2", norm(c?.innerText)];'
  fi
  expand_open
  fill "[data-testid=expand-direction]" "Robotic  Grasping"
  click "[data-testid=expand-build]"
  check L4 "the same direction again: expand-error, the drawer stays open with the text" 'const e=await waitFor(()=>tid("expand-error"),10000); return [!!e && !!tid("expand-drawer") && q("[data-testid=expand-direction]").value.length>0, txt("[data-testid=expand-error]")];'
  shot L-duplicate-$W
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  ;;

X)
  n0=$(NPATHS)
  expand_open
  # typed and clicked in one go, so the preview can't have answered (a click after a separate fill races it)
  js 'setInput("[data-testid=expand-direction]","protein folding"); const b=tid("expand-build"); const on=!b.disabled; b.click(); return on;' >/dev/null
  check X1 "Build path before the preview answers: the POST is refused (expand-error)" 'const e=await waitFor(()=>tid("expand-error"),10000); return [!!e, txt("[data-testid=expand-error]")];'
  shcheck X2 "and no path row was made" $([ "$(NPATHS)" = "$n0" ] && echo 1 || echo 0) "$n0 → $(NPATHS)"
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  PV=$(apiSh GET /providers | python3 -c "import json,sys; print(next(p['id'] for p in json.load(sys.stdin) if p['name']=='Fake planner'))")
  apiSh DELETE /providers/$PV >/dev/null
  go "/paths/$(P1)"; sleep 2
  js 'await view("List"); return 1;' >/dev/null
  click "[data-testid=path-row-$(OA A4)] button"
  check X3 "with no provider: the Extend trigger and node-expand are disabled with the reason; the panel links to Preferences" '
    await waitFor(()=>tid("builder-gate"),10000); const e=tid("extend"), n=tid("node-expand"), g=tid("builder-gate");
    return [e.disabled && n.disabled && !!e.title && e.title===n.title && !!g?.querySelector("a[href=\"/preferences/providers\"]"), e.title.slice(0,80)];'
  shot X-gate-$W
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  ;;

A)
  C=$(CHILD "robotic grasping")
  for p in "/paths/$(P1)" "/paths/$C" /paths; do
    go "$p"; sleep 2
    n=$(echo "$p" | tr '/?=&$' '_____' | cut -c1-24)
    check "A$n" "no sideways page scroll at ${W}px on $p" 'await view("List"); await sleep(500); return [document.documentElement.scrollWidth<=innerWidth+1, document.documentElement.scrollWidth+"/"+innerWidth];'
  done
  go "/paths/$(P1)"; sleep 2
  check A1 "the table scrolls inside its card, and the chip is a Pill (same height and radius as a status pill)" '
    await view("List"); const t=tid("paper-table"); const c=await waitFor(()=>q("[data-testid=expanded-chip]")); const s=q("[data-testid^=path-row-] td:nth-child(6) span");
    const a=getComputedStyle(c), b=getComputedStyle(s); return [getComputedStyle(t).overflowX==="auto" && Math.round(c.getBoundingClientRect().height)===Math.round(s.getBoundingClientRect().height) && a.borderRadius===b.borderRadius && a.boxShadow!=="none", a.borderRadius+" "+Math.round(c.getBoundingClientRect().height)+"px · ring "+a.boxShadow.slice(0,40)];'
  expand_open
  check A2 "the drawer: suggestion rows share one height and radius with the input; Build path and Cancel are one height" '
    await waitFor(()=>qa("[data-testid^=expand-topic-]").length>=2,15000); const rows=qa("[data-testid^=expand-topic-]"); const hs=rows.map(r=>Math.round(r.getBoundingClientRect().height)); const inp=q("[data-testid=expand-direction]"); const b=tid("expand-build");
    return [new Set(hs).size===1 && getComputedStyle(rows[0]).borderRadius===getComputedStyle(inp).borderRadius && Math.round(b.getBoundingClientRect().height)===Math.round([...q("[role=dialog]").querySelectorAll("button")].find(x=>norm(x.innerText)==="Cancel").getBoundingClientRect().height) && document.documentElement.scrollWidth<=innerWidth+1, hs.join(",")+" · "+getComputedStyle(rows[0]).borderRadius];'
  shot A-drawer-$W
  $AB press Escape >/dev/null 2>&1; sleep 0.5
  ;;

Z)
  shcheck Z1 "no page errors" $([ "$(page_errors)" = 0 ] && echo 1 || echo 0) "$(page_errors) errors"
  ;;
esac
