#!/bin/zsh
# M9c-1 acceptance scenarios (docs/phases/M9c.md §c.7): volumes, driven through a real, headed browser.
# Usage: m9c.sh <section>   V E P A L Z
#   V Runs → Volumes: New volume, the detail (env var, versions, keep, checkpoint pattern), Remove with its in-page confirm
#   E the experiment's Volumes card (attach, Read-only/Read-write, the hints), a local run writing a checkpoint,
#     Remove refused while it runs, the run's sync line, Continue from and Keep outputs as a volume
#   P the RunPod confirmation (fake RunPod API): the volumes, the upload estimate, the keep-the-pod-up select
#     feeding At most; Continue from counted; nothing is rented (Cancel)
#   A add files (§c.12): Show in Finder and the picker (both faked: PAPERPATH_FAKE_OPEN / _PICK), unzip, a
#     folder, files dropped in the panel, the experiment card's Add files…, the panel at 390 px
#   L layout at 390 and 1280 px · Z no page errors
# Needs: AB, EVIDENCE, RESULTS (lib.sh), HOMEDIR, WORK, and a server started by `m6.sh up` (app 7916, fake RunPod
# 7990) with a RunPod test key saved. The experiment runs on this Mac with uv.
set -u
HERE=${0:A:h}
: ${BASE:=http://127.0.0.1:7916}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const btnByText=(t,root=document)=>[...root.querySelectorAll('button,a,[role=menuitem]')].find(b=>norm(b.innerText).startsWith(t));
const setVal=(el,v)=>{const P=el.tagName==='TEXTAREA'?HTMLTextAreaElement:HTMLInputElement; Object.getOwnPropertyDescriptor(P.prototype,'value').set.call(el,v); el.dispatchEvent(new Event('input',{bubbles:true}));};
const setSel=(el,v)=>{el.value=v; el.dispatchEvent(new Event('change',{bubbles:true}));};
const vol=async(n)=>(await api('/volumes')).body.volumes.find(v=>v.name===n);
const rowOf=(n)=>qa('[data-testid=volume-row]').find(r=>norm(r.querySelector('b')?.innerText)===n);"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
sql() { sqlite3 "$DB" "$1"; }
EXP() { sql "select id from experiments where deleted_at is null and title='Checkpoints in a volume' limit 1"; }

# writes a checkpoint the safe way (.tmp then rename), then waits long enough to try Remove while it runs
MAIN='import os, time
from pathlib import Path
d = Path(os.environ["PP_VOL_CKPTS"])
print("volume at", d, "resume from", os.environ.get("PP_RESUME_FROM", "-"), flush=True)
(d / "step-1.pt.tmp").write_bytes(b"w" * 4096)
(d / "step-1.pt.tmp").rename(d / "step-1.pt")
print("checkpoint written", flush=True)
time.sleep(25)
Path("outputs").mkdir(exist_ok=True)
Path("outputs/metrics.json").write_text("{\"loss\": 0.5}")
print("done", flush=True)
'

case $SEC in
V)  # Runs → Volumes
  go /runs; sleep 2
  check V1 "Runs has Runs and Volumes tabs" '
    const t=qa("nav a").map(a=>norm(a.innerText)); return [t.includes("Runs") && t.includes("Volumes"), t.join(" | ")];'
  go /runs/volumes; sleep 2
  check V2 "with no volumes, the tab says so and offers New volume" '
    await waitFor(()=>q("[data-testid=volumes-list]")); return [/No volumes yet/.test(txt("[data-testid=volumes-list]")) && !!q("[data-testid=volume-new]"), txt("[data-testid=volumes-intro]").slice(0,140)];'
  click '[data-testid=volume-new]'
  fill '[data-testid=volume-name]' 'Bad Name'
  click '[data-testid=volume-create]'; sleep 1
  check V3 "a bad name is refused with the rule, in the form" '
    return [/lowercase letters, digits and dashes/.test(txt("[data-testid=volumes-list]")) && !q("[data-testid=volume-row]"), txt("[data-testid=volumes-list]").slice(0,160)];'
  fill '[data-testid=volume-name]' 'ckpts'
  click '[data-testid=volume-create]'; sleep 1.5
  check V4 "New volume makes an empty one at version 1; the detail shows the env var line and v1" '
    await waitFor(()=>q("[data-testid=volume-detail]")); const d=txt("[data-testid=volume-detail]");
    return [/os\.environ\["PP_VOL_CKPTS"\]/.test(txt("[data-testid=volume-env]")) && /^v1\b/.test(txt("[data-testid=volume-versions]")) && /Empty\./.test(d) && /Made ckpts/.test(toastTxt()), d.slice(0,160)];'
  pick '[data-testid=volume-keep]' 5
  js 'const i=q("[data-testid=volume-glob]"); i.focus(); setVal(i,"*.pt|*.bin"); i.blur(); return "ok";' >/dev/null; sleep 1.5
  check V5 "Keep run-end versions and Checkpoint pattern save" '
    const v=await vol("ckpts"); return [v.keep_versions===5 && v.checkpoint_glob==="*.pt|*.bin", v.keep_versions+" · "+v.checkpoint_glob];'
  js 'const i=q("[data-testid=volume-glob]"); i.focus(); setVal(i,"ckpt/*.pt"); i.blur(); return "ok";' >/dev/null; sleep 1.5
  check V6 "a pattern with a / is refused, with the reason shown" '
    const v=await vol("ckpts"); return [v.checkpoint_glob==="*.pt|*.bin" && !!q("[data-testid=volume-detail] [role=alert]"), txt("[data-testid=volume-detail] [role=alert]")];'
  js 'const i=q("[data-testid=volume-glob]"); i.focus(); setVal(i,"*.pt"); i.blur(); return "ok";' >/dev/null; sleep 1.5
  click '[data-testid=volume-new]'; fill '[data-testid=volume-name]' 'scratch'; click '[data-testid=volume-create]'; sleep 1.5
  shot V6-volumes
  check V7 "two volumes listed (name, size, files, versions, last used); the new one is selected" '
    const r=qa("[data-testid=volume-row]"); const s=r.find(x=>x.getAttribute("aria-pressed")==="true");
    return [r.length===2 && /scratch/.test(norm(s?.innerText)) && r.every(x=>/version/.test(x.innerText) && /not used yet/.test(x.innerText)), r.map(x=>norm(x.innerText)).join(" | ")];'
  click '[data-testid=volume-remove]'
  check V8 "Remove asks in the page (no browser dialog), saying what is deleted and that it can't be undone" '
    const t=txt("[data-testid=volume-detail]"); return [/Remove scratch\?/.test(t) && /can.t be undone/.test(t) && !!q("[data-testid=volume-remove-confirm]"), t.slice(-160)];'
  click '[data-testid=volume-remove-confirm]'; sleep 1.5
  check V9 "confirming removes it; ckpts remains" '
    const n=(await api("/volumes")).body.volumes.map(v=>v.name); return [n.length===1 && n[0]==="ckpts" && qa("[data-testid=volume-row]").length===1, n.join(",")];'
  ;;

E)  # the experiment's Volumes card, a local run writing to the volume, and what the run shows afterwards
  EX=$(apiSh POST /experiments '{"title":"Checkpoints in a volume","hypothesis":"A checkpoint written to a volume survives the run.","paper_ids":[]}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  MJ=$(python3 -c 'import json,sys;print(json.dumps({"path":"main.py","text":sys.argv[1]}))' "$MAIN")
  apiSh PUT /experiments/$EX/file "$MJ" >/dev/null; apiSh PUT /experiments/$EX/file '{"path":"requirements.txt","text":""}' >/dev/null
  go "/journal/$EX"; sleep 3
  check E1 "the Volumes card says none are attached and carries the .tmp/rename and .complete hint" '
    await waitFor(()=>q("[data-testid=experiment-volumes]")); const t=txt("[data-testid=experiment-volumes]");
    return [/None\./.test(t) && /\.tmp/.test(t) && /\.complete/.test(t) && /one run writes/i.test(t), t.slice(0,200)];'
  click '[data-testid=volume-attach]'
  check E2 "+ Attach lists the existing volumes and links to Manage volumes" '
    await waitFor(()=>qa("[role=menu] [role=menuitem]").length); const m=norm(q("[role=menu]").innerText); return [/ckpts/.test(m) && /Manage volumes/.test(m), m];'
  js 'btnByText("ckpts", q("[role=menu]")).click(); return "ok";' >/dev/null; sleep 1.5
  check E3 "attached read-only by default, with its env var" '
    await waitFor(()=>q("[data-testid=attached-volume]")); const a=q("[data-testid=attached-volume]"); const on=a.querySelector("[aria-pressed=true]");
    return [norm(on?.innerText)==="Read-only" && /PP_VOL_CKPTS/.test(a.innerText) && /can.t change it/.test(a.innerText), norm(a.innerText)];'
  js 'btnByText("Read-write", q("[data-testid=attached-volume]")).click(); return "ok";' >/dev/null; sleep 1.5
  check E4 "Read-write is saved for the experiment" '
    const e=(await api("/experiments/'$EX'")).body; return [e.volumes.length===1 && e.volumes[0].mode==="rw" && /sync back/.test(txt("[data-testid=attached-volume]")), JSON.stringify(e.volumes)];'
  shot E4-volumes-card
  click '[data-testid=env-install]'
  check E5 "the environment installs, then Run appears" '
    const ok=await waitFor(()=>q("[data-testid=exp-run]"), 240000); return [!!ok, ok ? "ready" : "no run button"];'
  click '[data-testid=exp-run]'
  waitJs 60 '/checkpoint written/.test(txt("[data-testid=exp-console]"))'
  check E6 "while it runs, the run shows its volume line" '
    const ok=await waitFor(()=>q("[data-testid=run-volume-line]"), 20000); return [!!ok && /ckpts/.test(txt("[data-testid=run-volume-line]")), txt("[data-testid=run-volume-line]")];'
  go /runs/volumes; sleep 2
  check E6b "while a run writes ckpts, Add files is disabled and says why" '
    const b=q("[data-testid=volume-detail] [data-testid=volume-add]"); return [!!b && b.disabled && /stops writing/.test(b.title) && /Adding waits until/.test(txt("[data-testid=volume-detail]")), (b?.title||"no button")];'
  click '[data-testid=volume-remove]'; click '[data-testid=volume-remove-confirm]'; sleep 1.5
  check E7 "Remove is refused while a run has it attached, and says why; the volume stays" '
    const v=await vol("ckpts"); return [!!v && !!q("[data-testid=volume-detail] [role=alert]") , txt("[data-testid=volume-detail]").slice(-180)];'
  js 'btnByText("Cancel", q("[data-testid=volume-detail]"))?.click(); return "ok";' >/dev/null
  go "/journal/$EX"; sleep 2
  check E8 "the run succeeds; its line says synced at the end with a new version v2" '
    const ok=await waitFor(()=>/succeeded/.test(txt("[data-testid=experiment-runs]")) && /new version v2/.test(txt("[data-testid=run-volume-line]")), 90000);
    return [!!ok, txt("[data-testid=run-volume-line]")];'
  shot E8-run-synced
  check E9 "the Volumes tab shows v2 made by that run, its file and the newest complete checkpoint" '
    const v=await vol("ckpts"); return [v.latest===2 && v.versions.some(x=>x.n===2 && x.run_id) && v.top.some(f=>f.name==="step-1.pt") && v.checkpoint==="step-1.pt", v.latest+" · "+JSON.stringify(v.top)+" · "+v.checkpoint];'
  click '[data-testid=run-continue]'
  check E10 "Continue from ckpts v2 puts a callout on the Run card: read-write and PP_RESUME_FROM" '
    const t=txt("[data-testid=exp-continue]"); return [/Continue from ckpts v2/.test(txt("[data-testid=run-continue]")) && /PP_RESUME_FROM/.test(t), t];'
  shot E10-continue
  click '[data-testid=run-keep-outputs]'
  fill '[data-testid=keep-name]' 'first-run'
  click '[data-testid=keep-save]'; sleep 1.5
  check E11 "Keep outputs as a volume asks for a name in the page and makes a volume from the run's outputs" '
    const v=await vol("first-run"); return [!!v && v.files>=1 && /Kept the run.s outputs as first-run/.test(toastTxt()), v ? v.files+" files · "+v.versions[0].note : "none"];'
  go /runs/volumes; sleep 2
  js 'rowOf("ckpts").click(); return "ok";' >/dev/null; sleep 1
  check E12 "the volumes list shows ckpts last used, 2 versions; its detail names the run that made v2" '
    const r=norm(rowOf("ckpts").innerText); return [/2 versions/.test(r) && /last used/.test(r) && /run exp-|run run-/.test(txt("[data-testid=volume-versions]")), r+" · "+txt("[data-testid=volume-versions]").slice(0,120)];'
  shot E12-volume-detail
  ;;

P)  # the RunPod confirmation with a read-write volume attached
  EX=$(EXP); go "/journal/$EX"; sleep 3
  js 'setSel(q("[data-testid=exp-runner]"), "runpod"); return "ok";' >/dev/null; sleep 2.5
  click '[data-testid=exp-run]'; waitJs 20 'q("[data-testid=paid-numbers]")'
  check P1 "the confirmation lists the volume with what is sent, the upload estimate, the final-sync reserve and the keep-up select" '
    await waitFor(()=>q("[data-testid=pc-volumes]"), 15000); const t=txt("[data-testid=pc-volumes]");
    return [/ckpts/.test(t) && /read-write/.test(t) && /up\b/.test(t) && /Upload/.test(t) && /Final sync reserve/.test(t) && qa("[data-testid=pc-keep] option").length===4, t.slice(0,240)];'
  t0=$(js 'return txt("[data-testid=paid-total]");')
  pick '[data-testid=pc-keep]' 60; sleep 2.5
  check P2 "keeping the pod up 60 min adds a Wait to be collected row and raises At most" '
    const t=txt("[data-testid=pc-volumes]"); const n=(s)=>Number(String(s).replace(/[^0-9.]/g,""));
    return [/Wait to be collected/.test(t) && n(txt("[data-testid=paid-total]"))>n("'"$t0"'"), "'"$t0"' → "+txt("[data-testid=paid-total]")];'
  shot P2-runpod-volumes
  rented=$(curl -s http://127.0.0.1:7990/__calls | python3 -c "import json,sys; d=json.load(sys.stdin); print(sum(1 for x in d['calls'] if x['method']=='POST' and x['path']=='/v2/pods'))")
  shcheck P3 "nothing is rented while the confirmation is open" $([ "$rented" = 0 ] && echo 1 || echo 0) "$rented pods created"
  js 'btnByText("Cancel", q("[role=dialog]")).click(); return "ok";' >/dev/null; sleep 1
  click '[data-testid=run-continue]'
  click '[data-testid=exp-run]'; waitJs 20 'q("[data-testid=pc-volumes]")'
  check P4 "with Continue from, the confirmation still counts the volume (read-write)" '
    const t=txt("[data-testid=pc-volumes]"); return [/ckpts/.test(t) && /read-write/.test(t), t.slice(0,120)];'
  js 'btnByText("Cancel", q("[role=dialog]")).click(); return "ok";' >/dev/null; sleep 1
  js 'setSel(q("[data-testid=exp-runner]"), "local"); return "ok";' >/dev/null; sleep 1.5
  ;;

A)  # add files to a volume: Finder, the picker (faked), unzip, a folder, drops, the experiment card
  DL=$WORK/dl; mkdir -p $DL/clips
  python3 -c "
import zipfile,sys
with zipfile.ZipFile(sys.argv[1]+'/walking.zip','w') as z:
    [z.writestr(f'walking/person0{i}_walking.avi', b'clip'*100) for i in range(3)]
    z.writestr('__MACOSX/walking/._x', b'junk')
" $DL
  print 'person,action' > $DL/labels.csv; print a > $DL/clips/a.avi; print b > $DL/clips/b.avi
  python3 -c 'import json,sys; d=sys.argv[1]; json.dump({"files":[d+"/walking.zip", d+"/labels.csv"], "folder":[d+"/clips"]}, open(sys.argv[2],"w"))' $DL $WORK/pick.json
  apiSh POST /volumes '{"name":"kth-walking"}' >/dev/null
  go /runs/volumes; sleep 2
  js 'rowOf("kth-walking").click(); return "ok";' >/dev/null; sleep 1
  check A1 "the volume shows Add files… and Show in Finder" '
    return [!!q("[data-testid=volume-detail] [data-testid=volume-add]") && !!q("[data-testid=volume-reveal]"), txt("[data-testid=volume-detail]").slice(0,120)];'
  click '[data-testid=volume-reveal]'; sleep 1
  opened=$(cat $WORK/opened.log 2>/dev/null | tail -1)
  shcheck A2 "Show in Finder opens the newest version's folder (faked) and says it's locked" $([[ "$opened" == */volumes/vol-*/v1 ]] && echo 1 || echo 0) "$opened"
  check A2b "the toast says the version is locked and to add files here" '
    return [/locked/.test(toastTxt()), toastTxt()];'
  click '[data-testid=volume-detail] [data-testid=volume-add]'
  check A3 "Add files opens the panel: Choose files…, Choose a folder…, or drop" '
    await waitFor(()=>q("[data-testid=add-drop]")); const t=txt("[role=dialog]");
    return [/Add files to kth-walking/.test(t) && !!q("[data-testid=add-pick-files]") && !!q("[data-testid=add-pick-folder]") && /drop files here/.test(t), t.slice(0,160)];'
  click '[data-testid=add-pick-files]'; sleep 1.5
  check A4 "picked files are listed with sizes; a zip offers Unzip; the summary counts the zip as its clips" '
    await waitFor(()=>q("[data-testid=add-summary]")); const s=txt("[data-testid=add-summary]");
    return [qa("[data-testid=add-items] li").length===2 && !!q("[data-testid=add-unzip]") && /v2 will be v1 plus 4 files/.test(s), txt("[data-testid=add-items]")+" | "+s];'
  click '[data-testid=add-pick-folder]'; sleep 1.5
  check A5 "a picked folder is added to the list with its file count" '
    const t=txt("[data-testid=add-items]"); return [qa("[data-testid=add-items] li").length===3 && /clips/.test(t) && /2 files/.test(t) && /plus 6 files/.test(txt("[data-testid=add-summary]")), t];'
  shot A5-add-panel
  click '[data-testid=add-save]'
  check A6 "Save makes v2 in the background; the panel says Saved as v2 and the toast too" '
    const ok=await waitFor(()=>/Saved as v2/.test(txt("[data-testid=add-ended]")||""), 30000); return [!!ok && /Saved as v2 of kth-walking/.test(toastTxt()), txt("[role=dialog]").slice(0,200)];'
  check A7 "v2 holds the unzipped clips (no __MACOSX), labels.csv and the folder; v1 is still empty" '
    const v=await vol("kth-walking"); const top=v.top.map(f=>f.name+":"+f.files).sort().join(",");
    return [v.latest===2 && v.files===6 && top==="clips/:2,labels.csv:1,walking/:3" && v.versions.find(x=>x.n===1).files===0 && v.versions[0].note==="Added from this Mac", top+" · "+v.files];'
  click '[data-testid=add-done]'; sleep 1
  check A8 "the detail now lists v2 (Added from this Mac) and its files" '
    const t=txt("[data-testid=volume-versions]"); return [/^v2\b/.test(t) && /Added from this Mac/.test(t) && /walking\//.test(txt("[data-testid=volume-files]")), t.slice(0,120)];'
  # files dropped in the panel are sent from the browser
  click '[data-testid=volume-detail] [data-testid=volume-add]'; sleep 1
  js 'const dt=new DataTransfer(); dt.items.add(new File(["hello notes"],"notes.txt",{type:"text/plain"})); q("[data-testid=add-drop]").dispatchEvent(new DragEvent("drop",{dataTransfer:dt,bubbles:true,cancelable:true})); return "ok";' >/dev/null; sleep 1
  check A9 "a dropped file is listed as dropped" '
    return [/notes\.txt \(dropped\)/.test(txt("[data-testid=add-items]")) && /v3 will be v2 plus 1 file/.test(txt("[data-testid=add-summary]")), txt("[data-testid=add-items]")];'
  fill '[data-testid=add-into]' 'docs'
  click '[data-testid=add-save]'
  check A10 "Save sends it and makes v3 with docs/notes.txt" '
    await waitFor(()=>/Saved as v3/.test(txt("[data-testid=add-ended]")||""), 30000); const v=await vol("kth-walking");
    return [v.latest===3 && v.top.some(f=>f.name==="docs/") && v.files===7, JSON.stringify(v.top)];'
  click '[data-testid=add-done]'; sleep 0.5
  # the experiment page: Add files… on an attached volume opens the same panel
  EX=$(EXP)
  CUR=$(apiSh GET /experiments/$EX | python3 -c "import sys,json; print(json.dumps([{'volume_id':v['volume_id'],'mode':v['mode']} for v in json.load(sys.stdin)['volumes']]))")
  KV=$(apiSh GET /volumes | python3 -c "import sys,json; print([v['id'] for v in json.load(sys.stdin)['volumes'] if v['name']=='kth-walking'][0])")
  NEWV=$(python3 -c "import sys,json; c=json.loads(sys.argv[1]); c.append({'volume_id':sys.argv[2],'mode':'ro'}); print(json.dumps({'volumes':c}))" "$CUR" $KV)
  apiSh PUT /experiments/$EX/volumes "$NEWV" >/dev/null
  go "/journal/$EX"; sleep 3
  check A11 "the experiment card's kth-walking row: Add files…, Detach, and v3 · 7 files · size · PP_VOL_KTH_WALKING" '
    const r=qa("[data-testid=attached-volume]").find(x=>/kth-walking/.test(x.innerText)); const l=norm(r?.querySelector("[data-testid=attached-volume-line]")?.innerText);
    return [!!r?.querySelector("[data-testid=volume-add]") && !!r?.querySelector("[data-testid=volume-detach]") && /^v3 · 7 files · .* · PP_VOL_KTH_WALKING/.test(l), l];'
  js 'qa("[data-testid=attached-volume]").find(x=>/kth-walking/.test(x.innerText)).querySelector("[data-testid=volume-add]").click(); return "ok";' >/dev/null; sleep 1
  check A12 "it opens the same panel for that volume" '
    return [/Add files to kth-walking/.test(txt("[role=dialog]")) && !!q("[data-testid=add-drop]"), txt("[role=dialog]").slice(0,80)];'
  click '[data-testid=add-pick-files]'; sleep 1.5
  js 'const u=q("[data-testid=add-unzip]"); u.click(); return String(u.checked);' >/dev/null
  click '[data-testid=add-save]'
  check A13 "unzip off keeps the zip itself; v4 is made and the card line follows" '
    await waitFor(()=>/Saved as v4/.test(txt("[data-testid=add-ended]")||""), 30000); const v=await vol("kth-walking");
    return [v.latest===4 && v.top.some(f=>f.name==="walking.zip"), JSON.stringify(v.top.map(f=>f.name))];'
  click '[data-testid=add-done]'; sleep 2
  check A14 "the card line shows v4" '
    const r=qa("[data-testid=attached-volume]").find(x=>/kth-walking/.test(x.innerText)); return [/^v4 · /.test(norm(r.querySelector("[data-testid=attached-volume-line]").innerText)), norm(r.innerText)];'
  shot A14-experiment-card
  $AB set viewport 390 860 >/dev/null 2>&1
  go /runs/volumes; sleep 2.5
  js 'rowOf("kth-walking").click(); return "ok";' >/dev/null; sleep 1
  click '[data-testid=volume-detail] [data-testid=volume-add]'; sleep 1
  click '[data-testid=add-pick-files]'; sleep 1.5
  check A15 "at 390 px the panel fills the width with no page overflow; its buttons are on screen" '
    const d=q("[role=dialog]").getBoundingClientRect(); const s=q("[data-testid=add-save]").getBoundingClientRect(); const over=document.documentElement.scrollWidth-innerWidth;
    return [d.width<=innerWidth+1 && s.right<=innerWidth+1 && s.bottom<=innerHeight+1 && over<=1, Math.round(d.width)+"px panel · save at "+Math.round(s.right)+","+Math.round(s.bottom)];'
  shot A15-add-390
  js 'btnByText("Cancel", q("[role=dialog]")).click(); return "ok";' >/dev/null
  $AB set viewport 1440 900 >/dev/null 2>&1
  ;;

L)  # layout at phone and laptop widths
  EX=$(EXP)
  for w in 390 1280; do
    $AB set viewport $w 860 >/dev/null 2>&1
    for pg in volumes experiment; do
      case $pg in volumes) u=/runs/volumes;; experiment) u="/journal/$EX";; esac
      go "$u"; sleep 2.5
      check "L$w-$pg" "${pg} at ${w}px: no horizontal page overflow; the volumes parts are on screen" '
        const over=document.documentElement.scrollWidth-innerWidth; const el=q("[data-testid=volume-detail],[data-testid=experiment-volumes]"); const r=el?.getBoundingClientRect();
        return [over<=1 && !!r && r.right<=innerWidth+1, "overflow "+over+"px · right "+Math.round(r?.right??-1)];'
      shot L-$w-$pg
    done
  done
  $AB set viewport 1440 900 >/dev/null 2>&1
  ;;

Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors"
  ;;
esac
