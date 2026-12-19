#!/bin/zsh
# M9b-1a acceptance (docs/phases/M9b.md §9b.1, §9b.5, §9b.6): notebooks as real .ipynb files on their own
# page, edited by cell operations, outputs shown safely, an edit made outside PaperPath kept, and the layout
# at 390 and 1280 px. No kernel yet (M9b-1b). Driven through a real, headed browser.
# Usage: m9b.sh <section>   run order: S F E M O X L
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (the scratch server's data folder), BASE.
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
const saved=()=>waitFor(()=>status()==='saved',8000);"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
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

F)  # + Notebook in the Files card opens the new notebook on its own page
  E=$(EXP); go /journal/$E; sleep 2
  click '[data-testid=new-notebook]'; sleep 2
  check F1 "+ Notebook makes untitled.ipynb and opens its page with one code cell" '
    await waitFor(()=>cells().length);
    return [/\/journal\/exp-[0-9a-f]+\/nb\?path=untitled\.ipynb/.test(location.pathname+location.search) && types()==="code" && /untitled\.ipynb/.test(txt("h1")), location.pathname+location.search+" · "+types()];'
  shcheck F2 "the file on disk is a valid nbformat 4.5 notebook" \
    $(cd $ROOT && uv run python -c "import nbformat,sys; nb=nbformat.read(sys.argv[1],as_version=4); nbformat.validate(nb); print(1 if nb.nbformat_minor>=5 and nb.cells[0].get('id') else 0)" "$HOMEDIR/experiments/$E/untitled.ipynb" 2>/dev/null || echo 0) "validated"
  go /journal/$E; sleep 1.5
  check F3 "the Files card lists it as a notebook link" '
    const a=await waitFor(()=>q("[data-testid=nb-link]")); return [!!a && /untitled\.ipynb/.test(a.innerText), norm(a?.innerText)];'
  ;;

E)  # type in the cell, add a Markdown cell, render it, Shift+Enter makes a new cell
  E=$(EXP); go "/journal/$E/nb?path=untitled.ipynb"; sleep 2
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
  shot E-edit-1280
  ;;

M)  # reorder, change type, delete from the cell toolbar
  E=$(EXP); go "/journal/$E/nb?path=untitled.ipynb"; sleep 2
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
  go "/journal/$E/nb?path=results.ipynb"; sleep 3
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
  go "/journal/$E/nb?path=results.ipynb"; sleep 2.5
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
  go "/journal/$E/nb?path=results.ipynb"; sleep 2.5
  check L1 "390 px: no horizontal page scroll" '
    return [document.documentElement.scrollWidth<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shot L-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 1
  go "/journal/$E/nb?path=results.ipynb"; sleep 2
  check L2 "1280 px: no horizontal page scroll; no page errors" '
    return [document.documentElement.scrollWidth<=window.innerWidth+1, document.documentElement.scrollWidth+" vs "+window.innerWidth];'
  shcheck L3 "no page errors during the run" $([ "$(page_errors)" -eq 0 ] && echo 1 || echo 0) "errors=$(page_errors)"
  shot L-1280
  ;;
esac
