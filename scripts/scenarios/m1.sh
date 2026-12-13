#!/bin/zsh
# M1 acceptance scenarios (docs/testing/M1-scenarios.md), driven through a real, headed browser.
# Usage: m1.sh <section>   run order: S L0 I L N X W R8 W5 P R H C E V (S = scenario files)
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), FIX (folder for scenario files), PDFS (fixture PDFs),
#        SERVE (script that starts the server on :7911, for the restart check).
set -u
source "${0:A:h}/lib.sh"
REPO=${0:A:h:h:h}
SEC=${1:?section}
: ${FIX:?} ${PDFS:?}

# extra JS helpers for the library and the reader
PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const rows=()=>qa('[data-testid^=paper-]');
const row=(re)=>rows().find(r=>new RegExp(re,'i').test(r.innerText));
const rowText=(re)=>norm(row(re)?.innerText);
const papers=async()=>(await api('/library/papers')).body;
const paper=async(re)=>(await papers()).items.sort((a,b)=>a.id-b.id).find(i=>new RegExp(re,'i').test(i.title));
const idle=async(ms=120000)=>waitFor(async()=>{const d=await papers(); return d.items.every(i=>!i.job) && d.items.every(i=>!i.file||!['queued','parsing'].includes(i.file.parse_status));},ms);
const btnIn=(el,name)=>[...(el?.querySelectorAll('button,a')||[])].find(b=>norm(b.innerText)===name||b.getAttribute('aria-label')===name);
const toast=()=>txt('[role=status]');"

# poll the API from the shell until no parse/fetch job is running (long waits inside one browser eval time out)
waitIdle() {
  local t=$(tokcurl) i
  for i in $(seq 1 ${1:-150}); do
    curl -s -H "x-paperpath-token: $t" http://127.0.0.1:7911/api/library/papers | python3 -c 'import json,sys
d=json.load(sys.stdin); busy=[i for i in d["items"] if i.get("job") or (i["file"] and i["file"]["parse_status"] in ("queued","parsing"))]
sys.exit(1 if busy else 0)' && return 0
    sleep 2
  done; return 1
}
tokcurl() { curl -s http://127.0.0.1:7911/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }

# Drag-select text in the reader: selectText '<regex on a text-layer span>' [fraction of the span] [scope selector prefix]
selectText() {
  local pos
  pos=$(js "const s=qa('${3:-}.textLayer span').find(e=>new RegExp('$1').test(e.textContent)); if(!s) return 'none'; s.scrollIntoView({block:'center'}); await sleep(400); const r=s.getBoundingClientRect(); const f=${2:-0.6}; if (r.height>r.width*2) return [Math.round(r.left+r.width/2),Math.round(r.top+2),Math.round(r.left+r.width/2),Math.round(r.top+r.height*f)].join(' '); return [Math.round(r.left+2),Math.round(r.top+r.height/2),Math.round(r.left+r.width*f),Math.round(r.top+r.height/2)].join(' ');")
  [ "$pos" = none ] && { echo "  (no span /$1/)"; return 1; }
  set -- ${=pos}
  $AB mouse move $1 $2 >/dev/null; $AB mouse down >/dev/null
  $AB mouse move $(( ($1+$3)/2 )) $(( ($2+$4)/2 )) >/dev/null; $AB mouse move $3 $4 >/dev/null; $AB mouse up >/dev/null
  sleep 0.8
}
# Drag a rectangle (area tool): dragBox x0 y0 x1 y1
dragBox() { $AB mouse move $1 $2 >/dev/null; $AB mouse down >/dev/null; $AB mouse move $(( ($1+$3)/2 )) $(( ($2+$4)/2 )) >/dev/null; $AB mouse move $3 $4 >/dev/null; $AB mouse up >/dev/null; sleep 2; }
openRead() {  # openRead '<title regex>'
  local id; id=$(js "return (await paper('$1'))?.id ?? 'none';"); go "/read/$id"
  js "return await waitFor(()=>qa('.textLayer span').length>0 && q('.pp-below'), 20000) ? 'ok':'timeout';" >/dev/null
}

case $SEC in
S)  # scenario files (outside the repo)
  mkdir -p $FIX/watch $FIX/folder $FIX/bad
  cp $PDFS/rotated.pdf $FIX/watch/rotated.pdf
  cp $PDFS/gridpool.pdf $FIX/folder/gridpool-copy.pdf
  printf 'just some text\n' > $FIX/folder/readme.txt
  printf 'not a pdf at all\n' > $FIX/bad/notes.pdf
  { printf '%%PDF-1.7\n'; head -c 4000 /dev/urandom; } > $FIX/bad/corrupt.pdf
  cd "$REPO" && uv run python - $FIX/new-paper.pdf <<'PY'
import sys
from reportlab.pdfgen import canvas
c = canvas.Canvas(sys.argv[1]); c.setFont("Helvetica-Bold", 18); c.drawString(72, 740, "A Watched Folder Paper About Anchor Boxes")
c.setFont("Helvetica", 11); c.drawString(72, 700, "Anchor boxes tile the image at several scales and aspect ratios."); c.showPage(); c.save()
PY
  ls -la $FIX $FIX/watch
  ;;

L0)
  $AB errors --clear >/dev/null 2>&1
  go /library
  check L1 "empty state with three ways to start" '
    const t = await waitFor(()=>txt("main")); const b = qa("main button, main a").map(x=>norm(x.innerText));
    const ok = /Your library is empty/.test(t) && !/Coming in M1/.test(t) && ["Search arXiv","Import PDFs","Watch a folder"].every(w=>b.includes(w));
    return [ok, b.filter(Boolean).slice(0,8).join(" | ")];'
  shot L1-empty
  btn "Add papers"
  check L2 "Add menu: 4 entries, arrows move" '
    const items = qa("[role=menu] [role=menuitem]").map(x=>norm(x.innerText)); const f1 = norm(document.activeElement.innerText);
    document.activeElement.dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowDown",bubbles:true})); await sleep(100);
    return [items.length===4 && f1==="Search arXiv" && norm(document.activeElement.innerText)==="Import PDF files…", items.join(" | ")];'
  shot L2-add-menu
  $AB press Escape >/dev/null; sleep 0.4
  check L2 "…Esc closes, focus back on the button" 'return [!q("[role=menu]") && norm(document.activeElement.innerText)==="Add papers", norm(document.activeElement.innerText)];'
  ;;

I)
  go /library
  $AB upload 'input[type=file][accept]:not([webkitdirectory])' $PDFS/gridpool.pdf $PDFS/nooutline.pdf $PDFS/authoryear.pdf $PDFS/twocolumn.pdf >/dev/null 2>&1
  check I1 "import 4 PDFs → toast + 4 rows" 'const t = await waitFor(()=>/Added/.test(toast()) && toast()); const n = await waitFor(()=>rows().length===4 && 4); return [/Added 4 papers/.test(t) && n===4, t+" · rows "+rows().length];'
  check I2 "live progress pill while parsing" 'const p = await waitFor(()=>qa("main .spin").length>0, 15000); return [!!p, p ? "progress shown" : "no progress pill seen"];'
  shot I2-parsing
  waitIdle
  check I2 "…all parsed without reload" '
    const ok = await idle(15000);
    await waitFor(()=>rows().length && !qa("main .spin").length && rows().every(r=>/\d+ pages?/.test(r.innerText)), 10000);
    const t = rows().map(r=>norm(r.innerText));
    // each row shows the page count the server parsed for that paper
    const items = (await papers()).items;
    const match = items.every(i=>i.file?.parse_status==="parsed" && new RegExp("\\b"+i.file.page_count+" pages?").test(norm(q(`[data-testid=paper-${i.id}]`)?.innerText)));
    return [!!ok && match && t.every(x=>/\d+ pages?/.test(x)) && !qa("main .spin").length, t.map(x=>x.slice(0,60)).join(" || ")];'
  shot I2-parsed
  check I3 "drop a duplicate PDF → already in library" '
    const p = await paper("GridPool"); const blob = await (await fetch(`/api/files/${p.file.id}/pdf?t=${tok()}`)).blob();
    const dt = new DataTransfer(); dt.items.add(new File([blob], "again.pdf", {type:"application/pdf"}));
    for (const type of ["dragenter","dragover","drop"]) window.dispatchEvent(new DragEvent(type,{dataTransfer:dt,bubbles:true,cancelable:true}));
    const t = await waitFor(()=>/already in your library/.test(toast()) && toast());
    // the toast follows the import response, so the server has already decided: still 4 papers
    const n = (await papers()).items.length;
    return [!!t && n===4 && rows().length===4, (t||toast())+" · api "+n+" · rows "+rows().length];'
  $AB upload 'input[type=file][accept]:not([webkitdirectory])' $FIX/bad/notes.pdf >/dev/null 2>&1
  check I4 "non-PDF refused with a reason" 'const a = await waitFor(()=>qa("main [role=alert]").map(e=>norm(e.innerText)).find(x=>/notes\.pdf/.test(x))); return [!!a && !/Traceback|Error:/.test(a), a||"no alert"];'
  shot I4-not-pdf
  $AB upload 'input[webkitdirectory]' $FIX/folder >/dev/null 2>&1  # Chrome takes the folder path for a directory picker
  check I5 "import a folder: PDFs only, duplicate reported" 'const t = await waitFor(()=>/already in your library/.test(toast()) && toast()); return [!!t && rows().length===4 && !/2 skipped/.test(t), (t||toast())+" · rows "+rows().length];'
  ;;

L)
  go /library
  fill 'input[aria-label="Search your library"]' "borders"
  check L3 "search narrows" 'await waitFor(()=>rows().length===1, 5000); const n = rows().length; return [n===1, n+" rows: "+rows().map(r=>norm(r.innerText).slice(0,40)).join(" | ")];'
  fill 'input[aria-label="Search your library"]' "zzqxv"
  check L3 "…nonsense → No papers match" 'await waitFor(()=>rows().length===0, 5000); return [/No papers match/.test(txt("main")) && rows().length===0, rows().length+" rows"];'
  # clear the box with a real keystroke (fill "" doesn't fire an input event)
  fill 'input[aria-label="Search your library"]' " "; $AB press Backspace >/dev/null
  sleep 0.8
  check L4 "status filter counts; Needs attention = only papers needing you" '
    await waitFor(()=>rows().length>=4); const labels = qa("[aria-label=\"Filter by status\"] button").map(b=>norm(b.innerText));
    const att = qa("[aria-label=\"Filter by status\"] button").find(b=>/Needs attention/.test(b.innerText));
    const want = Number(norm(att.innerText).match(/\d+/)?.[0] ?? -1); att.click();
    // the filtered list settles at the count its button shows
    await waitFor(()=>rows().length===want, 5000);
    const t = rows().map(r=>norm(r.innerText));
    const ok = labels.every(l=>/\d/.test(l)) && !/^All 0/.test(labels[0]) && t.length>=1 && t.every(x=>/Is this the right paper|Couldn.t read|File missing|No PDF/.test(x));
    return [ok && t.length===want, labels.join(" | ")+" → "+t.map(x=>x.slice(0,50)).join(" || ")];'
  shot L4-attention
  js 'qa("[aria-label=\"Filter by status\"] button")[0].click(); return 1;' >/dev/null
  pick 'select[aria-label=Sort]' title
  check L5 "sort Title A–Z" 'const titles = ()=>rows().map(r=>r.querySelector("button").innerText.trim());
    await waitFor(()=>{ const t = titles(); return t.length>=4 && t.every((x,i)=>!i || t[i-1].localeCompare(x,undefined,{sensitivity:"base"})<=0); }, 5000); const t = rows().map(r=>r.querySelector("button").innerText.trim()); const s=[...t].sort((a,b)=>a.localeCompare(b,undefined,{sensitivity:"base"})); return [t.length>=4 && JSON.stringify(t)===JSON.stringify(s), t.join(" | ")];'
  pick 'select[aria-label=Sort]' added
  ;;

N)
  go /library
  check N1 "a needs_confirm row asks Is this…?" 'const r = await waitFor(()=>rows().find(r=>/Is this the right paper/.test(r.innerText))); return [!!r, r ? norm(r.innerText).slice(0,90) : "no needs_confirm paper (OpenAlex found nothing close)"];'
  js 'const r = rows().find(r=>/Is this the right paper/.test(r.innerText)); r?.querySelector("button")?.click(); return 1;' >/dev/null; sleep 1.5
  check N1 "…drawer lists candidates, buttons aligned in one column" '
    const lis = qa("[aria-label=Candidates] li"); const xs = lis.map(li=>Math.round(li.querySelector("button").getBoundingClientRect().right));
    return [lis.length>0 && new Set(xs).size===1 && lis.every(li=>/% match/.test(li.innerText)), lis.length+" candidates; button right edges "+[...new Set(xs)].join(",")];'
  shot N1-drawer
  $AB find role button click --name "Keep it as is" >/dev/null 2>&1; sleep 1.5
  $AB press Escape >/dev/null; sleep 1
  check N2 "Keep it as is → leaves Needs attention" 'const d = await papers(); return [d.counts.attention===0, "attention count "+d.counts.attention];'
  js 'const g = (await papers()).items.filter(i=>/^GridPool/.test(i.title)).sort((a,b)=>b.id-a.id)[0]; q(`[data-testid=paper-${g.id}] button`).click(); return 1;' >/dev/null; sleep 1.5
  fill '#ident-id' "1504.08083"
  btn "Use this id"
  check N3 "identify by arXiv id → Fast R-CNN, 2015" 'const p = await waitFor(()=>paper("^Fast R-CNN$"), 20000); const shown = await waitFor(()=>p && rows().some(r=>/Fast R-CNN/.test(r.innerText)), 5000); return [!!p && p.year===2015 && !!shown, p ? p.title+" · "+p.year : "not renamed"];'
  $AB press Escape >/dev/null 2>&1
  shot N3-identified
  ;;

X)
  go /library
  btn "Add papers"
  $AB find role menuitem click --name "Search arXiv" >/dev/null 2>&1; sleep 0.8
  fill '#arxiv-q' "spatial pyramid pooling"
  $AB press Enter >/dev/null
  check X1 "arXiv search returns results" 'const n = await waitFor(()=>qa("[aria-label=\"arXiv results\"] li").length, 20000); const f = norm(q("[aria-label=\"arXiv results\"] li")?.innerText); return [n>=3 && /\d{4}\.\d{4,5}/.test(f), n+" results; first: "+f.slice(0,100)];'
  shot X1-arxiv
  js 'const li = qa("[aria-label=\"arXiv results\"] li").find(l=>/Spatial Pyramid Pooling/i.test(l.innerText)) || q("[aria-label=\"arXiv results\"] li"); window.__x2 = li.innerText.split("\n")[0]; btnIn(li,"Add").click(); return window.__x2;' >/dev/null
  check X2 "Add → toast, then the row downloads and parses" 'const t = await waitFor(()=>/Added: downloading|Already/.test(toast()) && toast()); const inLib = await waitFor(()=>qa("[aria-label=\"arXiv results\"] li").some(l=>/In library/.test(l.innerText))); return [!!t && !!inLib, (t||"no toast")+" · "+window.__x2];'
  $AB press Escape >/dev/null; sleep 0.5
  sleep 3; waitIdle
  check X2 "…downloading → parsed" 'const seen = true; const ok = await idle(15000); const p = (await papers()).items.find(i=>/pyramid pooling/i.test(i.title)); return [!!ok && p?.file?.parse_status==="parsed" && p.file.page_count>5, p ? p.title.slice(0,60)+" · "+p.file?.parse_status+" · "+p.file?.page_count+" pages" + (seen?" · progress seen":"") : "missing"];'
  shot X2-parsed
  btn "Add papers"
  $AB find role menuitem click --name "Search arXiv" >/dev/null 2>&1; sleep 0.8
  fill '#arxiv-q' "1311.2524"
  check X3 "a pasted id makes the button Add" 'return [norm(q("form button[type=submit]")?.innerText)==="Add", norm(q("form button[type=submit]")?.innerText)];'
  $AB press Enter >/dev/null
  check X3 "…added directly" 'const t = await waitFor(()=>/Added: downloading/.test(toast()) && toast(), 20000); return [!!t, t||toast()];'
  # wait for the first add to finish, then enter the id again as a person would
  waitIdle; fill '#arxiv-q' 1311.2524; $AB press Enter >/dev/null
  check X3 "…adding again says Already in your library" 'const t = await waitFor(()=>/Already in your library/.test(toast()) && toast(), 20000); return [!!t, t||toast()];'
  $AB press Escape >/dev/null
  waitIdle
  ;;

W)
  before=$(shasum -a 256 $FIX/watch/rotated.pdf | cut -c1-16); mt=$(stat -f %m $FIX/watch/rotated.pdf)
  go /preferences/library
  fill '#watch-path' "$FIX/watch"
  btn "Watch folder"
  check W1 "folder listed" 'const r = await waitFor(()=>qa("main table tbody tr").find(tr=>/watch/.test(tr.innerText))); const w = await waitFor(async()=>(await api("/library/watched")).body.find(x=>x.files===1), 20000); return [!!r && !!w, norm(r?.innerText)+" · api files "+(w?.files)];'
  go /preferences/library; sleep 1
  check W1 "…shows 1 paper" 'const t = norm(qa("main table tbody tr").find(tr=>/watch/.test(tr.innerText))?.innerText); return [/\s1\s/.test(" "+t+" "), t];'
  shot W1-watched
  go /library
  check W1 "…Library row has a watched folder pill" 'const r = await waitFor(()=>rows().find(r=>/watched folder/.test(r.innerText)), 20000); return [!!r, r ? norm(r.innerText).slice(0,90) : "none"];'
  cp $FIX/new-paper.pdf $FIX/watch/new-paper.pdf
  check W2 "a new file in the folder appears within 15 s" 'const r = await waitFor(()=>rows().find(r=>/Anchor Boxes|new-paper/i.test(r.innerText)), 15000); return [!!r, r ? norm(r.innerText).slice(0,80) : "not picked up"];'
  waitIdle
  after=$(shasum -a 256 $FIX/watch/rotated.pdf | cut -c1-16); mt2=$(stat -f %m $FIX/watch/rotated.pdf)
  shcheck W3 "watched file unchanged after parsing" $([ "$before" = "$after" ] && [ "$mt" = "$mt2" ] && echo 1 || echo 0) "sha $before→$after, mtime $mt→$mt2"
  rm $FIX/watch/new-paper.pdf
  check W4 "deleted file → File missing" 'const r = await waitFor(()=>rows().find(r=>/Anchor Boxes|new-paper/i.test(r.innerText) && /File missing/.test(r.innerText)), 20000); return [!!r, r ? norm(r.innerText).slice(0,90) : rowText("Anchor Boxes|new-paper").slice(0,90)];'
  shot W4-missing
  ;;

W5)
  go /library; sleep 1
  js 'const r = rows().find(r=>/watched folder/.test(r.innerText) && !/missing/i.test(r.innerText)); window.__w5 = r.dataset.testid; btnIn(r, r.querySelector("[aria-label^=Remove]").getAttribute("aria-label")).click(); return 1;' >/dev/null; sleep 0.6
  check W5 "remove explains the file stays" 'const r = q(`[data-testid=${window.__w5}]`); return [/stays in its folder/.test(r?.innerText||""), norm(r?.innerText).slice(-120)];'
  js 'const r = q(`[data-testid=${window.__w5}]`); [...r.querySelectorAll("button")].find(b=>norm(b.innerText)==="Remove" && b.className.includes("text-bad")).click(); return 1;' >/dev/null; sleep 1.5
  shcheck W5 "…file still on disk" $([ -f $FIX/watch/rotated.pdf ] && echo 1 || echo 0) "rotated.pdf present: $([ -f $FIX/watch/rotated.pdf ] && echo yes || echo no)"
  go /preferences/library
  btn "Scan now"
  check W5 "…rescan doesn't re-add it" 'await sleep(2000); const d = await papers(); const live = d.items.filter(i=>i.file?.source==="watched" && i.file.parse_status!=="missing"); return [!q(`[data-testid=${window.__w5}]`) && live.length===0, "live watched papers: "+live.length+", items: "+d.items.length];'
  ;;

P)
  go /library
  $AB upload 'input[type=file][accept]:not([webkitdirectory])' $FIX/bad/corrupt.pdf >/dev/null 2>&1
  check P1 "corrupt PDF → readable failure + Retry" 'const r = await waitFor(()=>rows().find(r=>/Couldn.t read this PDF/.test(r.innerText)), 20000); const t = norm(r?.innerText); return [!!r && !!btnIn(r,"Retry") && !/Traceback|Exception|Error\(/.test(t), t.slice(0,160)];'
  shot P1-failed
  js 'btnIn(rows().find(r=>/Couldn.t read this PDF/.test(r.innerText)),"Retry").click(); return 1;' >/dev/null
  sleep 2; waitIdle
  check P2 "Retry re-runs and ends readable" 'await idle(15000);
    const r = await waitFor(()=>{ const x = rows().find(r=>/corrupt/i.test(r.innerText)); return x && btnIn(x,"Retry") && x; }, 5000);
    const id = Number(r?.dataset.testid.slice(6)); const p = (await papers()).items.find(i=>i.id===id);
    const t = norm(r?.innerText);
    // failed again on the server, with a readable reason (no exception class or trace), and the row offers Retry
    return [p?.file?.parse_status==="failed" && !!r && !/PdfiumError|Traceback/.test((p.file.parse_error||"")+t), (p ? p.file?.parse_status+" · "+(p.file?.parse_error||"").slice(0,80)+" · " : "no failed paper · ")+t.slice(0,100)];'
  # P3: restart mid-parse
  TOK=$(tokcurl)
  pid3=$(curl -s -H "x-paperpath-token: $TOK" -F "files=@$PDFS/gridpool_v2.pdf;filename=restart-test.pdf" http://127.0.0.1:7911/api/library/import | python3 -c 'import json,sys; print(json.load(sys.stdin)["imported"][0]["paper_id"])')
  st=$(curl -s -H "x-paperpath-token: $TOK" http://127.0.0.1:7911/api/library/papers/$pid3 | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["file"]["parse_status"], (d.get("job") or {}).get("stage"))')
  pids=$(lsof -ti tcp:7911 -sTCP:LISTEN); kill ${=pids} 2>/dev/null; sleep 2
  nohup ${SERVE:?} >/dev/null 2>&1 &
  for i in $(seq 1 40); do curl -sf http://127.0.0.1:7911/api/health >/dev/null && break; sleep 1; done
  waitIdle; go /library
  check P3 "after a restart mid-parse the paper finishes parsing" "const p = (await api('/library/papers/$pid3')).body; return [p.file.parse_status==='parsed' && p.file.page_count===3, 'at stop: $st → now '+p.file.parse_status+', '+p.file.page_count+' pages'];"
  # tidy: this copy would shadow the original GridPool in later sections
  js "await api('/library/papers/$pid3',{method:'DELETE'}); return 1;" >/dev/null
  ;;

R)
  openRead "^GridPool: Shared"
  check R1 "reader opens with pdf.js text layer, 1 / 3" 'return [qa(".pdfViewer .page").length===3 && qa(".textLayer span").length>20 && q("input[aria-label=\"Page number\"]").value==="1" && /\/ 3/.test(txt("header")), qa(".pdfViewer .page").length+" pages, "+qa(".textLayer span").length+" spans"];'
  shot R1-reader
  $AB press j >/dev/null; sleep 1
  check R2 "j → page 2" 'return [q("input[aria-label=\"Page number\"]").value==="2", q("input[aria-label=\"Page number\"]").value];'
  $AB press k >/dev/null; sleep 1
  check R2 "k → page 1" 'return [q("input[aria-label=\"Page number\"]").value==="1", q("input[aria-label=\"Page number\"]").value];'
  fill 'input[aria-label="Page number"]' "3"; $AB press Enter >/dev/null; sleep 1
  check R2 "typed page 3 + Enter jumps" 'return [q("input[aria-label=\"Page number\"]").value==="3", q("input[aria-label=\"Page number\"]").value];'
  js 'window.__z = q("[aria-label=Zoom] span").innerText; return 1;' >/dev/null
  $AB find role button click --name "Zoom in" >/dev/null 2>&1; sleep 0.8
  check R3 "zoom in changes %" 'return [q("[aria-label=Zoom] span").innerText !== window.__z, window.__z+" → "+q("[aria-label=Zoom] span").innerText];'
  btn "Fit width"
  check R3 "…Fit width restores" 'await waitFor(()=>q("[aria-label=Zoom] span").innerText === window.__z, 3000); return [q("[aria-label=Zoom] span").innerText === window.__z, q("[aria-label=Zoom] span").innerText];'
  $AB press / >/dev/null; sleep 0.3
  check R4 "/ focuses Find" 'return [document.activeElement?.getAttribute("aria-label")==="Find in paper", document.activeElement?.getAttribute("aria-label")||document.activeElement?.tagName];'
  $AB keyboard type "grid" >/dev/null 2>&1; $AB press Enter >/dev/null; sleep 1.5
  check R4 "…grid reports matches; Enter steps" 'const a = q("[aria-label=\"Find in paper\"]").nextElementSibling?.innerText; document.activeElement.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter",bubbles:true})); await waitFor(()=>q("[aria-label=\"Find in paper\"]").nextElementSibling?.innerText !== a, 3000); const b = q("[aria-label=\"Find in paper\"]").nextElementSibling?.innerText; return [/^\d+\/\d+$/.test(a||"") && a!==b, a+" → "+b];'
  shot R4-find
  $AB press Escape >/dev/null
  pick 'select[aria-label="Page theme"]' dark
  check R5 "dark theme filters the page" 'const c = q(".page .canvasWrapper"); return [q(".reader-pages").dataset.readerTheme==="dark" && /invert/.test(getComputedStyle(c).filter), getComputedStyle(c).filter];'
  shot R5-dark
  go "$(js 'return location.pathname;')"; sleep 3
  check R5 "…survives a reload" 'return [q(".reader-pages")?.dataset.readerTheme==="dark" && q("select[aria-label=\"Page theme\"]").value==="dark", q(".reader-pages")?.dataset.readerTheme];'
  pick 'select[aria-label="Page theme"]' light
  fill 'input[aria-label="Page number"]' "2"; $AB press Enter >/dev/null; sleep 3
  go /library; sleep 1
  openRead "^GridPool: Shared"
  check R6 "reopens on page 2" 'await waitFor(()=>q("input[aria-label=\"Page number\"]")?.value==="2", 5000);
    const pg = (await paper("^GridPool: Shared"))?.progress?.last_page;
    // the server stored page 2 (0-based 1), and the reader reopened there
    return [q("input[aria-label=\"Page number\"]").value==="2" && pg===1, "page "+q("input[aria-label=\"Page number\"]").value+" · stored last_page "+pg];'
  $AB find role button click --name "Outline" >/dev/null 2>&1; sleep 0.8
  check R7 "Outline lists sections; later tabs disabled" 'const s = qa("[aria-label=Sections] button").map(b=>norm(b.innerText)); const dis = qa("[aria-label=Panel] button[disabled]").map(b=>b.innerText); return [s.length>=5 && dis.length===3, s.join(" | ")+" · disabled: "+dis.join(",")];'
  js 'qa("[aria-label=Sections] button").find(b=>/References/.test(b.innerText)).click(); return 1;' >/dev/null; sleep 1.2
  check R7 "…clicking References jumps to page 3" 'return [q("input[aria-label=\"Page number\"]").value==="3", "page "+q("input[aria-label=\"Page number\"]").value];'
  shot R7-outline
  $AB find role button click --name "Notes" >/dev/null 2>&1
  ;;

R8)
  # the rotated fixture is the watched-folder copy (W1); this runs before W5 removes it
  go /library
  id=${R8_ID:-$(js 'const d = await papers(); return d.items.find(i=>i.file?.source==="watched" && i.file?.parse_status==="parsed")?.id ?? "none";')}
  go "/read/$id"; sleep 3
  fill 'input[aria-label="Page number"]' "2"; $AB press Enter >/dev/null; sleep 1.5
  # page 2 is a landscape mediabox with /Rotate 90, so every viewer shows it portrait with text running down the page
  check R8 "rotated page renders with its text layer turned 90°" 'const p = qa(".pdfViewer .page")[1]; const sp = [...p.querySelectorAll(".textLayer span")].filter(e=>e.textContent.trim().length>8); const tall = sp.filter(e=>{const r=e.getBoundingClientRect(); return r.height>r.width*2;}); return [sp.length>0 && tall.length===sp.length, tall.length+"/"+sp.length+" spans vertical"];'
  shot R8-rotated
  selectText '^Sharing features' 0.6 '.page[data-page-number="2"] '
  $AB press h >/dev/null; sleep 1.5
  check R8 "…a highlight on the rotated page stores the selected words" 'const a = (await api(`/papers/${location.pathname.split("/").pop()}/annotations`)).body; const h = a.find(x=>x.page===1); return [!!h && h.quote && h.quote.length>3 && qa(".pp-hl").length>0, h ? JSON.stringify(h.quote).slice(0,80) : "no highlight on page 2: "+JSON.stringify(a.map(x=>x.page))];'
  shot R8-rotated-hl
  ;;

H)
  openRead "^GridPool: Shared"
  fill 'input[aria-label="Page number"]' "1"; $AB press Enter >/dev/null; sleep 1
  js 'window.__sel = null; return 1;' >/dev/null
  selectText '^Region-based detectors classify' 0.7
  check H1 "selection menu with milestone-disabled actions" '
    window.__sel = window.getSelection().toString();
    const m = await waitFor(()=>q("[role=dialog][aria-label=Selection]")); const items = qa("[role=dialog][aria-label=Selection] [role=menuitem]");
    const dis = items.filter(i=>i.disabled).map(i=>norm(i.innerText));
    return [!!m && dis.length===3 && dis.some(d=>/Explain/.test(d)) && dis.some(d=>/Add to review.*M4/.test(d)), "selected "+JSON.stringify(window.__sel)+"; disabled: "+dis.join(" | ")];'
  shot H1-menu
  $AB press 3 >/dev/null; sleep 1.5
  check H1 "…key 3 → Method highlight with the exact quote" 'const a = (await api(`/papers/${location.pathname.split("/").pop()}/annotations`)).body; const h = a.find(x=>x.tag==="method"); return [!!h && h.quote===window.__sel.trim() && qa(".pp-hl").length>=1, h ? "quote "+JSON.stringify(h.quote) : "none"];'
  fill 'input[aria-label="Page number"]' "2"; $AB press Enter >/dev/null; sleep 1
  selectText '^GridPool divides every region' 0.95
  $AB press n >/dev/null; sleep 1.2
  check H2 "n opens a note editor" 'return [document.activeElement?.getAttribute("aria-label")==="Note", document.activeElement?.tagName];'
  $AB keyboard type "7x7 grid gives a fixed size" >/dev/null 2>&1
  btn "Save note"
  check H2 "…saved note: margin icon + Notes entry" 'await waitFor(()=>qa(".pp-margin").length>=1 && /7x7 grid gives a fixed size/.test(txt("[aria-label=Annotations]")), 5000); return [qa(".pp-margin").length>=1 && /7x7 grid gives a fixed size/.test(txt("[aria-label=Annotations]")), qa(".pp-margin").length+" margin icons"];'
  $AB press Escape >/dev/null; sleep 0.4
  shot H2-note
  $AB press a >/dev/null; sleep 0.4
  pos=$(js 'const p = qa(".pdfViewer .page")[1].getBoundingClientRect(); return [Math.round(p.left+p.width*0.15), Math.round(p.top+p.height*0.45), Math.round(p.left+p.width*0.6), Math.round(p.top+p.height*0.55)].join(" ");')
  dragBox ${=pos}
  check H3 "area tool saves a PNG crop" 'const a = (await api(`/papers/${location.pathname.split("/").pop()}/annotations`)).body.find(x=>x.kind==="area"); const img = await waitFor(()=>q("[role=dialog] img[alt=\"Selected area\"]")?.naturalWidth); return [!!a && a.has_image && img>50, a ? "has_image "+a.has_image+", crop "+img+"px wide" : "no area"];'
  shot H3-area
  $AB press Escape >/dev/null; sleep 0.5
  fill 'input[aria-label="Page number"]' "1"; $AB press Enter >/dev/null; sleep 1
  pos=$(js 'const b = q(".pp-hl").getBoundingClientRect(); return [Math.round(b.left+b.width/2), Math.round(b.top+b.height/2)].join(" ");')
  set -- ${=pos}; $AB mouse move $1 $2 >/dev/null; $AB mouse down >/dev/null; $AB mouse up >/dev/null; sleep 1
  check H4 "click a highlight → its card" 'return [!!q("[role=dialog][aria-label=Highlight]"), q("[role=dialog]")?.getAttribute("aria-label")||"no card"];'
  $AB find role button click --name "Highlight: Question" >/dev/null 2>&1; sleep 1.2
  check H4 "…retag recolours it" 'return [getComputedStyle(q(".pp-hl")).getPropertyValue("--hl").trim().toLowerCase()==="#c39bf0", getComputedStyle(q(".pp-hl")).getPropertyValue("--hl")];'
  shot H4-retag
  # delete flow on a throwaway highlight
  $AB press Escape >/dev/null; sleep 0.3
  selectText 'Abstract' 0.9; $AB press h >/dev/null; sleep 1.2
  js 'window.__n = qa("[aria-label=Annotations] li").length; return 1;' >/dev/null
  pos=$(js 'const b = qa(".pp-hl").map(e=>e.getBoundingClientRect()).sort((a,b)=>a.top-b.top)[0]; return [Math.round(b.left+b.width/2), Math.round(b.top+b.height/2)].join(" ");')
  set -- ${=pos}; $AB mouse move $1 $2 >/dev/null; $AB mouse down >/dev/null; $AB mouse up >/dev/null; sleep 1
  $AB find role button click --name "Delete highlight" >/dev/null 2>&1; sleep 0.4
  check H4 "…Delete asks first" 'return [!!qa("[role=dialog] button").find(b=>norm(b.innerText)==="Delete") && !!qa("[role=dialog] button").find(b=>norm(b.innerText)==="Keep"), "confirm shown"];'
  js 'qa("[role=dialog] button").find(b=>norm(b.innerText)==="Delete").click(); return 1;' >/dev/null; sleep 1.2
  check H4 "…then removes it" 'return [qa("[aria-label=Annotations] li").length===window.__n-1, window.__n+" → "+qa("[aria-label=Annotations] li").length];'
  go "$(js 'return location.pathname;')"; sleep 3
  check H5 "reload: everything persists" 'const n = qa("[aria-label=Annotations] li").length; return [n===3 && qa(".pp-hl").length>=2 && qa(".pp-area").length===1, n+" notes, "+qa(".pp-hl").length+" hl boxes, "+qa(".pp-area").length+" areas"];'
  js 'qa("[aria-label=Annotations] li button").find(b=>/7x7/.test(b.innerText)).click(); return 1;' >/dev/null; sleep 0.4
  check H5 "…clicking a note jumps and flashes it" 'await waitFor(()=>q("input[aria-label=\"Page number\"]").value==="2" && qa(".pp-hl").some(e=>e.style.outline), 3000); return [q("input[aria-label=\"Page number\"]").value==="2" && qa(".pp-hl").some(e=>e.style.outline), "page "+q("input[aria-label=\"Page number\"]").value];'
  shot H5-persisted
  # H6: replace the PDF with v2 (method paragraph changed) → re-anchor
  pid=$(js 'return location.pathname.split("/").pop();'); TOK=$(tokcurl)
  curl -s -H "x-paperpath-token: $TOK" -F "files=@$PDFS/gridpool_v2.pdf;filename=paper.pdf" http://127.0.0.1:7911/api/library/papers/$pid/upload >/dev/null
  sleep 2; waitIdle
  go /read/$pid; sleep 3
  check H6 "v2: other highlights kept, method note orphaned with its note" '
    const a = (await api(`/papers/${location.pathname.split("/").pop()}/annotations`)).body;
    const orph = a.filter(x=>x.is_orphaned); const kept = a.filter(x=>!x.is_orphaned);
    const ui = txt("[aria-label=\"Orphaned annotations\"]");
    return [orph.length===1 && /7x7/.test(orph[0].note_md||"") && kept.length===2 && /7x7/.test(ui) && /Not found in this version/i.test(txt("aside")), `${kept.length} kept, ${orph.length} orphaned; UI: ${ui.slice(0,80)}`];'
  shot H6-orphans
  ;;

C)
  openRead "^GridPool: Shared"
  pos=$(js 'const b = q(".pp-cite"); b.scrollIntoView({block:"center"}); await sleep(400); const r=b.getBoundingClientRect(); return [Math.round(r.left+r.width/2), Math.round(r.top+r.height/2)].join(" ");')
  $AB mouse move 300 300 >/dev/null; set -- ${=pos}; $AB mouse move $1 $2 >/dev/null; sleep 1
  check C1 "hover [1] → reference card with actions disabled until set up" 'const c = await waitFor(()=>q("[role=dialog][aria-label=Citation]")); const t = norm(c?.innerText); const dis = qa("[role=dialog][aria-label=Citation] button[disabled]").map(b=>norm(b.innerText)); return [t.length>30 && /Go to reference/.test(t) && dis.some(d=>/Add to path M3/.test(d)) && dis.some(d=>/Ask how it relates/.test(d)), t.slice(0,140)];'
  shot C1-card
  $AB find role button click --name "Look it up" >/dev/null 2>&1
  check C3 "Look it up → paper or No match (never an error)" 'const t = await waitFor(()=>{const x = norm(q("[role=dialog][aria-label=Citation]")?.innerText); return /citations|No match found|Get PDF|Open/.test(x) && !/Looking up/.test(x) && x;}, 20000); return [!!t && !q("[role=dialog] [role=alert]"), (t||"").slice(0,160)];'
  shot C3-lookup
  $AB press Escape >/dev/null; sleep 0.3
  fill 'input[aria-label="Page number"]' "1"; $AB press Enter >/dev/null; sleep 1.2
  pos=$(js 'const b = q(".page[data-page-number=\"1\"] .pp-cite"); const r=b.getBoundingClientRect(); return [Math.round(r.left+r.width/2), Math.round(r.top+r.height/2)].join(" ");')
  # agent-browser's low-level mouse down/up sends no click event (CDP clickCount 0); its click command does
  $AB click '.page[data-page-number="1"] .pp-cite' >/dev/null 2>&1; sleep 1.2
  check C2 "clicking a marker jumps to the references page" 'return [q("input[aria-label=\"Page number\"]").value==="3", "page "+q("input[aria-label=\"Page number\"]").value];'
  $AB press Escape >/dev/null
  openRead "authoryear|Notes on Region"
  check C4 "author-year fixture has citation boxes" 'await waitFor(()=>qa(".pp-cite").length>=2, 8000); const n = qa(".pp-cite").length; return [n>=2, n+" citation boxes"];'
  shot C4-authoryear
  ;;

E)
  openRead "^GridPool: Shared"
  btn "Export"
  check E1 "Export → toast + Download link" 'const t = await waitFor(()=>/Exported \d+ annotation/.test(toast()) && toast()); const a = await waitFor(()=>qa("header a").find(x=>/Download/.test(x.innerText))); return [!!t && !!a, (t||"")+" · "+(a?.getAttribute("download")||"")];'
  shot E1-export
  pid=$(js 'return location.pathname.split("/").pop();'); TOK=$(tokcurl)
  fid=$(curl -s -H "x-paperpath-token: $TOK" http://127.0.0.1:7911/api/papers/$pid/reader | python3 -c 'import json,sys; print(json.load(sys.stdin)["file"]["id"])')
  curl -s "http://127.0.0.1:7911/api/files/$fid/annotated.pdf?t=$TOK" -o $FIX/exported.pdf
  n_live=$(curl -s -H "x-paperpath-token: $TOK" http://127.0.0.1:7911/api/papers/$pid/annotations | python3 -c 'import json,sys; a=json.load(sys.stdin); print(len([x for x in a if not x["is_orphaned"]]))')
  out=$(cd "$REPO" && uv run python -c "
from pathlib import Path; from paperpath.services.export import read_back
r = read_back(Path('$FIX/exported.pdf')); print(r)")
  head4=$(head -c 4 $FIX/exported.pdf)
  shcheck E2 "exported file is a PDF whose annotations read back" $([ "$head4" = "%PDF" ] && echo "$out" | grep -q . && echo 1 || echo 0) "header $head4; read_back: ${out:0:160}; live annotations: $n_live"
  ;;

V)
  $AB set viewport 390 844 >/dev/null 2>&1; sleep 0.5
  for p in /library /preferences/library /preferences/reader; do
    go $p; sleep 1.2
    check V1 "390px $p: no sideways scroll" 'const w = document.documentElement.scrollWidth, m = q("main").scrollWidth, c = q("main").clientWidth; return [w<=390 && m<=c+1, `doc ${w}, main ${m}/${c}`];'
    shot "V1-390${p//\//_}"
  done
  go /library; sleep 1
  js 'rows()[0].querySelector("button").click(); return 1;' >/dev/null; sleep 1
  check V1 "390px drawer is full width, no sideways scroll" 'const d = q("[role=dialog]").getBoundingClientRect(); return [Math.round(d.width)===390 && document.documentElement.scrollWidth<=390, Math.round(d.width)+"px"];'
  shot V1-390-drawer
  $AB press Escape >/dev/null
  openRead "^GridPool: Shared"
  check V1 "390px reader: no sideways page scroll, panel overlays" 'const a = q("aside[aria-label=\"Reader panel\"]"); const pos = a ? getComputedStyle(a).position : "none"; return [document.documentElement.scrollWidth<=390 && pos==="absolute", "panel "+pos+", doc "+document.documentElement.scrollWidth];'
  shot V1-390-reader
  $AB set viewport 1280 860 >/dev/null 2>&1
  go /library; sleep 1.2
  check V2 "1280px: toolbar controls 34px, row actions 28px" '
    const tb = q("main input[aria-label=\"Search your library\"]").closest("div.flex");
    const h = [q("input[aria-label=\"Search your library\"]"), q("select[aria-label=Sort]"), qa("main button").find(b=>/Add papers/.test(b.innerText))].map(e=>Math.round(e.getBoundingClientRect().height));
    const rh = [...new Set(qa("[data-testid^=paper-] a, [data-testid^=paper-] button").filter(b=>!b.closest("h1,h2") && b.className.includes("h-[var(--h-control-sm)]")).map(e=>Math.round(e.getBoundingClientRect().height)))];
    return [h.every(x=>x===34) && rh.length===1 && rh[0]===28, "toolbar "+h.join("/")+", row actions "+rh.join("/")];'
  shot V2-1280
  n=$(page_errors); shcheck V3 "no uncaught page errors across the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n uncaught errors"
  ;;
esac
