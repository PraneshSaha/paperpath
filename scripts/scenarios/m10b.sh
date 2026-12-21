#!/bin/zsh
# M10b acceptance (docs/phases/M10b.md §b.4 Headed): the research day card on Today, ticked only by work in
# the app: a line written from the card, a Socratic-style discussion turn, an experiment run of code you
# changed, the ring legend, the pref, and the layout at 390 and 1280 px. Driven through a real, headed
# browser against the dev model.
# Usage: m10b.sh <section>   run order: S C W R D P Z
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (the scratch server's data folder), BASE.
set -u
source "${0:A:h}/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},method:o.method||(o.json?'POST':'GET'),body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const row=(id)=>q('[data-testid=rd-'+id+']');
const ticked=(id)=>row(id)?.dataset.ticked==='1';
const count=()=>txt('[data-testid=rd-count]');"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
jid() { python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }
sql() { sqlite3 "$DB" "$1"; }
EXP() { sql "select id from experiments order by created_at limit 1"; }

case $SEC in
S)  # a dev provider and an experiment (nothing ticked yet: creating a plain experiment isn't an idea)
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  E=$(apiSh POST /experiments '{"title":"Smaller pooling grid","hypothesis":"A 4x4 grid matches 7x7 accuracy at half the time.","paper_ids":[]}' | jid)
  apiSh PATCH /experiments/$E '{"status":"running"}' >/dev/null
  shcheck S1 "setup: a dev provider and a running experiment" $([ -n "$E" ] && echo 1 || echo 0) "E=$E"
  ;;

C)  # the card on Today: 0 of 5, five rows, run rows link to the experiment
  go /; sleep 2
  check C1 "Research day shows 0 of 5 with five unticked rows, below the three habit cards" '
    await waitFor(()=>q("[data-testid=research-day]"));
    const rows=qa("[data-testid=research-day] [data-ticked]"); const g=q(".g-home").getBoundingClientRect(), c=q("[data-testid=research-day]").getBoundingClientRect();
    return [rows.length===5 && rows.every(r=>r.dataset.ticked==="0") && /^0 of 5/.test(count()) && c.top>=g.bottom, count()];'
  check C2 "built and experiment link to the running experiment; the other three offer a line" '
    const a=row("built").querySelector("a"); const ins=["uncertainty","learned","next"].map(i=>!!row(i).querySelector("input"));
    return [/Open Smaller pooling grid/.test(a?.innerText||"") && /\/journal\/exp-/.test(a?.getAttribute("href")||"") && ins.every(Boolean) && !row("built").querySelector("input"), (a?.innerText||"")+" · "+ins];'
  shot C-empty-1280
  ;;

W)  # write a line from the card: a journal note ticks learned only
  fill '[data-testid=rd-learned] input' "Alignment matters more than grid resolution"
  js 'row("learned").querySelector("button[type=submit]").click(); return "ok";' >/dev/null; sleep 1.5
  check W1 "a line in learned saves a journal note, ticks only learned, and says so" '
    await waitFor(()=>ticked("learned"));
    return [ticked("learned") && !ticked("uncertainty") && /^1 of 5/.test(count()) && /journal note/.test(toastTxt()+txt("[data-testid=rd-learned]")), count()+" · "+norm(row("learned").innerText).slice(0,90)];'
  check W2 "the note is a real journal entry, and the ring legend shows Research 3" '
    const j=(await api("/journal")).body.entries.some(e=>/Alignment matters/.test(e.body||""));
    const leg=q("[data-kind=research]"); return [j && /3/.test(leg?.innerText||""), norm(leg?.innerText||"no legend")];'
  ;;

R)  # a run of code you changed today ticks built and experiment (live, from the run's end)
  E=$(EXP)
  sleep 6  # "changed" means after the experiment's creation + 5 s
  apiSh PUT /experiments/$E/file '{"path":"main.py","text":"print(\"my 4x4 grid run\")\n"}' >/dev/null
  apiSh PUT /experiments/$E/file '{"path":"requirements.txt","text":""}' >/dev/null
  H=$(apiSh GET /experiments/$E | python3 -c 'import json,sys; print(json.load(sys.stdin)["env"]["hash"])')
  apiSh POST /impl/envs/$H/install >/dev/null
  for i in $(seq 1 120); do  # the environment (pytest only) installs with uv
    apiSh GET /impl/envs/$H | grep -q '"status": *"ready"' && break; sleep 2
  done
  go /; sleep 1.5
  RUNOUT=$(apiSh POST /experiments/$E/run '{}'); echo "  run: $RUNOUT" | cut -c1-160
  for i in $(seq 1 90); do  # wait in the shell for the run to end (a browser check can't wait minutes)
    [ "$(sql "select count(*) from activity_events where kind='research' and meta_json like '%\"built\"%'")" = 1 ] && break; sleep 2
  done
  check R1 "when the run ends, Today ticks built and experiment without a reload" '
    const ok=await waitFor(()=>ticked("built") && ticked("experiment"), 15000);
    return [!!ok && /^3 of 5/.test(count()) && /changed code ran/.test(row("built").innerText) && /succeeded/.test(row("experiment").innerText), count()+" · "+norm(row("built").innerText).slice(0,80)];'
  shot R-ran-1280
  ;;

D)  # a question in a discussion is an uncertainty you investigated; the next idea from the card
  E=$(EXP)
  D=$(apiSh POST /discussions "{\"kind\":\"experiment\",\"experiment_id\":\"$E\",\"member_ids\":[\"ag-skeptic\"]}" | jid)
  apiSh POST /discussions/$D/messages '{"text":"Is the drop on small objects from alignment or from resolution?"}' >/dev/null
  go /; sleep 2
  check D1 "your turn in the discussion ticks uncertainty, linking to it" '
    await waitFor(()=>ticked("uncertainty"), 20000); const a=row("uncertainty").querySelector("a");
    return [ticked("uncertainty") && /discussion/.test(row("uncertainty").innerText) && /\/discussions\//.test(a?.getAttribute("href")||""), norm(row("uncertainty").innerText).slice(0,100)];'
  fill '[data-testid=rd-next] input' "Try a 3x3 grid on small objects only"
  js 'row("next").querySelector("button[type=submit]").click(); return "ok";' >/dev/null; sleep 1.5
  check D2 "an idea from the card ticks next and lands on the Research board as an experiment idea; 5 of 5 is 15 points" '
    await waitFor(()=>ticked("next")); const it=(await api("/research-items?kind=experiment")).body;
    const has=JSON.stringify(it).includes("3x3 grid");
    return [ticked("next") && /^5 of 5 · 15 of 15/.test(count()) && has, count()];'
  shot D-done-1280
  $AB set viewport 390 900 >/dev/null 2>&1; sleep 1
  check D3 "at 390 px the card is one column with no sideways scroll" '
    const c=q("[data-testid=research-day]").getBoundingClientRect(); return [document.documentElement.scrollWidth<=innerWidth && c.width<=innerWidth, document.documentElement.scrollWidth+"/"+innerWidth];'
  shot D-done-390
  $AB set viewport 1280 900 >/dev/null 2>&1; sleep 0.5
  ;;

P)  # Preferences → Habit: turn the checklist off; Today hides it; the points stay
  go /preferences/habit; sleep 1.5
  js 'const l=qa("label").find(x=>/research day checklist/.test(x.innerText)); l.querySelector("input").click(); return "ok";' >/dev/null; sleep 0.5
  js 'const b=qa("button").find(x=>norm(x.innerText)==="Save"); b?.click(); return b?"ok":"no save";' >/dev/null; sleep 1.5
  go /; sleep 2
  check P1 "with the checklist off, Today has no card but today's research points stay" '
    const leg=q("[data-kind=research]"); return [!q("[data-testid=research-day]") && /15/.test(leg?.innerText||""), norm(leg?.innerText||"")];'
  go /preferences/habit; sleep 1.5
  js 'const l=qa("label").find(x=>/research day checklist/.test(x.innerText)); l.querySelector("input").click(); return "ok";' >/dev/null; sleep 0.5
  js 'const b=qa("button").find(x=>norm(x.innerText)==="Save"); b?.click(); return "ok";' >/dev/null; sleep 1.5
  ;;

Z)  # the goal: research points count today but the why-text says they don't raise it
  go /; sleep 2
  check Z1 "the goal explanation says research points don't raise the goal" '
    q("[data-testid=why-goal] summary").click(); await sleep(300); return [/don.t raise the goal/.test(txt("[data-testid=why-goal]")), txt("[data-testid=why-goal]").slice(-90)];'
  ;;
esac
