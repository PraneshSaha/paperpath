#!/bin/zsh
# M17 acceptance scenarios (docs/phases/M17.md §17.4): forking experiments, provenance, the experiment graph.
# A real, headed browser on a scratch server.
# Usage: m17.sh <section>   up S F C P W E G L Z down
#   up/down  the scratch server (its own home, port and static build: never the live app)
#   S setup through the API: A and B with files (src/model.py in both, clashing torch pins), a notebook with
#     outputs, a symlink, runs/ and .paperpath/ content; a lone experiment
#   F New experiment → Fork from A and B: two parent blocks, tick trees, run-written folders greyed
#   C the clashes and the pin; a ticked file deleted in A → Create says files changed, the plan re-renders
#     with the ticks kept; Create again makes the fork
#   P the fork's page: Forked from A · n files, B · m files; its folder holds exactly the expected files; A's
#     page lists the fork
#   W the workspace: glyph and "From A · src/model.py"; an edit → changed since fork; Open the source; a rename
#     keeps the provenance
#   E the graph around one experiment (a sibling fork of A and a second family made through the API): card,
#     this node, family versus line, see the graph, Open in Research, Show all / only this family, Back; none
#     for the lone experiment; at 390 px the outline
#   G Research → Journal graph; a node opens; A removed → dashed and struck everywhere, the fork's files intact
#   L alignment at 1280 and 390 px · Z no page errors
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR, WORK, STATIC (a `make build-frontend-to OUT=` build), BASE.
set -u
HERE=${0:A:h}
ROOT=${HERE:h:h}
: ${BASE:=http://127.0.0.1:7927}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
DB=$HOMEDIR/paperpath.db
IDS=$WORK/m17-ids.env

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const over=()=>document.documentElement.scrollWidth-innerWidth;
const drawer=()=>q('[role=dialog]');
const parents=()=>qa('[data-testid=fork-parent]');
const clashOf=(p)=>q('[data-testid=clash][data-path=\"'+p+'\"]');
const nodes=()=>qa('[data-testid=experiment-graph] [data-node]');
const nodeEl=(id,root=document)=>root.querySelector('[data-testid=experiment-graph] [data-node=\"'+id+'\"]');
const setVal=(el,v)=>{const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; s.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() { sqlite3 "$DB" "$1"; }
jget() { python3 -c "import sys,json; d=json.load(sys.stdin); print(eval('d'+sys.argv[1]))" "$1"; }
put_file() { apiSh PUT /experiments/$1/file "$(python3 -c 'import json,sys; print(json.dumps({"path":sys.argv[1],"text":sys.argv[2]}))' "$2" "$3")" >/dev/null; }
new_exp() { apiSh POST /experiments "$(python3 -c 'import json,sys; print(json.dumps({"title":sys.argv[1],"hypothesis":sys.argv[2]}))' "$1" "$2")" | jget "['id']"; }
# fork_api TITLE PARENT...: everything from each parent, the first parent's copy on any clash
fork_api() {
  python3 "$HERE/m17_fork.py" "$BASE" "$(tokcurl)" "$@"
}
ids() { [ -s $IDS ] && source $IDS; }
EXP() { echo "$HOMEDIR/experiments/$1"; }

case $SEC in
up) server_up; echo "up: $BASE home=$HOMEDIR" ;;
down) server_down ;;

S)  # setup (scratch home only)
  case $HOMEDIR in *"/.paperpath"*) echo "refusing the live home"; exit 1;; esac
  A=$(new_exp "CPC audio encoder" "Contrastive predictive coding learns speech features.")
  B=$(new_exp "Contrastive vision probe" "A linear probe on contrastive image features.")
  L=$(new_exp "Lone tokenizer test" "Nothing forks from this.")
  put_file $A src/model.py $'import torch\nclass Encoder: ...\n'
  put_file $A src/train.py $'from model import Encoder\n'
  put_file $A notes.md $'# notes\n'
  put_file $A requirements.txt $'numpy\ntorch==2.1\n'
  put_file $B src/model.py $'class Probe: ...\n'
  put_file $B probe.py $'print("probe")\n'
  put_file $B requirements.txt $'numpy\ntorch==2.4\n'
  python3 - "$(EXP $A)/explore.ipynb" <<'PY'
import json, sys
nb = {"nbformat": 4, "nbformat_minor": 5, "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3"}},
      "cells": [{"id": "c1", "cell_type": "code", "source": "print(42)", "metadata": {}, "execution_count": 1,
                 "outputs": [{"output_type": "stream", "name": "stdout", "text": ["42\n"]}]}]}
open(sys.argv[1], "w").write(json.dumps(nb))
PY
  ln -s /etc/hosts "$(EXP $A)/link.py"
  mkdir -p "$(EXP $A)/runs/r1" "$(EXP $A)/.paperpath"
  echo log > "$(EXP $A)/runs/r1/out.log"; echo x > "$(EXP $A)/.paperpath/state"
  printf 'A=%s\nB=%s\nL=%s\n' $A $B $L > $IDS
  n=$(apiSh GET /experiments | jget "['experiments'].__len__()")
  shcheck S1 "setup: A, B (clashing src/model.py and torch pins) and a lone experiment" $([ "$n" -ge 3 ] && [ -L "$(EXP $A)/link.py" ] && echo 1 || echo 0) "A $A · B $B · L $L · $n experiments"
  ;;

F)  # pick the parents
  ids
  go "/research?view=journal"; sleep 1.5
  click '[data-testid=new-experiment]'
  check F1 "New experiment offers Start from" 'const b=await waitFor(()=>q("[data-testid=fork-from]")); return [!!b && /Start an experiment/.test(txt("[role=dialog] h2")), txt("[role=dialog] h2")];'
  for t in "CPC audio" "Contrastive vision"; do
    click '[data-testid=fork-from]'
    fill 'input[aria-label="Search your experiments"]' "$t"
    js "const o=await waitFor(()=>qa('[data-testid=parent-option]').find(b=>b.innerText.includes('$t'))); o?.click(); return !!o;" >/dev/null; sleep 1
  done
  check F2 "two parent blocks with file counts; the drawer is now Fork an experiment" '
    await waitFor(()=>parents().length===2 && qa("[data-testid=parent-sum]").length===2, 8000);
    return [parents().length===2 && /Fork an experiment/.test(txt("[role=dialog] h2")), qa("[data-testid=parent-sum]").map(e=>norm(e.innerText)).join(" | ")];'
  check F3 "the tick trees: run-written folders greyed and untickable, requirements.txt merged below, hidden files absent" '
    const runs = await waitFor(()=>q("[data-testid=fork-parent] input[aria-label=\"Copy runs\"]"));
    const req = q("[data-testid=fork-parent] input[aria-label=\"Copy requirements.txt\"]");
    const hidden = qa("[data-testid=tick-row]").some(r=>r.dataset.path.startsWith("."));
    return [runs?.disabled && !runs.checked && req?.disabled && req.checked && !hidden && /made by runs, not copied/.test(drawer().innerText), "runs disabled "+runs?.disabled+" · req "+req?.checked+" · hidden "+hidden];'
  check F4 "a parent picked here starts with nothing ticked; ticking its folders ticks everything under them" '
    const before = parents().map(p=>[...p.querySelectorAll("[data-testid=tick-row] input:not([disabled])")].some(x=>x.checked));
    for (const p of parents()) [...p.querySelectorAll("[data-testid=tick-row] input:not([disabled])")].filter(x=>!x.checked).forEach(x=>x.click());
    await sleep(500);
    const all = parents().every(p=>[...p.querySelectorAll("[data-testid=tick-row] input:not([disabled])")].every(x=>x.checked));
    await waitFor(()=>qa("[data-testid=parent-sum]").every(e=>!/^0 of/.test(norm(e.innerText))), 6000);
    return [before.every(b=>!b) && all && qa("[data-testid=parent-sum]").every(e=>/^\d+ of \d+ files?/.test(norm(e.innerText))), qa("[data-testid=parent-sum]").map(e=>norm(e.innerText)).join(" | ")];'
  shot F-drawer
  ;;

C)  # clashes, the pin, a 409
  ids
  check C1 "Same name: main.py (first parent preselected) and src/model.py to resolve; Create is off" '
    await waitFor(()=>clashOf("src/model.py"), 8000);
    const main = clashOf("main.py"), c = q("[data-testid=create-experiment]");
    return [!!main && !!clashOf("src/model.py") && /own main\.py/.test(main.innerText) && c.disabled && /to resolve/.test(txt("[data-testid=fork-footer]")), txt("[data-testid=fork-footer]")];'
  js 'const r=qa("input[type=radio]",).find(x=>clashOf("src/model.py").contains(x) && /Keep both/.test(x.parentElement.innerText)); r.click(); return 1;' >/dev/null; sleep 0.6
  check C2 "Keep both prefills a name for B's copy and accepts it" 'const n=q("[data-testid=clash-rename]"); return [!!n && /\.py$/.test(n.value) && !clashOf("src/model.py").querySelector("[role=alert]"), n?.value];'
  check C3 "the torch pins conflict; picking one resolves everything and Create comes on" '
    const row = await waitFor(()=>q("[data-testid=req-conflict][data-name=torch]"));
    [...row.querySelectorAll("input[type=radio]")].find(x=>/torch==2\.4/.test(x.parentElement.innerText))?.click();
    const ok = await waitFor(()=>!q("[data-testid=create-experiment]").disabled, 6000);
    return [!!row && !!ok, txt("[data-testid=fork-footer]")];'
  check C4 "inherited volumes, if any, start read-only; the copy callout names the count" 'const v=qa("[data-testid=fork-volume]"); return [v.every(x=>x.querySelector("[aria-pressed=true]")?.innerText.trim()==="Read-only") && /copied file/.test(drawer().innerText), v.length+" volumes"];'
  shot C-resolved
  apiSh DELETE "/experiments/$A/file?path=notes.md" >/dev/null
  click '[data-testid=create-experiment]'; sleep 2
  check C5 "a ticked file gone from A: Create says files changed and re-renders the plan; ticks and choices kept" '
    const m = await waitFor(()=>q("[data-testid=fork-changed]"), 8000);
    return [!!m && /changed/.test(m.innerText) && parents().length===2 && !!q("[data-testid=clash-rename]") && location.pathname.startsWith("/research"), norm(m?.innerText)];'
  shot C-409
  click '[data-testid=create-experiment]'
  check C6 "Create again makes the fork and opens its page" 'const ok=await waitFor(()=>/^\/journal\/exp-[0-9a-f]{12}$/.test(location.pathname), 15000); return [!!ok, location.pathname];'
  K=$($AB get url 2>/dev/null | grep -o 'exp-[0-9a-f]\{12\}' | head -1)
  echo "K=$K" >> $IDS
  ;;

P)  # the fork's page and folder
  ids
  go "/journal/$K"; sleep 2
  check P1 "the lineage line: Forked from A · n files, B · m files; Forks: none yet" '
    await waitFor(()=>q("[data-testid=lineage]")); const t=txt("[data-testid=lineage]");
    return [/Forked from CPC audio encoder · \d+ files?, Contrastive vision probe · \d+ files?/.test(t) && /Forks: none yet/.test(t), t];'
  shot P-page
  K_DIR=$(EXP $K)
  got=$(cd $K_DIR && find . -path ./.paperpath -prune -o -type f -print | sed 's|^\./||' | sort | tr '\n' ' ')
  ok=1
  for f in main.py src/model.py src/train.py probe.py explore.ipynb requirements.txt; do [ -f "$K_DIR/$f" ] || ok=0; done
  for f in notes.md link.py runs/r1/out.log .paperpath/state; do [ -e "$K_DIR/$f" ] && ok=0; done
  [ $(ls $K_DIR/src | grep -c '\.py$') = 3 ] || ok=0   # model.py, B's renamed copy, train.py
  grep -q 'torch==2.4' $K_DIR/requirements.txt || ok=0
  cmp -s "$K_DIR/src/model.py" "$(EXP $A)/src/model.py" || ok=0
  shcheck P2 "the folder holds exactly the picked files: no deleted, linked, run-written or hidden ones; A's model.py byte-identical; the chosen pin" $ok "$got"
  go "/journal/$A"; sleep 2
  check P3 "A's page lists the fork" 'await waitFor(()=>q("[data-testid=lineage]")); return [/Forks: .*CPC audio encoder \+ Contrastive vision probe/.test(txt("[data-testid=lineage]")), txt("[data-testid=lineage]")];'
  ;;

W)  # provenance in the workspace
  ids
  go "/journal/$K/files?path=src/model.py"; sleep 2.5
  check W1 "the header says From CPC audio encoder · src/model.py; the pane row has the fork glyph" '
    await waitFor(()=>q("[data-testid=file-source]")); if(!row("src/model.py")) await openRow("src"); const r = await waitFor(()=>row("src/model.py"));
    return [/From CPC audio encoder · src\/model\.py/.test(txt("[data-testid=file-source]")) && !!r?.querySelector("[data-testid=fork-glyph]"), txt("[data-testid=file-source]")];'
  shot W-glyph
  apiSh PUT /experiments/$K/file '{"path":"src/model.py","text":"import torch\nclass Encoder: pass  # edited\n"}' >/dev/null
  go "/journal/$K/files?path=src/model.py"; sleep 2.5
  check W2 "after an edit: changed since fork, with the warn dot" '
    await waitFor(()=>/changed since fork/.test(txt("[data-testid=file-source]")), 8000); if(!row("src/model.py")) await openRow("src"); const r=await waitFor(()=>row("src/model.py"));
    return [/changed since fork/.test(txt("[data-testid=file-source]")) && !!r?.querySelector("[data-testid=changed-dot]"), txt("[data-testid=file-source]")];'
  check W3 "Open the source (⋯ menu) lands in A's workspace at that file" '
    await sleep(800); if(!row("src/model.py")) await openRow("src"); await openMenu("src/model.py"); const it = await waitFor(()=>menuItem("Open the source")); it?.click();
    const ok = await waitFor(()=>location.pathname.includes("'$A'/files") && /path=src%2Fmodel\.py|path=src\/model\.py/.test(location.search), 8000);
    return [!!ok, location.pathname+location.search];'
  apiSh POST /experiments/$K/file/rename '{"path":"src/train.py","name":"train_loop.py"}' >/dev/null
  go "/journal/$K/files?path=src/train_loop.py"; sleep 2.5
  check W4 "a renamed copy keeps its provenance" 'await waitFor(()=>q("[data-testid=file-source]")); return [/From CPC audio encoder · src\/train\.py/.test(txt("[data-testid=file-source]")), txt("[data-testid=file-source]")];'
  ;;

E)  # the graph around one experiment
  ids
  S2=$(fork_api "CPC sibling" $A)
  X=$(new_exp "Tokenizer baseline" "A second family.")
  Y=$(fork_api "Tokenizer baseline v2" $X)
  printf 'S2=%s\nX=%s\nY=%s\n' $S2 $X $Y >> $IDS
  $AB set viewport 1280 900 >/dev/null 2>&1
  go "/journal/$K"; sleep 2.5
  check E1 "the card under the header; this node marked this and aria-current, not a link" '
    const g = await waitFor(()=>q("[data-testid=experiment-graph]")); const me = nodeEl("'$K'");
    return [!!g && me?.getAttribute("aria-current")==="page" && me.getAttribute("tabindex")===null && /this/.test(me.textContent), nodes().length+" nodes"];'
  check E2 "Whole family includes the sibling; Its line only drops it and keeps A, B and this" '
    const fam = nodes().map(n=>n.dataset.node); const lineBtn = qa("[data-testid=experiment-graph] button").find(b=>/Its line only/.test(b.innerText)); lineBtn.click(); await sleep(400);
    const ln = nodes().map(n=>n.dataset.node);
    const ok = fam.includes("'$S2'") && !ln.includes("'$S2'") && ["'$A'","'$B'","'$K'"].every(x=>ln.includes(x));
    qa("[data-testid=experiment-graph] button").find(b=>/Whole family/.test(b.innerText)).click(); await sleep(300);
    return [ok, "family "+fam.length+" · line "+ln.length];'
  shot E-card-1280
  check E3 "see the graph ↓ moves focus to the card heading" 'q("[data-testid=see-graph]").click(); await sleep(600); return [document.activeElement?.id==="experiment-graph-title", document.activeElement?.id||document.activeElement?.tagName];'
  check E4 "Open in Research lands on the focused family with this experiment highlighted" '
    q("[data-testid=open-in-research]").click(); const ok = await waitFor(()=>location.pathname==="/research" && location.search.includes("graph='$K'"), 8000);
    await waitFor(()=>nodeEl("'$K'")); const fams = qa("[data-testid=graph-family]").length;
    return [!!ok && nodeEl("'$K'")?.getAttribute("aria-current")==="page" && !nodeEl("'$X'") && fams===0, location.search];'
  check E5 "Show all families: both families, each with its root title and size" '
    q("[data-testid=show-all-families]").click(); await waitFor(()=>qa("[data-testid=graph-family]").length===2, 6000);
    const labels = qa("[data-testid=graph-family]").map(s=>norm(s.querySelector(".label")?.innerText));
    return [labels.length===2 && labels.some(l=>/Tokenizer baseline · 2/i.test(l)) && labels.some(l=>/CPC audio encoder · 4/i.test(l)), labels.join(" | ")];'
  check E6 "Show only this family on the second narrows to it; Back returns to all families" '
    const sec = qa("[data-testid=graph-family]").find(s=>/Tokenizer/i.test(s.innerText)); sec.querySelector("[data-testid=show-family]").click();
    await waitFor(()=>location.search.includes("graph="), 6000); const narrowed = !!nodeEl("'$Y'") && !nodeEl("'$K'");
    history.back(); const back = await waitFor(()=>qa("[data-testid=graph-family]").length===2, 6000);
    return [narrowed && !!back, location.search];'
  go "/research?view=journal&graph=exp-000000000000"; sleep 2
  check E7 "an unknown graph id says so and falls back to all families" 'await waitFor(()=>q("[data-testid=graph-missing]")); return [/isn.t in the graph/.test(txt("[data-testid=graph-missing]")) && !location.search.includes("graph="), location.search];'
  go "/journal/$L"; sleep 2
  check E8 "the lone experiment has no card and no lineage line" 'await sleep(800); return [!q("[data-testid=experiment-graph]") && !q("[data-testid=lineage]"), "card "+!!q("[data-testid=experiment-graph]")];'
  $AB set viewport 390 844 >/dev/null 2>&1
  go "/journal/$K"; sleep 2.5
  check E9 "at 390 px the card is an outline with the this pill; each under its first parent" '
    const o = await waitFor(()=>q("[data-testid=graph-outline]")); const me = o?.querySelector("[data-node=\"'$K'\"]");
    return [!!o && /this/.test(me?.innerText||"") && !!me.querySelector("[aria-current=page]") && over()<=1, norm(o?.innerText).slice(0,120)];'
  shot E-outline-390
  $AB set viewport 1280 900 >/dev/null 2>&1
  ;;

G)  # Research graph; removing A
  ids
  go "/research?view=journal"; sleep 2
  check G1 "Research → Journal: the graph with its edges; fork cards say fork of" '
    await waitFor(()=>qa("[data-testid=graph-family]").length); const edges = qa("[data-testid=experiment-graph] [data-edge]").map(e=>e.dataset.edge);
    return [edges.includes("'$A'>'$K'") && edges.includes("'$B'>'$K'") && /fork of CPC audio encoder \+ 1/.test(document.body.innerText), edges.length+" edges"];'
  shot G-research
  check G2 "clicking a node opens that experiment" 'nodeEl("'$B'").dispatchEvent(new MouseEvent("click",{bubbles:true})); const ok=await waitFor(()=>location.pathname==="/journal/'$B'", 6000); return [!!ok, location.pathname];'
  before=$(cd $(EXP $K) && find . -path ./.paperpath -prune -o -type f -print | sort | shasum | cut -c1-12)
  apiSh DELETE /experiments/$A >/dev/null
  go "/journal/$K"; sleep 2.5
  check G3 "A removed: the lineage line strikes it with (removed), no link; the card draws it dashed in both scopes" '
    await waitFor(()=>q("[data-testid=lineage] s")); const a1 = nodeEl("'$A'")?.classList.contains("del");
    qa("[data-testid=experiment-graph] button").find(b=>/Its line only/.test(b.innerText)).click(); await sleep(400);
    const a2 = nodeEl("'$A'")?.classList.contains("del");
    return [/CPC audio encoder \(removed\)/.test(txt("[data-testid=lineage]")) && !!a1 && !!a2 && !q("[data-testid=lineage] a[href*=\"'$A'\"]"), txt("[data-testid=lineage]")];'
  after=$(cd $(EXP $K) && find . -path ./.paperpath -prune -o -type f -print | sort | shasum | cut -c1-12)
  shcheck G4 "the fork's files are intact after its parent is removed" $([ "$before" = "$after" ] && echo 1 || echo 0) "$before → $after"
  go "/research?view=journal"; sleep 2
  check G5 "the removed parent stays dashed in the family section and the focused view" '
    await waitFor(()=>nodeEl("'$A'")); const s = nodeEl("'$A'").classList.contains("del");
    const sec = qa("[data-testid=graph-family]").find(x=>x.contains(nodeEl("'$A'"))); sec.querySelector("[data-testid=show-family]").click();
    await waitFor(()=>location.search.includes("graph=")); await sleep(500);
    return [s && nodeEl("'$A'")?.classList.contains("del") && nodeEl("'$A'")?.getAttribute("tabindex")===null, location.search];'
  shot G-removed
  ;;

L)  # alignment
  ids
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    go "/journal/$B"; sleep 2
    click '[data-testid=fork-experiment]'; sleep 2
    check L$w "the fork drawer at ${w}px: no sideways page scroll; tree rows 28px; full width on phones" '
      await waitFor(()=>qa("[data-testid=tick-row]").length); const d = drawer().getBoundingClientRect();
      const rows = qa("[data-testid=tick-row]").map(r=>Math.round(r.getBoundingClientRect().height));
      const full = innerWidth > 640 || d.width >= innerWidth - 1;
      return [over()<=1 && rows.every(h=>h===28) && full, "overflow "+over()+" · rows "+[...new Set(rows)]+" · drawer "+Math.round(d.width)];'
    shot L$w-drawer
    $AB press Escape >/dev/null 2>&1; sleep 0.5
    go "/journal/$K"; sleep 2.5
    check G$w "the graph card at ${w}px scrolls inside itself; the page does not" '
      const g = await waitFor(()=>q("[data-testid=experiment-graph]")); const box = g.querySelector(".egraph");
      const ok = over()<=1 && (!box || ["auto","scroll"].includes(getComputedStyle(box).overflowX));
      return [!!g && ok, "overflow "+over()+(box?" · egraph "+getComputedStyle(box).overflowX:" · outline")];'
    shot L$w-card
  done
  $AB set viewport 1440 900 >/dev/null 2>&1
  ;;

Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors$( [ "$n" != 0 ] && $AB errors 2>&1 | head -3 | tr '\n' ' ')"
  ;;
esac
