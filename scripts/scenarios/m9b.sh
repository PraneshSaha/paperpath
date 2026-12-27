#!/bin/zsh
# M9b-1a acceptance (docs/phases/M9b.md §9b.1, §9b.5, §9b.6): notebooks as real .ipynb files opened full
# screen in the experiment workspace (M9a §9.11), edited by cell operations, outputs shown safely, an edit made outside PaperPath kept, and the layout
# at 390 and 1280 px; then (M9b-1b) a kernel on this Mac: install, start, run, run all, interrupt, Keep alive,
# a lost kernel and Restart and run all, Stop and the journal entry. Driven through a real, headed browser.
# M9b-2b (section H): a kernel on an SSH host (the user-space sshd in $WORK/sshd): pick it in Start kernel,
# run, Push files, Pull outputs, the host going away (Can't reach the kernel) and back, Stop and the journal.
# M9b-2c (section P): a kernel on a RunPod pod against the fakes (the fake RunPod on 7992, its pods the test
# sshd): Start kernel's paid drawer in session mode, start, run, the cost line, the /runs row, Stop, the journal.
# M9b-3 (section Q): a kernel in a Modal sandbox against FakeModal (the real bridge and supervisor; output only
# through commits of its sessions Volume): the paid drawer's session mode with the output-lag line, start, run,
# Pull outputs, Stop, the journal.
# Section N (§9b.11): name a notebook on create, rename from the workspace pane's menu and from the title
# pencil (M9a §9.11), the history follows, another client's rename is followed, a live kernel blocks it.
# Runs after J and W.
# Section G (§9b.12, §9b.13): pip that removes a package is refused in the cell; a changed line in
# requirements.txt shows the notice with Stop and start only, and Stop and start reinstalls.
# Section T (§9b.13): packages installed into the running kernel, from a cell and from the notice, with the
# hand-built ppzq wheels only: its server must be started with UV_OFFLINE=1, a fresh UV_CACHE_DIR and
# UV_FIND_LINKS=$WORK/wheels (T builds the wheels there first: start the server after `m9b.sh Tw`).
# H, P and Q each install one package from a cell; their hosts' uv reads $WORK/wheels offline (the test
# sshd's SetEnv; the server's environment for FakeModal).
# Usage: m9b.sh <section>   run order: S F E M O X L K R I A D J G (Tw) T W N H P Q
# The 1b sections need the server started with PAPERPATH_NB_IDLE_S=330 PAPERPATH_NB_LOST_S=8; H and P need it
# started with PAPERPATH_SSH_CONFIG=$WORK/sshd/ssh_config (the file is made by H/P); P also with
# PAPERPATH_RUNPOD_API=http://127.0.0.1:7992/v2 PAPERPATH_RUNPOD_REMOTE_DIR=$WORK/pods/{pod}; Q with
# PAPERPATH_MODAL_FAKE=$WORK/fake-modal.
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (the scratch server's data folder), BASE; WORK for H.
set -u
source "${0:A:h}/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db
ROOT=${0:A:h:h:h}

PRELUDE="$PRELUDE
const cells=()=>qa('[data-testid=nb-cells] .nb-cell');
const types=()=>cells().map(c=>c.dataset.type).join(',');
const status=()=>txt('[data-testid=nb-status]');
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const ed=()=>window.__ppEditor;
const typeIn=async(t)=>{const e=await waitFor(ed); e.focus(); e.trigger('keyboard','type',{text:t}); return 'ok';};
const saved=()=>waitFor(()=>status()==='saved',8000);
const kst=()=>q('[data-testid=kernel]')?.dataset.status;
const cellEl=(i)=>qa('.nb-cell')[i];
const outTxt=(i)=>norm(cellEl(i)?.querySelector('[data-testid=nb-outputs]')?.innerText||'');
const mark=(i)=>cellEl(i)?.dataset.mark||'';
const sel=(i)=>{cellEl(i).dispatchEvent(new MouseEvent('mousedown',{bubbles:true})); return 'ok';};"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
runCell() {  # runCell <index>: select the cell, then press its Run button (two steps, as a person would)
  js "sel($1); return 'ok';" >/dev/null; sleep 0.6
  js "cellEl($1).querySelector('[aria-label=\"Run cell\"]').click(); return 'ok';" >/dev/null
}
EXP() { sqlite3 "$DB" "select id from experiments order by created_at limit 1"; }
nbjson() {  # nbjson FILE 'python expression over nb'
  (cd $ROOT && uv run python -c "import json,sys; nb=json.load(open(sys.argv[1])); print($2)" "$1")
}

case $SEC in
S)
  E=$(apiSh POST /experiments '{"title":"Smaller pooling grid","hypothesis":"A 4x4 grid matches 7x7.","paper_ids":[]}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
  shcheck S1 "setup: an experiment" $([ -n "$E" ] && echo 1 || echo 0) "E=$E"
  ;;

F)  # + Notebook in the workspace's file pane asks for a name, then opens the new notebook full screen
  E=$(EXP); go /journal/$E/files; sleep 2.5
  click '[data-testid=new-notebook]'; sleep 0.8
  check F0 "+ Notebook opens a name box (focused, says .ipynb is added)" '
    const i=await waitFor(()=>q("[data-testid=file-pane] [data-testid=name-input]")); const hint=norm(i?.parentElement?.innerText);
    return [!!i && document.activeElement===i && /ipynb is added/.test(hint), hint];'
  fill '[data-testid=name-input]' "untitled"; $AB press Enter >/dev/null 2>&1; sleep 2
  check F1 "+ Notebook makes untitled.ipynb and opens it with one code cell" '
    await waitFor(()=>cells().length);
    return [/\/journal\/exp-[0-9a-f]+\/files\?path=untitled\.ipynb/.test(location.pathname+location.search) && types()==="code" && /untitled\.ipynb/.test(txt("h1")), location.pathname+location.search+" · "+types()];'
  shcheck F2 "the file on disk is a valid nbformat 4.5 notebook" \
    $(cd $ROOT && uv run python -c "import nbformat,sys; nb=nbformat.read(sys.argv[1],as_version=4); nbformat.validate(nb); print(1 if nb.nbformat_minor>=5 and nb.cells[0].get('id') else 0)" "$HOMEDIR/experiments/$E/untitled.ipynb" 2>/dev/null || echo 0) "validated"
  go /journal/$E; sleep 1.5
  check F3 "the Files card lists it as a notebook link" '
    const a=await waitFor(()=>q("[data-testid=nb-link]")); return [!!a && /untitled\.ipynb/.test(a.innerText), norm(a?.innerText)];'
  ;;

E)  # type in the cell, add a Markdown cell, render it, Shift+Enter makes a new cell
  E=$(EXP); go "/journal/$E/files?path=untitled.ipynb"; sleep 2
  js 'q(".nb-ro-btn")?.click(); return typeIn("import math\nprint(math.pi)");' >/dev/null; sleep 1.5
  check E1 "typing saves to the file (status goes back to saved)" '
    await saved(); return [status()==="saved", status()];'
  shcheck E2 "the source is on disk" $(nbjson "$HOMEDIR/experiments/$E/untitled.ipynb" "1 if ''.join(nb['cells'][0]['source']).startswith('import math') else 0") "cell 0"
  click '[data-testid=nb-add-md]'; sleep 1.5
  js 'return typeIn("## Notes\n\nThe **4x4** grid looks fine.");' >/dev/null; sleep 1.2
  btn "Done"; sleep 1
  check E3 "a Markdown cell renders as Markdown once done" '
    await saved(); const md=q(".nb-cell[data-type=markdown] .nb-md h2"); return [types()==="code,markdown" && /Notes/.test(md?.innerText||""), types()+" · "+norm(md?.innerText)];'
  js 'qa(".nb-cell")[0].querySelector(".nb-ro-btn")?.click(); return "ok";' >/dev/null; sleep 1
  js 'const e=ed(); e.focus(); e.setPosition({lineNumber:2,column:99}); return "ok";' >/dev/null
  $AB press "Shift+Enter" >/dev/null 2>&1; sleep 1.5
  check E4 "Shift+Enter in a cell moves to the next one (here the Markdown cell)" '
    return [qa(".nb-cell")[1]?.classList.contains("sel") && types()==="code,markdown", types()+" sel="+cells().findIndex(c=>c.classList.contains("sel"))];'
  $AB press Escape >/dev/null 2>&1; sleep 0.6  # no kernel here: the code cell's Shift+Enter offered Start kernel
  js 'qa(".nb-cell")[1].querySelector(".nb-md")?.focus(); return "ok";' >/dev/null
  $AB press "Shift+Enter" >/dev/null 2>&1; sleep 1.5
  check E5 "Shift+Enter on a rendered Markdown cell goes on: a new code cell, selected, with the keyboard in it" '
    const ok=await waitFor(()=>types()==="code,markdown,code" && cellEl(2).classList.contains("sel") && cellEl(2).contains(document.activeElement),6000);
    return [!!ok, types()+" active="+(document.activeElement?.closest(".nb-cell")?cells().indexOf(document.activeElement.closest(".nb-cell")):"none")];'
  js 'cellEl(2).querySelector("[aria-label=\"Delete cell\"]").click(); return "ok";' >/dev/null; sleep 1.2
  check E6 "deleting it leaves the code and Markdown cells" '
    await saved(); return [types()==="code,markdown", types()];'
  shot E-edit-1280
  ;;

M)  # reorder, change type, delete from the cell toolbar
  E=$(EXP); go "/journal/$E/files?path=untitled.ipynb"; sleep 2
  js 'qa(".nb-cell")[1].dispatchEvent(new MouseEvent("mousedown",{bubbles:true})); return "ok";' >/dev/null; sleep 0.6
  js 'qa(".nb-cell")[1].querySelector("[aria-label=\"Move up\"]").click(); return "ok";' >/dev/null; sleep 1.5
  check M1 "Move up puts the Markdown cell first" '
    await saved(); return [types()==="markdown,code", types()];'
  js 'qa(".nb-cell")[1].dispatchEvent(new MouseEvent("mousedown",{bubbles:true})); return "ok";' >/dev/null; sleep 0.6
  js 'qa(".nb-cell")[1].querySelector("[aria-label=\"Make it a Markdown cell\"]").click(); return "ok";' >/dev/null; sleep 1.5
  check M2 "a code cell becomes Markdown, keeping its text" '
    await saved(); return [types()==="markdown,markdown", types()];'
  js 'qa(".nb-cell")[0].dispatchEvent(new MouseEvent("mousedown",{bubbles:true})); return "ok";' >/dev/null; sleep 0.6
  js 'qa(".nb-cell")[0].querySelector("[aria-label=\"Delete cell\"]").click(); return "ok";' >/dev/null; sleep 1.5
  check M3 "Delete removes the cell" '
    await saved(); return [cells().length===1, types()];'
  shcheck M4 "the file on disk matches (one Markdown cell holding the code text)" \
    $(nbjson "$HOMEDIR/experiments/$E/untitled.ipynb" "1 if len(nb['cells'])==1 and nb['cells'][0]['cell_type']=='markdown' and 'math' in ''.join(nb['cells'][0]['source']) else 0") "disk"
  ;;

O)  # a notebook written by Jupyter, with one of each output kind
  E=$(EXP)
  (cd $ROOT && uv run python scripts/scenarios/m9b_fixture.py "$HOMEDIR/experiments/$E/results.ipynb")
  go "/journal/$E/files?path=results.ipynb"; sleep 3
  check O1 "stream text shows without ANSI codes; the error shows its traceback" '
    await waitFor(()=>q(".nb-out-err")); const t=txt(".nb-out-text"), e=txt(".nb-out-err");
    return [/epoch 3 loss 0\.31/.test(t) && !/\x1b|\[32m/.test(t) && /KeyError/.test(e) && !/\[0;31m/.test(e), t+" · "+e];'
  check O2 "the PNG renders as an image" '
    const i=await waitFor(()=>{const x=q(".nb-out-img img"); return x&&x.complete&&x.naturalWidth>0?x:null;}); return [!!i, i?i.naturalWidth+"px":"none"];'
  check O3 "HTML renders in a sandboxed iframe with the CSP first; its script never runs" '
    const f=q("iframe.nb-out-html"); await sleep(800);
    const sd=f?.getAttribute("srcdoc")||""; const ok=f && f.getAttribute("sandbox")==="" && sd.indexOf("Content-Security-Policy")<sd.indexOf("<table>") && document.title!=="pwned";
    return [ok, "sandbox="+JSON.stringify(f?.getAttribute("sandbox"))+" title="+document.title];'
  check O4 "a widget output says it needs JavaScript; Markdown cell rendered; execution counts in the gutter" '
    return [/needs JavaScript/.test(txt("[data-testid=nb-cells]")) && /Loss by grid size/.test(txt(".nb-md h2")) && qa(".nb-gut").some(g=>g.innerText.trim()==="[2]"), qa(".nb-gut").map(g=>g.innerText.trim()).join(" ")];'
  check O5 "code in cells you are not editing is readable in the page theme (token colour contrasts with the cell)" '
    const lum=(c)=>{const m=c.match(/[\d.]+/g).map(Number); const f=(v)=>{v/=255; return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)}; return 0.2126*f(m[0])+0.7152*f(m[1])+0.0722*f(m[2]);};
    const sp=await waitFor(()=>qa(".nb-ro span").find(s=>/plot/.test(s.innerText)));
    const fg=lum(getComputedStyle(sp).color), bg=lum(getComputedStyle(sp.closest(".nb-src")).backgroundColor);
    const ratio=(Math.max(fg,bg)+0.05)/(Math.min(fg,bg)+0.05); return [ratio>=4.5, "contrast "+ratio.toFixed(1)];'
  shot O-outputs-1280
  ;;

X)  # an edit made in Jupyter while the page is open is kept when you next save
  E=$(EXP); F=$HOMEDIR/experiments/$E/results.ipynb
  go "/journal/$E/files?path=results.ipynb"; sleep 2.5
  (cd $ROOT && uv run python -c "import nbformat,sys; nb=nbformat.read(sys.argv[1],as_version=4); nb.cells.append(nbformat.v4.new_markdown_cell('Added in Jupyter')); nbformat.write(nb,sys.argv[1])" "$F")
  js 'qa(".nb-cell")[1].querySelector(".nb-ro-btn")?.click(); return "ok";' >/dev/null; sleep 1
  js 'return typeIn("# checked\n");' >/dev/null; sleep 2
  check X1 "the save merges into the changed file: the Jupyter cell appears and a note says so" '
    await saved(); await waitFor(()=>/Added in Jupyter/.test(txt("[data-testid=nb-cells]")),5000);
    return [/Added in Jupyter/.test(txt("[data-testid=nb-cells]")) && /changed outside PaperPath/.test(toastTxt()), toastTxt().slice(0,100)];'
  shcheck X2 "both edits are on disk" $(nbjson "$F" "1 if any('Added in Jupyter' in ''.join(c['source']) for c in nb['cells']) and '# checked' in ''.join(nb['cells'][1]['source']) else 0") "disk"
  ;;

L)  # layout: no sideways scroll at 390 or 1280; outputs stay inside the page
  E=$(EXP)
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=results.ipynb"; sleep 2.5
  check L1 "390 px: no horizontal page scroll" '
    return [document.documentElement.scrollWidth<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot L-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=results.ipynb"; sleep 2
  check L2 "1280 px: no horizontal page scroll; no page errors" '
    return [document.documentElement.scrollWidth<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shcheck L3 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  shot L-1280
  ;;
K)  # a notebook with cells; Start kernel installs the notebook env first, then starts on this Mac
  E=$(EXP)
  apiSh POST /experiments/$E/notebooks '{"name":"run"}' >/dev/null
  C0=$(apiSh GET "/experiments/$E/notebook?path=run.ipynb" | python3 -c 'import json,sys; print(json.load(sys.stdin)["cells"][0]["id"])')
  PNGB=iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==
  OPS=$(C0=$C0 PNGB=$PNGB python3 -c '
import json,os
c0=os.environ["C0"]; png=os.environ["PNGB"]
src=["import base64\nfrom IPython.display import Image, display\ndisplay(Image(base64.b64decode(\"%s\")))" % png, "x / 0", "print(\"after\")", "import time\nprint(\"sleeping\", flush=True)\ntime.sleep(60)"]
ops=[{"op":"set_source","id":c0,"source":"x = 6 * 7\nprint(\"x is\", x)"}]; prev=c0
for i,t in enumerate(src):
    ops.append({"op":"insert","after":prev,"type":"code","id":"k%d"%(i+1),"source":t}); prev="k%d"%(i+1)
print(json.dumps({"ops":ops}))')
  apiSh PATCH "/experiments/$E/notebook?path=run.ipynb" "$OPS" >/dev/null
  go "/journal/$E/files?path=run.ipynb"; sleep 2.5
  check K1 "no kernel yet: the toolbar says so and offers Start kernel…" '
    return [kst()==="none" && !!q("[data-testid=nb-pick]") && cells().length===5, kst()+" · "+cells().length];'
  click '[data-testid=nb-pick]'; sleep 1.5
  check K2 "the Start drawer: This Mac, the keeps-running note, and the notebook env to install first (Start disabled)" '
    const d=await waitFor(()=>q("[data-testid=nb-start-drawer]")); const t=norm(d?.innerText);
    return [/This Mac/.test(t) && /keeps running if you close PaperPath/.test(t) && /ipykernel/.test(t) && q("[data-testid=nb-start]").disabled, t.slice(0,140)];'
  js 'const b=[...document.querySelectorAll("[data-testid=env-confirm] button")].find(x=>/Install/.test(x.innerText)); b?.click(); return b?"ok":"none";' >/dev/null
  H=$(apiSh GET /experiments/$E | python3 -c 'import json,sys; print(json.load(sys.stdin)["nb_env"]["hash"])')
  for i in $(seq 1 120); do st=$(apiSh GET /impl/envs/$H | python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null); [ "$st" = ready ] && break; [ "$st" = failed ] && break; sleep 2; done
  shcheck K3 "the notebook env installs (numpy + ipykernel + jupyter_client)" $([ "$st" = ready ] && echo 1 || echo 0) "status=$st"
  sleep 1.5
  check K4 "Start kernel is enabled once installed; starting shows Idle and says Kernel ready" '
    const b=await waitFor(()=>{const x=q("[data-testid=nb-start]"); return x&&!x.disabled?x:null;}); b?.click();
    const ok=await waitFor(()=>kst()==="idle",60000); await sleep(400);
    return [!!ok && /Kernel ready/.test(toastTxt()) && !!q("[data-testid=nb-runall]"), kst()+" · "+toastTxt().slice(0,60)];'
  shot K-idle-1280
  ;;

R)  # run cells: Shift+Enter, the Run button, Run all stopping at the error
  E=$(EXP)
  js 'sel(0); cellEl(0).querySelector(".nb-ro-btn")?.click(); return "ok";' >/dev/null; sleep 1
  js 'const e=ed(); e.focus(); return "ok";' >/dev/null
  $AB press "Shift+Enter" >/dev/null 2>&1; sleep 0.5
  check R1 "Shift+Enter runs the cell: its output and [1] appear, and the next cell is selected" '
    await waitFor(()=>/x is 42/.test(outTxt(0)),30000);
    return [/x is 42/.test(outTxt(0)) && /\[1\]/.test(cellEl(0).querySelector(".nb-gut").innerText) && cellEl(1).classList.contains("sel"), outTxt(0)+" · "+cellEl(0).querySelector(".nb-gut").innerText];'
  sleep 1; $AB press "Shift+Enter" >/dev/null 2>&1; sleep 0.5
  check R1b "a second Shift+Enter, with no click, runs the next cell and moves on again" '
    await waitFor(()=>cellEl(1).querySelector(".nb-out-img img") && cellEl(2).classList.contains("sel"),30000);
    return [!!cellEl(1).querySelector(".nb-out-img img") && cellEl(2).classList.contains("sel") && cellEl(2).contains(document.activeElement), "gut "+cellEl(1).querySelector(".nb-gut").innerText+" sel2="+cellEl(2).classList.contains("sel")];'
  click '[data-testid=nb-cells] .nb-cell:first-child .nb-gut'
  check R1c "a click on a cell's margin selects it and gives it the keyboard" '
    return [cellEl(0).classList.contains("sel") && document.activeElement===cellEl(0), "active="+(document.activeElement?.className||"none")];'
  $AB press "Shift+Enter" >/dev/null 2>&1; sleep 0.5
  check R1d "then Shift+Enter runs that cell and moves on" '
    await waitFor(()=>/\[3\]/.test(cellEl(0).querySelector(".nb-gut").innerText) && cellEl(1).classList.contains("sel"),30000);
    return [/\[3\]/.test(cellEl(0).querySelector(".nb-gut").innerText) && cellEl(1).classList.contains("sel"), "gut "+cellEl(0).querySelector(".nb-gut").innerText];'
  js 'sel(1); return "ok";' >/dev/null; sleep 0.5
  js 'cellEl(1).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  check R2 "the Run button runs a cell; a displayed PNG shows as an image" '
    const i=await waitFor(()=>{const x=cellEl(1).querySelector(".nb-out-img img"); return x&&x.complete&&x.naturalWidth>0?x:null;},30000); return [!!i, i?"image":"none"];'
  click '[data-testid=nb-runall]'
  check R3 "Run all stops at the error: the traceback shows and the later cells say Not run" '
    await waitFor(()=>mark(4)==="aborted",40000);
    return [/ZeroDivisionError/.test(outTxt(2)) && mark(3)==="aborted" && mark(4)==="aborted" && /Not run: the batch stopped/.test(norm(cellEl(3).innerText)), outTxt(2).slice(0,60)+" · marks "+[0,1,2,3,4].map(mark).join(",")];'
  shcheck R4 "outputs are in the .ipynb on disk (cell 0's stream, cell 2's error)" \
    $(nbjson "$HOMEDIR/experiments/$E/run.ipynb" "1 if 'x is 42' in json.dumps(nb['cells'][0]['outputs']) and nb['cells'][2]['outputs'][0]['output_type']=='error' else 0") "disk"
  shot R-runall-1280
  ;;

I)  # interrupt a long cell
  js 'sel(4); return "ok";' >/dev/null; sleep 0.4
  js 'cellEl(4).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  check I1 "a long cell shows Busy, [*] and its first output while it runs" '
    await waitFor(()=>/sleeping/.test(outTxt(4)),30000);
    return [kst()==="busy" && /\[\*\]/.test(cellEl(4).querySelector(".nb-gut").innerText) && /sleeping/.test(outTxt(4)), kst()+" · "+cellEl(4).querySelector(".nb-gut").innerText];'
  click '[data-testid=nb-interrupt]'
  check I2 "Interrupt stops it with KeyboardInterrupt and the kernel is Idle again" '
    await waitFor(()=>/KeyboardInterrupt/.test(outTxt(4)) && kst()==="idle",20000);
    return [/KeyboardInterrupt/.test(outTxt(4)) && kst()==="idle", kst()+" · "+outTxt(4).slice(-60)];'
  ;;

A)  # the idle countdown in its last 5 minutes, and Keep alive (server idle limit 330 s here)
  for i in $(seq 1 30); do sleep 2; done
  check A1 "after a quiet minute the countdown shows with Keep alive" '
    const b=await waitFor(()=>q("[data-testid=nb-idle]"),30000);
    return [!!b && /stops in \d+:\d\d/.test(norm(b?.innerText)), norm(b?.innerText||"no band").slice(0,90)];'
  shot A-idle-1280
  check A2 "Keep alive restarts the idle clock: a note says so and the band goes" '
    q("[data-testid=nb-keepalive]").click(); const note=await waitFor(()=>/Kept alive/.test(toastTxt()),5000);
    await waitFor(()=>!q("[data-testid=nb-idle]"),15000);
    return [!!note && !q("[data-testid=nb-idle]"), toastTxt().slice(0,60)+" · band "+!!q("[data-testid=nb-idle]")];'
  ;;

D)  # the supervisor dies without a word: lost, stale outputs, then Restart and run all on a new kernel
  E=$(EXP)
  pkill -9 -f "$HOMEDIR/experiments/$E/.paperpath/kernels/nbs-" ; sleep 1
  check D1 "the kernel shows as lost, with the band, and the cells it ran are stale (outputs kept)" '
    await waitFor(()=>kst()==="lost",40000);
    return [kst()==="lost" && !!q("[data-testid=nb-lost]") && mark(0)==="stale" && /x is 42/.test(outTxt(0)), kst()+" · marks "+[0,1,2,3,4].map(mark).join(",")];'
  shot D-lost-1280
  click '[data-testid=nb-rerun]'; sleep 1
  check D2 "Restart and run all asks where to run, then starts a new kernel and runs every cell in order" '
    const b=await waitFor(()=>{const x=q("[data-testid=nb-start]"); return x&&!x.disabled?x:null;}); const lbl=b?.innerText; b?.click();
    await waitFor(()=>mark(3)==="aborted" && mark(0)!=="stale",60000);
    return [/Start and run all/.test(lbl||"") && mark(0)==="" && mark(1)==="" && /x is 42/.test(outTxt(0)) && mark(3)==="aborted" && kst()==="idle", lbl+" · marks "+[0,1,2,3,4].map(mark).join(",")+" · "+kst()];'
  ;;

J)  # Stop, and the journal keeps one entry per session
  E=$(EXP)
  click '[data-testid=nb-stop]'
  check J1 "Stop ends the kernel: no kernel, Kernel stopped" '
    await waitFor(()=>kst()==="none",20000); return [kst()==="none" && /Kernel stopped/.test(toastTxt()), kst()];'
  go /journal/$E; sleep 2
  check J2 "the experiment journal shows the notebook sessions (lost and stopped) with cells run and a link to the notebook" '
    await waitFor(()=>qa("[data-testid=entry-session]").length>=2);
    const xs=qa("[data-testid=entry-session]").map(x=>norm(x.innerText)); const a=q("[data-testid=entry-session] a");
    return [xs.length>=2 && xs.some(x=>/kernel lost/.test(x)) && xs.some(x=>/stopped/.test(x)) && xs.every(x=>/ran \d+ cell/.test(x)) && /files\?path=run\.ipynb/.test(a?.getAttribute("href")||""), xs.join(" | ").slice(0,200)];'
  shot J-journal-1280
  ;;

G)  # §9b.12/§9b.13: pip that removes a package is refused; a changed line in requirements.txt says "stop and
    # start", and Stop and start goes back through the install step. Runs after J (no kernel), on its own notebook.
  E=$(EXP)
  apiSh POST /experiments/$E/notebooks '{"name":"pipcheck"}' >/dev/null
  C0=$(apiSh GET "/experiments/$E/notebook?path=pipcheck.ipynb" | python3 -c 'import json,sys; print(json.load(sys.stdin)["cells"][0]["id"])')
  apiSh PATCH "/experiments/$E/notebook?path=pipcheck.ipynb" "{\"ops\":[{\"op\":\"set_source\",\"id\":\"$C0\",\"source\":\"!pip3 uninstall -y numpy\"}]}" >/dev/null
  go "/journal/$E/files?path=pipcheck.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1.2
  check G1 "a kernel starts on this Mac (the env from K is installed)" '
    const b=await waitFor(()=>{const x=q("[data-testid=nb-start]"); return x&&!x.disabled?x:null;}); b?.click();
    const ok=await waitFor(()=>kst()==="idle",60000); return [!!ok, kst()];'
  js 'cellEl(0).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  check G2 "!pip3 uninstall is refused in the cell (a fresh kernel is needed); nothing changes" '
    const r=await waitFor(()=>cellEl(0).querySelector("[data-testid=nb-pip]"),30000); const t=outTxt(0);
    return [r?.dataset.state==="refused" && r?.dataset.tone==="warn" && /fresh kernel/.test(t) && /Stop and start/.test(t) && !/Uninstalled|Successfully/.test(t) && kst()==="idle", (r?.dataset.state||"none")+" · "+t.slice(0,140)];'
  check G3 "no notice while requirements.txt is unchanged" 'return [!q("[data-testid=nb-reqs-changed]"), "none"];'
  apiSh PUT /experiments/$E/file '{"path":"requirements.txt","text":"numpy>=1\n"}' >/dev/null
  check G4 "saving a changed line into requirements.txt shows the warn notice: a fresh kernel, Stop and start only" '
    const n=await waitFor(()=>q("[data-testid=nb-reqs-changed]"),15000); const t=norm(n?.innerText);
    return [n?.dataset.state==="fresh" && /changes numpy>=1/.test(t) && /fresh kernel/.test(t) && !!q("[data-testid=nb-stop-start]") && !q("[data-testid=nb-install]"), (n?.dataset.state||"none")+" · "+t.slice(0,120)];'
  shot G-notice-1280
  click '[data-testid=nb-stop-start]'
  check G5 "Stop and start stops the kernel and opens Start on this Mac, with the new env to install first (Start disabled)" '
    const d=await waitFor(()=>q("[data-testid=nb-start-drawer]"),20000); await waitFor(()=>q("[data-testid=env-confirm]"),15000); await waitFor(()=>kst()!=="idle",15000);
    return [!!d && kst()!=="idle" && /This Mac/.test(norm(d?.innerText)) && !!q("[data-testid=env-confirm]") && q("[data-testid=nb-start]").disabled, kst()+" · "+norm(d?.innerText).slice(0,100)];'
  js 'const b=[...document.querySelectorAll("[data-testid=env-confirm] button")].find(x=>/Install/.test(x.innerText)); b?.click(); return b?"ok":"none";' >/dev/null
  H=$(apiSh GET /experiments/$E | python3 -c 'import json,sys; print(json.load(sys.stdin)["nb_env"]["hash"])')
  for i in $(seq 1 120); do st=$(apiSh GET /impl/envs/$H | python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null); [ "$st" = ready ] && break; [ "$st" = failed ] && break; sleep 2; done
  shcheck G6 "the new env installs" $([ "$st" = ready ] && echo 1 || echo 0) "status=$st"
  sleep 1.5
  check G7 "starting again: Idle, and the notice is gone" '
    const b=await waitFor(()=>{const x=q("[data-testid=nb-start]"); return x&&!x.disabled?x:null;},20000); b?.click();
    const ok=await waitFor(()=>kst()==="idle",60000); await sleep(800);
    return [!!ok && !q("[data-testid=nb-reqs-changed]"), kst()+" · notice "+!!q("[data-testid=nb-reqs-changed]")];'
  click '[data-testid=nb-stop]'
  check G8 "stopped again (N and W start from no kernel)" 'await waitFor(()=>kst()==="none",20000); return [kst()==="none", kst()];'
  ;;

Tw)  # T's setup, before its server starts: the hand-built wheels (names that can't exist on PyPI)
  : ${WORK:?}
  (cd $ROOT && uv run python -m tests.backend.fixtures.ppzq_wheels $WORK/wheels) >/dev/null
  shcheck T0 "setup: the ppzq wheels are built in the scratch folder" $(ls $WORK/wheels/ppzq_dep-1.0-py3-none-any.whl >/dev/null 2>&1 && echo 1 || echo 0) "$(ls $WORK/wheels | wc -l | tr -d ' ') wheels"
  ;;

T)  # §9b.13: install into the running kernel (the mock's tabs), offline from $WORK/wheels. Runs after G (no kernel).
  : ${WORK:?}
  E=$(EXP)
  REQ0=$(cat $HOMEDIR/experiments/$E/requirements.txt)
  apiSh POST /experiments/$E/notebooks '{"name":"live"}' >/dev/null
  C0=$(apiSh GET "/experiments/$E/notebook?path=live.ipynb" | python3 -c 'import json,sys; print(json.load(sys.stdin)["cells"][0]["id"])')
  OPS=$(C0=$C0 python3 -c '
import json,os
c0=os.environ["C0"]
src=["import ppzq_dep, os\nprint(\"dep\", ppzq_dep.OK)", "%pip install ppzq-base==1.0", "import ppzq_base\nprint(\"base\", ppzq_base.__version__)", "!ppzq-tool", "%pip install ppzq-dpe", "%pip install ppzq-reg"]
ops=[{"op":"set_source","id":c0,"source":"%pip install ppzq-dep"}]; prev=c0
for i,t in enumerate(src):
    ops.append({"op":"insert","after":prev,"type":"code","id":"t%d"%(i+1),"source":t}); prev="t%d"%(i+1)
print(json.dumps({"ops":ops}))')
  apiSh PATCH "/experiments/$E/notebook?path=live.ipynb" "$OPS" >/dev/null
  go "/journal/$E/files?path=live.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1.2
  check T1 "a kernel starts on this Mac (the env from G is installed)" '
    const b=await waitFor(()=>{const x=q("[data-testid=nb-start]"); return x&&!x.disabled?x:null;}); b?.click();
    const ok=await waitFor(()=>kst()==="idle",60000); return [!!ok, kst()];'
  GEN0=$(sqlite3 "$DB" "select gen from notebook_sessions where notebook='live.ipynb' order by started_at desc limit 1")
  runCell 0
  waitJs 20 'qa(".nb-cell")[0]?.querySelector("[data-testid=nb-pip]")' && js 'window.__ppSpun=!!qa(".nb-cell")[0].querySelector("[data-testid=nb-pip]"); return "ok";' >/dev/null
  waitJs 120 'qa(".nb-cell")[0]?.querySelector("[data-testid=nb-pip][data-state=installed]")'
  check T2 "%pip install ppzq-dep: a spinner while it runs, then ready in this kernel and added to requirements.txt" '
    const spun=window.__ppSpun; const r=cellEl(0).querySelector("[data-testid=nb-pip][data-state=installed]"); const t=outTxt(0);
    return [!!spun && !!r && r.dataset.tone==="good" && /ppzq-dep 1\.0/.test(t) && /ready in this kernel/.test(t) && /added to requirements\.txt/.test(t), t.slice(0,160)];'
  shot T-installed-1280
  runCell 1
  waitJs 30 '/dep True/.test(norm(qa(".nb-cell")[1]?.querySelector("[data-testid=nb-outputs]")?.innerText||""))'
  GEN1=$(sqlite3 "$DB" "select gen from notebook_sessions where notebook='live.ipynb' order by started_at desc limit 1")
  check T2b "the next cell imports it, in the same kernel (no restart)" "
    return [/dep True/.test(outTxt(1)) && '$GEN0'==='$GEN1' && kst()==='idle', outTxt(1)+' · gen $GEN0→$GEN1'];"
  shcheck T2c "requirements.txt has the line" $(grep -qx 'ppzq-dep' $HOMEDIR/experiments/$E/requirements.txt && echo 1 || echo 0) "$(tr '\n' ' ' < $HOMEDIR/experiments/$E/requirements.txt)"
  check T4 "no notice: what the kernel has matches requirements.txt" 'await sleep(800); return [!q("[data-testid=nb-reqs-changed]"), "notice "+!!q("[data-testid=nb-reqs-changed]")];'
  # the Files editor, open on requirements.txt while a live install adds a line
  go "/journal/$E/files?path=requirements.txt"; sleep 2.5
  check T3 "the Files editor shows the installed line" '
    await waitFor(()=>ed() && /ppzq-dep/.test(ed().getValue()),10000); return [/ppzq-dep/.test(ed()?.getValue()||""), norm(ed()?.getValue()||"")];'
  apiSh POST "/experiments/$E/notebook/run?path=live.ipynb" '{"cells":["t6"]}' >/dev/null
  waitJs 120 '/ppzq-reg/.test(window.__ppEditor?.getValue()||"")'
  check T3b "an install while the editor is open: the line appears there without a reload" '
    await waitFor(()=>/ppzq-reg/.test(ed()?.getValue()||""),5000); return [/ppzq-reg/.test(ed()?.getValue()||""), norm(ed()?.getValue()||"")];'
  js 'const e=ed(); e.focus(); const m=e.getModel(); e.setPosition({lineNumber:m.getLineCount(),column:m.getLineMaxColumn(m.getLineCount())}); e.trigger("keyboard","type",{text:"\n# kept"}); return "ok";' >/dev/null
  sleep 2.5
  shcheck T3c "a keystroke after it saves both: the installed lines and what was typed" $(grep -qx 'ppzq-reg' $HOMEDIR/experiments/$E/requirements.txt && grep -qx '# kept' $HOMEDIR/experiments/$E/requirements.txt && grep -qx 'ppzq-dep' $HOMEDIR/experiments/$E/requirements.txt && echo 1 || echo 0) "$(tr '\n' ' ' < $HOMEDIR/experiments/$E/requirements.txt)"
  # the notice: a new line saved into requirements.txt, installed from the notice
  go "/journal/$E/files?path=live.ipynb"; sleep 2.5
  apiSh PUT /experiments/$E/file "{\"path\":\"requirements.txt\",\"text\":$(python3 -c 'import json,sys; t=open(sys.argv[1]).read(); print(json.dumps(t+("" if t.endswith("\n") else "\n")+"ppzq-tool\n"))' $HOMEDIR/experiments/$E/requirements.txt)}" >/dev/null
  check T5 "saving ppzq-tool into requirements.txt: the notice offers Install into this kernel and Stop and start" '
    const n=await waitFor(()=>q("[data-testid=nb-reqs-changed][data-state=new]"),15000); const t=norm(n?.innerText);
    return [!!n && /1 new package/.test(t) && /ppzq-tool/.test(t) && !!q("[data-testid=nb-install]") && !!q("[data-testid=nb-stop-start]"), t.slice(0,140)];'
  shot T-notice-1280
  BUSY=$(js 'q("[data-testid=nb-install]").click();
    return await waitFor(()=>{const n=q("[data-testid=nb-reqs-changed]"); const s=n?.dataset.state; if(s==="installing"||s==="waiting"){const bs=[...n.querySelectorAll("button")]; return s==="waiting" || (bs.length===1 && bs[0].disabled) ? s : null;} return s==="installed"?"fast":null;},15000) || "none";')
  waitJs 120 'q("[data-testid=nb-reqs-changed][data-state=installed]")'
  check T5b "Install: while it runs only the disabled Install button, then the good callout" "
    const done=q('[data-testid=nb-reqs-changed][data-state=installed]');
    return ['$BUSY'!=='none' && !!done && /ppzq-tool/.test(norm(done?.innerText)), '$BUSY · '+norm(done?.innerText).slice(0,100)];"
  shot T-notice-done-1280
  click '[data-testid=nb-reqs-dismiss]'
  check T5c "Dismiss clears it, and no cell gained an output from the notice" '
    await sleep(500); return [!q("[data-testid=nb-reqs-changed]") && outTxt(4)==="", "notice "+!!q("[data-testid=nb-reqs-changed]")];'
  runCell 4
  waitJs 30 '/ppzq-tool ran/.test(norm(qa(".nb-cell")[4]?.querySelector("[data-testid=nb-outputs]")?.innerText||""))'
  check T5d "!ppzq-tool runs (its console script is on the kernel PATH)" '
    await waitFor(()=>/ppzq-tool ran/.test(outTxt(4)),3000); return [/ppzq-tool ran/.test(outTxt(4)), outTxt(4)];'
  # already loaded: a cell imports ppzq_base (2.0, from ppzq-dep), then installs 1.0
  runCell 3
  waitJs 30 '/base 2\.0/.test(norm(qa(".nb-cell")[3]?.querySelector("[data-testid=nb-outputs]")?.innerText||""))'
  runCell 2
  waitJs 120 'qa(".nb-cell")[2]?.querySelector("[data-testid=nb-pip]:not([data-state=running])")'
  check T6 "ppzq_base is already loaded: %pip install ppzq-base==1.0 says restart to use it, with Restart" '
    const r=cellEl(2).querySelector("[data-testid=nb-pip][data-state=restart]"); const t=outTxt(2);
    return [!!r && r.dataset.tone==="warn" && /already loaded/.test(t) && !!cellEl(2).querySelector("[data-testid=nb-pip-restart]"), t.slice(0,160)];'
  shot T-restart-1280
  shcheck T6b "requirements.txt has the pinned line" $(grep -qx 'ppzq-base==1.0' $HOMEDIR/experiments/$E/requirements.txt && echo 1 || echo 0) "$(tr '\n' ' ' < $HOMEDIR/experiments/$E/requirements.txt)"
  js 'cellEl(2).querySelector("[data-testid=nb-pip-restart]").click(); return "ok";' >/dev/null
  waitJs 60 'q("[data-testid=nb-pip][data-state=restarted]") && q("[data-testid=kernel]")?.dataset.status==="idle"'
  runCell 3
  waitJs 30 '/base 1\.0/.test(norm(qa(".nb-cell")[3]?.querySelector("[data-testid=nb-outputs]")?.innerText||""))'
  check T6c "Restart: the card says 1.0 is in use, and importing gives 1.0" '
    await waitFor(()=>/base 1\.0/.test(outTxt(3)),3000); const r=cellEl(2).querySelector("[data-testid=nb-pip]");
    return [r?.dataset.state==="restarted" && r?.dataset.tone==="good" && /ppzq-base 1\.0 is in use/.test(outTxt(2)) && /base 1\.0/.test(outTxt(3)) && !q("[data-testid=nb-pip-restart]"), outTxt(2).slice(0,80)+" · "+outTxt(3)];'
  # a misspelt name
  BEFORE=$(shasum $HOMEDIR/experiments/$E/requirements.txt | cut -c1-12)
  runCell 5
  waitJs 120 'qa(".nb-cell")[5]?.querySelector("[data-testid=nb-pip]:not([data-state=running])")'
  check T8 "a misspelt name: failed, nothing installed" '
    const r=cellEl(5).querySelector("[data-testid=nb-pip][data-state=failed]"); const t=outTxt(5);
    return [!!r && r.dataset.tone==="bad" && /ppzq-dpe/.test(t), t.slice(0,180)];'
  shcheck T8b "requirements.txt is unchanged by the failed install" $([ "$(shasum $HOMEDIR/experiments/$E/requirements.txt | cut -c1-12)" = "$BEFORE" ] && echo 1 || echo 0) "$BEFORE"
  shot T-failed-1280
  # a removed line needs a fresh kernel
  apiSh PUT /experiments/$E/file "{\"path\":\"requirements.txt\",\"text\":$(python3 -c 'import json,sys; print(json.dumps("".join(l for l in open(sys.argv[1]) if not l.startswith("numpy"))))' $HOMEDIR/experiments/$E/requirements.txt)}" >/dev/null
  check T7 "deleting the kernel's numpy line from requirements.txt: the warn notice, Stop and start only" '
    const n=await waitFor(()=>q("[data-testid=nb-reqs-changed][data-state=fresh]"),15000); const t=norm(n?.innerText);
    return [!!n && /no longer lists numpy/.test(t) && !!q("[data-testid=nb-stop-start]") && !q("[data-testid=nb-install]"), t.slice(0,140)];'
  shot T-fresh-1280
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  check T10 "390 px: the notice and the install cards fit, no horizontal page scroll" '
    const n=q("[data-testid=nb-reqs-changed]")?.getBoundingClientRect(); const c=qa("[data-testid=nb-pip]").map(x=>x.getBoundingClientRect().right);
    return [document.documentElement.scrollWidth<=window.innerWidth+1 && !!n && n.right<=window.innerWidth+1 && c.every(r=>r<=window.innerWidth+1), document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot T-fresh-390
  js 'cellEl(2).scrollIntoView(); return "ok";' >/dev/null; sleep 0.5; shot T-cards-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  SID=$(sqlite3 "$DB" "select id from notebook_sessions where notebook='live.ipynb' order by started_at desc limit 1")
  KD=$HOMEDIR/experiments/$E/.paperpath/kernels/$SID
  shcheck T9a "the overlay is in the kernel's folder while it runs" $([ -d $KD/overlay/ppzq_dep ] && echo 1 || echo 0) "$SID"
  click '[data-testid=nb-stop]'
  check T9 "Stop ends the kernel" 'await waitFor(()=>kst()==="none",30000); return [kst()==="none", kst()];'
  sleep 2
  shcheck T9b "and its overlay is gone" $([ -n "$SID" ] && [ ! -e $KD/overlay ] && echo 1 || echo 0) "$KD"
  shcheck T11 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  # later sections start kernels from the env G installed: requirements.txt goes back to G's
  apiSh PUT /experiments/$E/file "{\"path\":\"requirements.txt\",\"text\":$(printf '%s\n' "$REQ0" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')}" >/dev/null
  ;;

H)  # M9b-2b: a kernel on an SSH host; the runner's remote folder is under $WORK, never ~/.paperpath-remote
  : ${WORK:?}
  E=$(EXP)
  (cd $ROOT && uv run python -m tests.backend.fixtures.ppzq_wheels $WORK/wheels) >/dev/null
  UVW=(UV_OFFLINE=1 UV_FIND_LINKS=$WORK/wheels)  # the host's uv: the ppzq wheels, offline (§9b.13)
  (cd $ROOT && uv run python -m tests.backend.fixtures.sshd start $WORK/sshd $UVW) >/dev/null
  BOX=$(apiSh POST /runners/ssh "{\"host\":\"pp-test\",\"name\":\"Box\",\"remote_dir\":\"$WORK/remote\"}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
  shcheck H0 "setup: the test sshd and an SSH runner Box with its folder in the scratch dir" $([ -n "$BOX" ] && [ -f $WORK/sshd/port ] && echo 1 || echo 0) "runner=$BOX port=$(cat $WORK/sshd/port 2>/dev/null)"
  apiSh PUT /experiments/$E/file '{"path":"helper.py","text":"X = 1\n"}' >/dev/null
  apiSh POST /experiments/$E/notebooks '{"name":"remote"}' >/dev/null
  C0=$(apiSh GET "/experiments/$E/notebook?path=remote.ipynb" | python3 -c 'import json,sys; print(json.load(sys.stdin)["cells"][0]["id"])')
  OPS=$(C0=$C0 python3 -c '
import json,os
c0=os.environ["C0"]
print(json.dumps({"ops":[{"op":"set_source","id":c0,"source":"import importlib, helper\nimportlib.reload(helper)\nprint(\"helper\", helper.X)"},
 {"op":"insert","after":c0,"type":"code","id":"h1","source":"import pathlib\npathlib.Path(\"outputs/plot.txt\").write_text(\"ok\")\nprint(\"wrote outputs/plot.txt\")"},
 {"op":"insert","after":"h1","type":"code","id":"h2","source":"%pip install --no-save ppzq-dep"}]}))')
  apiSh PATCH "/experiments/$E/notebook?path=remote.ipynb" "$OPS" >/dev/null
  go "/journal/$E/files?path=remote.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1
  click '[data-testid=nb-machine-ssh]'; sleep 0.8
  check H1 "Start kernel lists This Mac and Box (SSH); picking Box says it's free, copied there, 12 h at most, and Start is on" '
    const d=await waitFor(()=>q("[data-testid=nb-start-drawer]")); const t=norm(d?.innerText); const b=q("[data-testid=nb-machine-ssh]");
    return [/This Mac/.test(t) && /Box \(SSH\)/.test(t) && b?.getAttribute("aria-pressed")==="true" && /Free \(your machine\)/.test(t) && /12 h at most/.test(t) && /Pull outputs/.test(t) && !q("[data-testid=nb-start]").disabled, t.slice(0,200)];'
  shot H-start-1280
  click '[data-testid=nb-start]'
  check H2 "starting on Box: the toolbar names the host and the step it is on" '
    await waitFor(()=>kst()==="starting"||kst()==="idle",10000);
    const m=txt("[data-testid=nb-machine]"); return [/^Box · free/.test(m) && (kst()==="idle" || /…/.test(m)), kst()+" · "+m];'
  waitJs 600 'q("[data-testid=kernel]")?.dataset.status==="idle"'
  check H3 "the kernel is ready on Box (the session env installed there): Push files and Pull outputs are on the toolbar" '
    return [kst()==="idle" && !!q("[data-testid=nb-push]") && !!q("[data-testid=nb-pull]") && /^Box · free/.test(txt("[data-testid=nb-machine]")), kst()+" · "+txt("[data-testid=nb-machine]")];'
  js 'sel(0); cellEl(0).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  check H4 "a cell runs on the host, importing the experiment's own helper.py from the copied folder" '
    await waitFor(()=>/helper 1/.test(outTxt(0)),30000); return [/helper 1/.test(outTxt(0)), outTxt(0)];'
  shot H-ran-1280
  apiSh PUT /experiments/$E/file '{"path":"helper.py","text":"X = 2\n"}' >/dev/null
  click '[data-testid=nb-push]'
  check H5 "Push files sends what changed (helper.py); running the cell again sees it" '
    const t=await waitFor(()=>/Pushed/.test(toastTxt()) && toastTxt(),15000);
    sel(0); cellEl(0).querySelector("[aria-label=\"Run cell\"]").click();
    await waitFor(()=>/helper 2/.test(outTxt(0)),30000);
    return [/helper\.py/.test(t||"") && /helper 2/.test(outTxt(0)), (t||"no toast").slice(0,90)+" · "+outTxt(0)];'
  js 'sel(1); return "ok";' >/dev/null; sleep 0.6
  js 'cellEl(1).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  waitJs 40 '/wrote/.test(norm(qa(".nb-cell")[1]?.querySelector("[data-testid=nb-outputs]")?.innerText||""))'
  click '[data-testid=nb-pull]'
  check H6 "a cell writes outputs/plot.txt on the host; Pull outputs brings it back and says so" '
    const t=await waitFor(()=>/Pulled outputs/.test(toastTxt()) && toastTxt(),15000);
    return [/wrote/.test(outTxt(1)) && /plot\.txt/.test(t||""), outTxt(1)+" · "+(t||"no toast").slice(0,90)];'
  runCell 2
  waitJs 120 'qa(".nb-cell")[2]?.querySelector("[data-testid=nb-pip]:not([data-state=running])")'
  check H6b "%pip install in a cell installs into the host's kernel (§9b.13)" '
    const r=cellEl(2).querySelector("[data-testid=nb-pip]:not([data-state=running])"); const t=outTxt(2);
    return [r?.dataset.state==="installed" && /ppzq-dep 1\.0/.test(t) && /not saved/.test(t), (r?.dataset.state||"none")+" · "+t.slice(0,140)];'
  shcheck H7 "the pulled file is in the experiment's sessions/<id>/outputs/" $(ls $HOMEDIR/experiments/$E/sessions/nbs-*/outputs/plot.txt >/dev/null 2>&1 && echo 1 || echo 0) "$(ls $HOMEDIR/experiments/$E/sessions 2>/dev/null | head -1)"
  # the host goes away (sshd down and the shared connection closed, as a dropped network would)
  (cd $ROOT && uv run python -m tests.backend.fixtures.sshd stop $WORK/sshd)
  ssh -F $WORK/sshd/ssh_config -o ControlPath=/tmp/pp-ssh-$(id -u)/%C -O exit pp-test >/dev/null 2>&1
  waitJs 90 'q("[data-testid=kernel]")?.dataset.status==="unreachable"'
  check H8 "the host stops answering: Can't reach the kernel, with the band saying it may still be running" '
    const b=q("[data-testid=nb-unreachable]"); return [kst()==="unreachable" && /Can.t reach Box/.test(norm(b?.innerText)) && /may still be running/.test(norm(b?.innerText)) && /Can.t reach the kernel/.test(txt("[data-testid=kernel]")) && q("[data-testid=nb-push]")?.disabled, kst()+" · "+norm(b?.innerText).slice(0,100)];'
  shot H-unreachable-1280
  (cd $ROOT && uv run python -m tests.backend.fixtures.sshd start $WORK/sshd $(cat $WORK/sshd/port) $UVW) >/dev/null
  waitJs 60 'q("[data-testid=kernel]")?.dataset.status==="idle"'
  check H9 "the host answers again: the kernel is Idle and the band goes" '
    return [kst()==="idle" && !q("[data-testid=nb-unreachable]") && /helper 2/.test(outTxt(0)), kst()];'
  click '[data-testid=nb-stop]'
  check H10 "Stop ends the kernel on Box" '
    const t=await waitFor(()=>/Kernel stopped/.test(toastTxt()) && toastTxt(),8000);
    await waitFor(()=>kst()==="none",30000); return [kst()==="none" && !!t, kst()+" · "+(t||"no toast")];'
  go /journal/$E; sleep 2
  check H11 "the journal has the Box session: stopped, cells run, and what outputs/ brought back" '
    const x=await waitFor(()=>qa("[data-testid=entry-session]").map(e=>norm(e.innerText)).find(t=>/remote\.ipynb/.test(t)),20000);
    return [!!x && /Box/.test(x) && /stopped/.test(x) && /outputs\/ pulled: plot\.txt/.test(x), (x||"none").slice(0,160)];'
  shot H-journal-1280
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=remote.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1
  check H12 "390 px: the machine choice fits, no horizontal page scroll" '
    await waitFor(()=>q("[data-testid=nb-machines]")); const r=q("[data-testid=nb-machines]").getBoundingClientRect();
    return [document.documentElement.scrollWidth<=window.innerWidth+1 && r.right<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot H-start-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  shcheck H13 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  (cd $ROOT && uv run python -m tests.backend.fixtures.sshd stop $WORK/sshd)
  ;;

P)  # M9b-2c: a kernel on RunPod (the fakes); nothing here talks to RunPod
  : ${WORK:?}
  E=$(EXP)
  mkdir -p $WORK/pods
  (cd $ROOT && uv run python -m tests.backend.fixtures.ppzq_wheels $WORK/wheels) >/dev/null
  (cd $ROOT && uv run python -m tests.backend.fixtures.sshd start $WORK/sshd UV_OFFLINE=1 UV_FIND_LINKS=$WORK/wheels) >/dev/null
  (cd $ROOT && PAPERPATH_DEV=1 nohup uv run paperpath dev fake-runpod $WORK/sshd $WORK/pods --port 7992 >> $WORK/fake.log 2>&1 & echo $! > $WORK/fake.pid)
  for i in $(seq 1 30); do curl -s http://127.0.0.1:7992/__calls >/dev/null && break; sleep 0.5; done
  apiSh PUT /runners/runpod '{"api_key":"rp_fake_test_key","budget":2,"monthly_cap":20}' >/dev/null
  apiSh POST /experiments/$E/notebooks '{"name":"pod"}' >/dev/null
  C0=$(apiSh GET "/experiments/$E/notebook?path=pod.ipynb" | python3 -c 'import json,sys; print(json.load(sys.stdin)["cells"][0]["id"])')
  OPS=$(C0=$C0 python3 -c '
import json,os
print(json.dumps({"ops":[{"op":"set_source","id":os.environ["C0"],"source":"import pathlib\npathlib.Path(\"outputs/pod.txt\").write_text(\"ok\")\nprint(\"on the pod\", 6*7)"},
 {"op":"insert","after":os.environ["C0"],"type":"code","id":"p1","source":"%pip install --no-save ppzq-dep"}]}))')
  apiSh PATCH "/experiments/$E/notebook?path=pod.ipynb" "$OPS" >/dev/null
  shcheck P0 "setup: the test sshd, the fake RunPod on 7992 and its key saved" $(curl -s http://127.0.0.1:7992/__calls >/dev/null && [ -f $WORK/sshd/port ] && echo 1 || echo 0) "port=$(cat $WORK/sshd/port 2>/dev/null)"
  go "/journal/$E/files?path=pod.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1
  click '[data-testid=nb-machine-runpod]'; sleep 0.5
  check P1 "picking RunPod turns Start kernel into the cost confirmation: idle 30 min, at the latest 4 h, bills while on, at most rate × deadline, this month with sessions" '
    const d=await waitFor(()=>q("[data-testid=paid-total]") && q("[data-testid=pc-session]") && q("[role=dialog]"),20000); const t=norm(d?.innerText);
    const total=txt("[data-testid=paid-total]"); const btn=txt("[data-testid=paid-confirm]");
    return [q("[data-testid=nb-machine-runpod]")?.getAttribute("aria-pressed")==="true" && q("#pc-idle")?.value==="30" && q("#pc-deadline")?.value==="240"
      && /bills while it.s on, idle or not/.test(t) && total==="$0.68" && /4 h × \$0\.17\/hr/.test(t) && /live runs and sessions included/.test(t)
      && /allows up to 11 h 45 min/.test(t) && btn==="Start for at most $0.68" && /copied to the pod/.test(t), total+" · "+btn+" · "+t.slice(0,160)];'
  shot P-drawer-1280
  pick '#pc-deadline' 120; sleep 1.5
  check P2 "a 2 h deadline halves the worst case" '
    await waitFor(()=>txt("[data-testid=paid-total]")==="$0.34",10000); return [txt("[data-testid=paid-confirm]")==="Start for at most $0.34", txt("[data-testid=paid-confirm]")];'
  click '[data-testid=paid-confirm]'
  check P3 "starting: the toolbar says RunPod and the step (the pod, then the environment)" '
    await waitFor(()=>kst()==="starting"||kst()==="idle",15000); const m=txt("[data-testid=nb-machine]"); return [/^RunPod/.test(m), kst()+" · "+m];'
  waitJs 600 'q("[data-testid=kernel]")?.dataset.status==="idle"'
  check P4 "ready on the pod: the cost line shows the machine, the cost so far, the time left and the idle limit" '
    const m=txt("[data-testid=nb-machine]"); return [kst()==="idle" && /^RunPod · RTX A4000 · (\$0\.\d\d|<\$0\.01) so far · 1h \d+m left · stops after 30 min idle/.test(m) && !!q("[data-testid=nb-push]"), kst()+" · "+m];'
  shot P-ready-1280
  js 'sel(0); cellEl(0).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  check P5 "a cell runs on the pod" '
    await waitFor(()=>/on the pod 42/.test(outTxt(0)),40000); return [/on the pod 42/.test(outTxt(0)), outTxt(0)];'
  runCell 1
  waitJs 120 'qa(".nb-cell")[1]?.querySelector("[data-testid=nb-pip]:not([data-state=running])")'
  check P5b "%pip install in a cell installs into the pod's kernel (§9b.13)" '
    const r=cellEl(1).querySelector("[data-testid=nb-pip]:not([data-state=running])"); const t=outTxt(1);
    return [r?.dataset.state==="installed" && /ppzq-dep 1\.0/.test(t), (r?.dataset.state||"none")+" · "+t.slice(0,140)];'
  go /runs; sleep 2.5
  check P6 "Runs lists the live session as a notebook on RunPod · RTX A4000, running, with Stop" '
    const r=await waitFor(()=>qa("[data-testid=run-row]").find(x=>/pod\.ipynb/.test(x.innerText)),15000); const t=norm(r?.innerText);
    return [!!r && /notebook/.test(t) && /Notebook/.test(t) && /RunPod · RTX A4000/.test(t) && /running/.test(t) && !!r.querySelector("[data-testid=runs-stop-kernel]"), t.slice(0,180)];'
  shot P-runs-live-1280
  go "/journal/$E/files?path=pod.ipynb"; sleep 2.5
  click '[data-testid=nb-stop]'
  check P7 "Stop ends the kernel (outputs/ pulled, the pod terminated)" '
    const t=await waitFor(()=>/Kernel stopped/.test(toastTxt()) && toastTxt(),10000);
    await waitFor(()=>kst()==="none",60000); return [kst()==="none" && !!t, kst()+" · "+(t||"no toast")];'
  sleep 3
  POD=$(sqlite3 "$DB" "select json_extract(ref_json,'$.pod_id') from notebook_sessions where notebook='pod.ipynb' order by started_at desc limit 1")
  ST=$(curl -s http://127.0.0.1:7992/__calls | python3 -c "import json,sys; print(next((p['status'] for p in json.load(sys.stdin)['pods'] if p['id']=='$POD'),'?'))")
  shcheck P8 "the pod is terminated and outputs/pod.txt came back" $([ "$ST" = TERMINATED ] && ls $HOMEDIR/experiments/$E/sessions/nbs-*/outputs/pod.txt >/dev/null 2>&1 && echo 1 || echo 0) "pod=$POD status=$ST"
  go /runs; sleep 2.5
  check P9 "Runs: the session ended (stopped), with its cost, and RunPod this month counts it" '
    const r=await waitFor(()=>qa("[data-testid=run-row]").find(x=>/pod\.ipynb/.test(x.innerText) && /ended/.test(x.innerText)),15000); const t=norm(r?.innerText);
    return [!!r && /ended \(stopped\)/.test(t) && /(\$0\.\d\d|<\$0\.01)/.test(t) && /RunPod this month/.test(norm(document.body.innerText)), t.slice(0,180)];'
  go /journal/$E; sleep 2
  check P10 "the journal has the pod session: RunPod · RTX A4000, its cost, stopped, outputs/ pulled" '
    const x=await waitFor(()=>qa("[data-testid=entry-session]").map(e=>norm(e.innerText)).find(t=>/pod\.ipynb/.test(t)),20000);
    return [!!x && /RunPod · RTX A4000/.test(x) && /(\$0\.\d\d|<\$0\.01)/.test(x) && /stopped/.test(x) && /pod\.txt/.test(x), (x||"none").slice(0,180)];'
  shot P-journal-1280
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=pod.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1
  click '[data-testid=nb-machine-runpod]'; sleep 2
  check P11 "390 px: the session confirmation fits, no horizontal page scroll" '
    await waitFor(()=>q("[data-testid=pc-session]"),15000); const r=q("[data-testid=paid-confirm]")?.getBoundingClientRect();
    return [document.documentElement.scrollWidth<=window.innerWidth+1 && !!r && r.right<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot P-drawer-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  shcheck P12 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  [ -s "$WORK/fake.pid" ] && { p=$(cat "$WORK/fake.pid"); pkill -TERM -P $p 2>/dev/null; kill -TERM $p 2>/dev/null; : > "$WORK/fake.pid"; }
  (cd $ROOT && uv run python -m tests.backend.fixtures.sshd stop $WORK/sshd)
  ;;

Q)  # M9b-3: a kernel on Modal (FakeModal); nothing here talks to Modal
  : ${WORK:?}
  E=$(EXP)
  mkdir -p $WORK/fake-modal
  apiSh PUT /runners/modal '{"token_id":"ak-fake-test","token_secret":"as-fake-test","budget":2,"monthly_cap":20}' >/dev/null
  apiSh POST /experiments/$E/notebooks '{"name":"sandbox"}' >/dev/null
  C0=$(apiSh GET "/experiments/$E/notebook?path=sandbox.ipynb" | python3 -c 'import json,sys; print(json.load(sys.stdin)["cells"][0]["id"])')
  OPS=$(C0=$C0 python3 -c '
import json,os
print(json.dumps({"ops":[{"op":"set_source","id":os.environ["C0"],"source":"import pathlib\npathlib.Path(\"outputs/sb.txt\").write_text(\"ok\")\nprint(\"in the sandbox\", 6*7)"},
 {"op":"insert","after":os.environ["C0"],"type":"code","id":"q1","source":"%pip install --no-save ppzq-dep"}]}))')
  apiSh PATCH "/experiments/$E/notebook?path=sandbox.ipynb" "$OPS" >/dev/null
  shcheck Q0 "setup: the fake Modal token saved" $(apiSh GET /runners | python3 -c 'import json,sys; print(1 if json.load(sys.stdin)["modal"]["has_token"] else 0)') ""
  go "/journal/$E/files?path=sandbox.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1
  click '[data-testid=nb-machine-modal]'; sleep 0.5
  check Q1 "picking Modal turns Start kernel into the cost confirmation, saying output comes in steps of several seconds and what fits better" '
    const d=await waitFor(()=>q("[data-testid=paid-total]") && q("[data-testid=pc-session]") && q("[role=dialog]"),20000); const t=norm(d?.innerText);
    const lag=txt("[data-testid=nb-modal-lag]"); const btn=txt("[data-testid=paid-confirm]");
    return [q("[data-testid=nb-machine-modal]")?.getAttribute("aria-pressed")==="true" && /steps of several seconds on Modal/.test(lag) && /RunPod, an SSH host or This Mac/.test(lag)
      && /bills while it.s on, idle or not/.test(t) && /copied to Modal/.test(t) && /at most 5 MB/.test(t) && /Modal ends it at its deadline/.test(t) && /^Start for at most \$/.test(btn)
      && /paid · output every few seconds/.test(txt("[data-testid=nb-machine-modal]")), btn+" · "+lag+" · "+t.slice(0,160)];'
  shot Q-drawer-1280
  click '[data-testid=paid-confirm]'
  check Q2 "starting: the toolbar says Modal and the step" '
    await waitFor(()=>kst()==="starting"||kst()==="idle",15000); const m=txt("[data-testid=nb-machine]"); return [/^Modal/.test(m), kst()+" · "+m];'
  waitJs 240 'q("[data-testid=kernel]")?.dataset.status==="idle"'
  check Q3 "ready in the sandbox: the cost line shows Modal, the cost so far and the idle limit; Push and Pull are there" '
    const m=txt("[data-testid=nb-machine]"); return [kst()==="idle" && /^Modal · .*(\$0\.\d\d|<\$0\.01) so far.*stops after 30 min idle/.test(m) && !!q("[data-testid=nb-push]") && !!q("[data-testid=nb-pull]"), kst()+" · "+m];'
  shot Q-ready-1280
  js 'sel(0); cellEl(0).querySelector("[aria-label=\"Run cell\"]").click(); return "ok";' >/dev/null
  check Q4 "a cell runs in the sandbox" '
    await waitFor(()=>/in the sandbox 42/.test(outTxt(0)),60000); return [/in the sandbox 42/.test(outTxt(0)), outTxt(0)];'
  runCell 1
  waitJs 180 'qa(".nb-cell")[1]?.querySelector("[data-testid=nb-pip]:not([data-state=running])")'
  check Q4b "%pip install in a cell installs into the sandbox's kernel, over Modal's stdin (§9b.13)" '
    const r=cellEl(1).querySelector("[data-testid=nb-pip]:not([data-state=running])"); const t=outTxt(1);
    return [r?.dataset.state==="installed" && /ppzq-dep 1\.0/.test(t), (r?.dataset.state||"none")+" · "+t.slice(0,140)];'
  click '[data-testid=nb-pull]'
  check Q5 "Pull outputs brings outputs/sb.txt home" '
    const t=await waitFor(()=>/Pulled outputs\/: sb\.txt/.test(toastTxt()) && toastTxt(),90000); return [!!t, t||toastTxt()];'
  click '[data-testid=nb-stop]'
  check Q6 "Stop ends the kernel (outputs/ pulled, the sandbox ended)" '
    const t=await waitFor(()=>/Kernel stopped/.test(toastTxt()) && toastTxt(),15000);
    await waitFor(()=>kst()==="none",90000); return [kst()==="none" && !!t, kst()+" · "+(t||"no toast")];'
  sleep 3
  TERM=$(sqlite3 "$DB" "select json_extract(ref_json,'$.terminated') is not null from notebook_sessions where notebook='sandbox.ipynb' order by started_at desc limit 1")
  shcheck Q7 "the sandbox is ended and outputs/sb.txt came back" $([ "$TERM" = 1 ] && ls $HOMEDIR/experiments/$E/sessions/nbs-*/outputs/sb.txt >/dev/null 2>&1 && echo 1 || echo 0) "terminated=$TERM"
  go /journal/$E; sleep 2
  check Q8 "the journal has the Modal session: its cost, stopped, outputs/ pulled" '
    const x=await waitFor(()=>qa("[data-testid=entry-session]").map(e=>norm(e.innerText)).find(t=>/sandbox\.ipynb/.test(t)),20000);
    return [!!x && /Modal/.test(x) && /(\$0\.\d\d|<\$0\.01)/.test(x) && /stopped/.test(x) && /sb\.txt/.test(x), (x||"none").slice(0,180)];'
  shot Q-journal-1280
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=sandbox.ipynb"; sleep 2.5
  click '[data-testid=nb-pick]'; sleep 1
  click '[data-testid=nb-machine-modal]'; sleep 2
  check Q9 "390 px: the Modal session confirmation and its lag line fit, no horizontal page scroll" '
    await waitFor(()=>q("[data-testid=pc-session]") && q("[data-testid=nb-modal-lag]"),15000); const r=q("[data-testid=paid-confirm]")?.getBoundingClientRect();
    return [document.documentElement.scrollWidth<=window.innerWidth+1 && !!r && r.right<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot Q-drawer-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  shcheck Q10 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  ;;

N)  # §9b.11, §9.11: rename notebooks and files (the workspace pane's ⋯ menu, and the title pencil)
  E=$(EXP); go "/journal/$E/files?path=main.py"; sleep 2.5
  check N1 "the pane's menu offers Rename on every file but main.py and requirements.txt" '
    const can=async(p)=>{await openMenu(p); const r=!!menuItem("Rename"); await closeMenu(); return r;};
    const r={run:await can("run.ipynb"), untitled:await can("untitled.ipynb"), main:await can("main.py"), req:await can("requirements.txt")};
    return [r.run && r.untitled && !r.main && !r.req, JSON.stringify(r)];'
  check N2 "Rename opens a box in the pane with the name before .ipynb selected" '
    await openMenu("run.ipynb"); menuItem("Rename").click();
    const i=await waitFor(()=>q("[data-testid=file-pane] [data-testid=name-input]"));
    return [!!i && i.value==="run.ipynb" && i.selectionStart===0 && i.selectionEnd===3, (i?.value)+" sel "+i?.selectionStart+"-"+i?.selectionEnd];'
  fill '[data-testid=file-pane] [data-testid=name-input]' "trial"; $AB press Enter >/dev/null 2>&1; sleep 1.5
  check N3 "Enter renames it: the pane shows trial.ipynb and a toast says its history moved" '
    await waitFor(()=>row("trial.ipynb"));
    return [!!row("trial.ipynb") && !row("run.ipynb") && /moved with it/.test(toastTxt()), qa("[data-testid=file-row]").map(r=>r.dataset.path).join(", ")+" · "+toastTxt().slice(0,80)];'
  shcheck N4 "on disk: trial.ipynb, no run.ipynb" $([ -f "$HOMEDIR/experiments/$E/trial.ipynb" ] && [ ! -e "$HOMEDIR/experiments/$E/run.ipynb" ] && echo 1 || echo 0) "files"
  go /journal/$E; sleep 2
  check N5 "the journal's notebook sessions (from J) now link to trial.ipynb" '
    await waitFor(()=>qa("[data-testid=entry-session]").length>=2);
    const hs=qa("[data-testid=entry-session] a").map(a=>a.getAttribute("href")||"").filter(h=>/files\?path=/.test(h));
    const run=hs.filter(h=>/path=(run|trial)\.ipynb/.test(h));  // the pipcheck session (G) is its own
    return [run.length>=2 && run.every(h=>/path=trial\.ipynb/.test(h)), hs.join(" ")];'
  check N5b "the Files card lists trial.ipynb as a notebook opening in the workspace" '
    const a=await waitFor(()=>qa("[data-testid=nb-link]").find(x=>/trial\.ipynb/.test(x.innerText)));
    return [!!a && /\/files\?path=trial\.ipynb/.test(a.getAttribute("href")||""), a?.getAttribute("href")];'
  go "/journal/$E/files?path=main.py"; sleep 2.5
  js 'await openMenu("trial.ipynb"); menuItem("Rename").click(); return "ok";' >/dev/null; sleep 0.5
  fill '[data-testid=file-pane] [data-testid=name-input]' "untitled"; $AB press Enter >/dev/null 2>&1; sleep 1.2
  check N6 "a name that exists is refused under the box, which stays open; nothing moves" '
    const a=await waitFor(()=>q("[data-testid=file-pane] [role=alert]"));
    return [/already exists/.test(norm(a?.innerText)) && !!q("[data-testid=file-pane] [data-testid=name-input]"), norm(a?.innerText)];'
  $AB press Escape >/dev/null 2>&1; sleep 0.6
  check N7 "Esc closes the box and keeps the old name" '
    return [!q("[data-testid=file-pane] [data-testid=name-input]") && !!row("trial.ipynb"), "closed"];'
  shot N-files-1280
  go "/journal/$E/files?path=untitled.ipynb"; sleep 2.5
  click '[aria-label="Rename notebook"]'; sleep 0.5
  fill '[data-testid=name-input]' "explore"; $AB press Enter >/dev/null 2>&1; sleep 1.5
  check N8 "on the notebook page, the title pencil renames it: the URL and title follow, the cells stay" '
    await waitFor(()=>/path=explore\.ipynb/.test(location.search));
    return [/path=explore\.ipynb/.test(location.search) && txt("h1")==="explore.ipynb" && cells().length>=1 && status()==="saved", location.search+" · "+txt("h1")+" · "+cells().length];'
  apiSh POST /experiments/$E/file/rename '{"path":"explore.ipynb","name":"explore-2"}' >/dev/null; sleep 2
  check N9 "renamed elsewhere (another tab, by the API) while open: the page follows and says so" '
    await waitFor(()=>/path=explore-2\.ipynb/.test(location.search));
    return [/path=explore-2\.ipynb/.test(location.search) && txt("h1")==="explore-2.ipynb" && /renamed to explore-2/.test(toastTxt()), location.search+" · "+toastTxt().slice(0,60)];'
  click '[data-testid=nb-add-code]'; sleep 1.2
  js 'return typeIn("# typed after the rename\n");' >/dev/null; sleep 2
  check N10 "typing after the rename saves to the new name" '
    await saved(); return [status()==="saved", status()];'
  shcheck N11 "the edit is in explore-2.ipynb on disk; explore.ipynb is gone" \
    $( [ ! -e "$HOMEDIR/experiments/$E/explore.ipynb" ] && nbjson "$HOMEDIR/experiments/$E/explore-2.ipynb" "1 if 'typed after the rename' in ''.join(''.join(c['source']) for c in nb['cells']) else 0" || echo 0) "disk"
  apiSh POST "/experiments/$E/notebook/kernel?path=trial.ipynb" '{"runner_id":"local"}' >/dev/null
  go "/journal/$E/files?path=trial.ipynb"; sleep 1
  waitJs 60 'q("[data-testid=kernel]")?.dataset.status==="idle"'
  check N12 "a live kernel: the title pencil is off with the reason, and a line says to stop it first" '
    const b=await waitFor(()=>{const x=q("[aria-label=\"Rename notebook\"]"); return x&&x.disabled?x:null;},8000);
    return [!!b && b.disabled && /Stop the kernel first/.test(b.title) && !!q("[data-testid=nb-rename-locked]"), kst()+" disabled="+b?.disabled];'
  check N13 "and in the pane its menu's Rename is off too, saying why" '
    await openMenu("trial.ipynb"); const b=menuItem("Rename"); const r=[!!b && b.disabled && /Stop its kernel/.test(b.title), "disabled="+b?.disabled]; await closeMenu(); return r;'
  R=$(apiSh POST /experiments/$E/file/rename '{"path":"trial.ipynb","name":"other"}')
  shcheck N14 "the server refuses it as well (409, stop it first)" $(echo "$R" | grep -q "stop it first" && echo 1 || echo 0) "$R"
  apiSh POST "/experiments/$E/notebook/kernel/stop?path=trial.ipynb" '{}' >/dev/null; sleep 3
  check N15 "once stopped, Rename is back (pencil and menu)" '
    const t=await waitFor(()=>{const x=q("[aria-label=\"Rename notebook\"]"); return x&&!x.disabled?x:null;},15000);
    await openMenu("trial.ipynb"); const b=menuItem("Rename"); const ok=!!b && !b.disabled; await closeMenu(); return [!!t && ok, "pencil="+!!t+" menu="+ok];'
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=trial.ipynb"; sleep 2.5
  check N16 "390 px: the notebook fills the width, the pane opens as a drawer with its ⋯ menus; no sideways scroll (touch screens show ⋯ always: hover:none)" '
    const closed=!q("[data-testid=file-pane]"); q("[data-testid=pane-toggle]").click(); const pane=await waitFor(()=>q("[data-testid=file-pane]"));
    const m=row("trial.ipynb")?.querySelector("[data-testid=row-more]"); const op=m?getComputedStyle(m).opacity:"none";
    return [closed && !!pane && !!m && document.documentElement.scrollWidth<=window.innerWidth+1, "closed="+closed+" opacity "+op+" · "+document.documentElement.scrollWidth];'
  shot N-files-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  shcheck N17 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  ;;

W)  # layout with the toolbar at 390 px
  E=$(EXP)
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/files?path=run.ipynb"; sleep 2.5
  check W1 "390 px: the kernel toolbar wraps, no horizontal page scroll" '
    return [document.documentElement.scrollWidth<=window.innerWidth+1 && !!q("[data-testid=nb-kernelbar]"), document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot W-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  shcheck W2 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  ;;
esac
