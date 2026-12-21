#!/bin/zsh
# M10-2 acceptance (docs/phases/M10.md §10.8 Headed): your agents, discussions on an experiment, a question
# and the journal, @mentions and rounds, Stop, turning talk into work, a paper's discussions in the reader,
# a Look back with the Reviewer and its write-up (M10-4), and the layout at 390 and 1280 px. Driven through a real, headed browser against the dev model.
# Usage: m10.sh <section>   run order: S G E T J Q L B R W Z
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), PDFS (fixture PDFs), HOMEDIR (the scratch server's data folder), BASE.
set -u
source "${0:A:h}/lib.sh"
SEC=${1:?section}
: ${PDFS:?} ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{})},method:o.method||(o.json?'POST':'GET'),body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));
const btnByText=(t,root=document)=>[...root.querySelectorAll('button,a,[role=menuitem]')].find(b=>norm(b.innerText)===t);
const turnsEl=()=>qa('[data-testid=transcript] [data-turn]');
const agentTurns=()=>qa('[data-testid=transcript] .dturn:not(.me)');
const did=()=>location.pathname.split('/').pop();
const box=()=>q('textarea[aria-label=Message]');"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
jid() { python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])'; }
sql() { sqlite3 "$DB" "$1"; }
waitJs() {
  local i r; for i in $(seq 1 $(( $1 * 2 ))); do
    r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 0.5
  done; return 1
}
idle() { waitJs ${1:-60} '!q("[aria-label=Stop]") && !qa("[data-status=running]").length'; }
say() {  # say "message": type into the composer and press Enter
  fill 'textarea[aria-label=Message]' "$1"; $AB press Enter >/dev/null 2>&1; sleep 1
}
EXP() { sql "select id from experiments order by created_at limit 1"; }
PAPER() { sql "select id from papers order by id limit 1"; }

case $SEC in
S)  # a dev provider, a paper, an experiment linked to it with a note, a question
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/import >/dev/null; sleep 3
  P=$(PAPER)
  E=$(apiSh POST /experiments "{\"title\":\"Smaller pooling grid\",\"hypothesis\":\"A 4x4 grid matches 7x7 accuracy at half the time.\",\"paper_ids\":[$P]}" | jid)
  apiSh POST /journal "{\"body\":\"First run: 4x4 looked as good as 7x7 on one seed.\",\"experiment_id\":\"$E\"}" >/dev/null
  apiSh POST /research-items "{\"kind\":\"question\",\"text\":\"Why does a fixed grid lose small objects?\",\"paper_ids\":[$P]}" >/dev/null
  shcheck S1 "setup: a dev provider, a paper, an experiment with a note, a question" $([ -n "$E" ] && [ -n "$P" ] && echo 1 || echo 0) "E=$E P=$P"
  ;;

G)  # Preferences → Agents: the built-ins, a new agent with web search, the token cap
  go /preferences/agents; sleep 2
  check G1 "your agents: Skeptic, Methodologist, Scout, Builder and Reviewer, built in" '
    await waitFor(()=>q("[data-testid=my-agents] [data-agent]")); const hs=qa("[data-testid=my-agents] [data-agent]").map(e=>e.dataset.agent);
    return [["skeptic","methodologist","scout","builder","reviewer"].every(h=>hs.includes(h)) && /built in/.test(txt("[data-agent=skeptic]")) && /uses the network/.test(txt("[data-agent=scout]")), hs.join(",")];'
  shot G1-agents
  click '[data-testid=new-agent]'; sleep 0.8
  fill '#ag-name' "Roboticist"
  fill '#ag-sp' "Knows robot learning: action spaces, control rates, sim-to-real. Asks what the robot actually did."
  js 'q("[data-tool=web]").click(); return 1;' >/dev/null; sleep 0.3
  check G2 "the editor names what each tool group reaches, and marks the ones that leave this machine" '
    const d=q("[role=dialog]"); return [/leaves this machine/.test(d.innerText) && /Reads only/.test(d.innerText) && /Mention it as @roboticist/.test(d.innerText) && /shown on its turn/.test(d.innerText), norm(d.innerText).slice(0,120)];'
  shot G2-editor
  click '[data-testid=save-agent]'; sleep 1.2
  check G3 "saved: Roboticist is listed, uses the network, and isn't built in" '
    await waitFor(()=>q("[data-agent=roboticist]")); const t=txt("[data-agent=roboticist]"); return [/uses the network/.test(t) && !/built in/.test(t), t.slice(0,100)];'
  pick '[data-testid=token-cap]' "600000"; sleep 1
  check G4 "the token cap is one setting" 'const r=await api("/agents/mine"); return [r.body.token_cap===600000, String(r.body.token_cap)];'
  pick '[data-testid=token-cap]' "300000"; sleep 0.8
  ;;

E)  # Discuss an experiment: the drawer, @mentions, two rounds, a tool call
  go "/journal/$(EXP)"; sleep 2
  click '[data-testid=discuss-experiment]'; sleep 1
  check E1 "the Discuss drawer: Skeptic and Methodologist by default, what the agents are given, the cap" '
    const d=q("[role=dialog]"); const on=qa("[role=dialog] input[data-agent]:checked").map(e=>e.dataset.agent);
    return [on.join()==="skeptic,methodologist" && /What the agents are given/.test(d.innerText) && /300k tokens/.test(d.innerText) && !q("[role=dialog] input[data-agent=reviewer]"), on.join()];'
  shot E1-discuss-drawer
  click '[data-testid=start-discussion]'; sleep 2
  check E2 "starting it opens the discussion: its title, members, the experiment's paper, tokens 0" '
    await waitFor(()=>q("[data-testid=members]")); return [/\/discussions\/ds-/.test(location.pathname) && /Smaller pooling grid/.test(txt("h1")) && qa("[data-testid=members] [data-member]").length===2 && /GridPool/.test(txt("[data-testid=papers]")) && /^Tokens 0 of 300k/.test(txt("[data-testid=tokens]")), txt("h1")+" · "+txt("[data-testid=tokens]").slice(0,30)];'
  js 'box().focus(); return 1;' >/dev/null
  $AB type 'textarea[aria-label=Message]' "@" >/dev/null 2>&1; sleep 0.5
  check E3 "typing @ offers @all and the members" 'const o=qa("[role=listbox][aria-label=Mention] [role=option]").map(e=>e.dataset.handle); return [o.join()==="all,skeptic,methodologist", o.join()];'
  shot E3-mention
  $AB press ArrowDown >/dev/null 2>&1; $AB press Enter >/dev/null 2>&1; sleep 0.4
  check E4 "arrow keys and Enter pick one: the message goes to the Skeptic only" 'return [box().value==="@skeptic " && /To: Skeptic/.test(txt("[data-testid=addressed]")) && !q("[role=listbox][aria-label=Mention]"), box().value+" · "+txt("[data-testid=addressed]")];'
  fill 'textarea[aria-label=Message]' ""; sleep 0.3
  pick '[data-testid=rounds]' "2"
  fill 'textarea[aria-label=Message]' "Is one seed enough to trust the 4x4 result?"; sleep 0.3
  check E5 "with no mention it goes to everyone; 2 rounds says up to 4 turns" 'return [/To: everyone/.test(txt("[data-testid=addressed]")) && txt("[data-testid=up-to]")==="up to 4 turns", txt("[data-testid=addressed]")+" · "+txt("[data-testid=up-to]")];'
  $AB press Enter >/dev/null 2>&1; sleep 1
  idle 60
  shot E6-two-rounds
  check E6 "four agent turns in order, each after the one before; the second round answers the first" '
    const a=agentTurns().map(e=>e.dataset.speaker); const t=agentTurns().map(e=>norm(e.innerText));
    return [a.join()==="Skeptic,Methodologist,Skeptic,Methodologist" && /after Learner/.test(t[0]) && /after Skeptic/.test(t[1]) && /round 2, after Methodologist/.test(t[2]) && !/^Tokens 0 /.test(txt("[data-testid=tokens]")), a.join()+" · "+txt("[data-testid=tokens]").slice(0,30)];'
  pick '[data-testid=rounds]' "1"
  say "@methodologist use the journal: what did the first run show?"
  idle 60
  js 'q("[data-turn]:last-child [data-testid=tool-calls]")?.setAttribute("open",""); return 1;' >/dev/null; sleep 0.3
  check E7 "an @mention answers alone; its journal tool call is listed on the turn (stays on this machine)" '
    const last=agentTurns().at(-1); const tc=last?.querySelector("[data-testid=tool-calls]");
    return [last?.dataset.speaker==="Methodologist" && /I checked the journal/.test(last.innerText) && /journal_entries/.test(tc?.innerText||"") && !/left this machine/.test(tc?.innerText||""), norm(tc?.innerText||"none").slice(0,90)];'
  shot E7-tool-call
  ;;

T)  # Stop: the turn being written ends, the next speaker never starts, the composer comes back
  go "/discussions/$(sql "select id from discussions where kind='experiment' limit 1")"; sleep 2
  say "Think about seeds slowly."
  waitJs 20 'qa("[data-status=running]").length && norm(q("[data-status=running]").innerText).length>40'
  shot T1-writing
  t0=$(date +%s)
  click '[aria-label=Stop]'
  idle 5; t1=$(date +%s)
  shot T1-stopped
  check T1 "Stop ends the turn within 3 s: it's marked stopped and keeps what was written; the Methodologist doesn't start" "
    const a=agentTurns(); const last=a.at(-1); return [last.dataset.status==='cancelled' && last.dataset.speaker==='Skeptic' && /stopped/.test(last.innerText) && turnsEl().at(-2).dataset.speaker==='learner' && $(( t1 - t0 )) <= 3 && !box().disabled, last.dataset.speaker+' '+last.dataset.status+' in $(( t1 - t0 ))s'];"
  ;;

J)  # turning talk into work: Save to journal, New question, New experiment, Save a summary
  D=$(sql "select id from discussions where kind='experiment' limit 1")
  go "/discussions/$D"; sleep 2
  js 'agentTurns()[0].querySelector("[data-act=to-journal]").click(); return 1;' >/dev/null; sleep 1.2
  check J1 "Save to journal: a note on the experiment that says it came from the Skeptic in this discussion" '
    const r=(await api("/journal?experiment_id='"$(EXP)"'")).body.entries; const e=r.find(x=>x.source&&x.source.agent);
    return [!!e && e.source.agent==="Skeptic" && e.source.discussion==="Smaller pooling grid" && /Saved to the journal/.test(toastTxt()), e ? e.source.agent+" in "+e.source.discussion : "none"];'
  js 'agentTurns()[1].querySelector("[data-act=new-question]").click(); return 1;' >/dev/null; sleep 0.8
  shot J2-new-question
  js 'btnByText("Add to Research").click(); return 1;' >/dev/null; sleep 1.2
  check J2 "New question: added to Questions with the turn quoted and Discussion as its source" '
    const r=(await api("/research-items")).body.items; const i=r.find(x=>x.source&&x.source.label==="Discussion");
    return [!!i && /round|seed|weakest/i.test(i.quote||"") && i.papers.length===1, i ? i.text.slice(0,60) : "none"];'
  js 'agentTurns()[0].querySelector("[data-act=new-experiment]").click(); return 1;' >/dev/null; sleep 1.2
  shot J3-new-experiment
  check J3 "New experiment: title and hypothesis pre-filled from the turn; no command or files" '
    const d=q("[role=dialog]"); const ins=[...d.querySelectorAll("input,textarea")].map(e=>e.value);
    return [/Start an experiment/.test(d.innerText) && /From Skeptic/.test(d.innerText) && ins.some(v=>/seed/.test(v)) && !ins.some(v=>/python /.test(v)), ins.filter(Boolean).map(v=>v.slice(0,30)).join(" | ")];'
  $AB press Escape >/dev/null 2>&1; sleep 0.6
  js 'btnByText("Save a summary…").click(); return 1;' >/dev/null
  waitJs 20 'q("[role=dialog] textarea[aria-label=Summary]")'
  shot J4-summary
  check J4 "Save a summary drafts decisions, open questions and next experiments for you to edit" 'const v=q("[role=dialog] textarea[aria-label=Summary]")?.value||""; return [/## Decisions/.test(v) && /## Open questions/.test(v) && /## Next experiments/.test(v), v.slice(0,60)];'
  click '[data-testid=save-summary]'; sleep 1.2
  check J5 "…saved as a journal note marked as the discussion's summary" 'const r=(await api("/journal?experiment_id='"$(EXP)"'")).body.entries; return [r.some(x=>x.source&&x.source.summary&&/## Decisions/.test(x.body)), String(r.length)+" entries"];'
  ;;

Q)  # a question discussion, started from the question on the Research board
  go /research; sleep 2
  js 'qa("[data-testid=board-card]").find(e=>/fixed grid lose/.test(e.innerText)).querySelector("[data-testid=board-open]").click(); return 1;' >/dev/null; sleep 1.2
  js 'q("[data-testid=bank-item] [data-testid=item-discuss]").click(); return 1;' >/dev/null; sleep 1
  check Q1 "Discuss on a question opens the drawer for it" 'const d=qa("[role=dialog]").pop(); return [/Discuss this question/.test(d.innerText), norm(d.querySelector("h2")?.innerText)];'
  click '[data-testid=start-discussion]'; sleep 2
  say "Where does the detail go?"
  idle 60
  check Q2 "the discussion is about the question, with its paper, and both agents answer" 'return [/fixed grid/.test(txt("header")) && /GridPool/.test(txt("[data-testid=papers]")) && agentTurns().length===2 && agentTurns().every(e=>e.dataset.status==="ok"), txt("h1")];'
  go /research; sleep 2
  js 'qa("[data-testid=board-card]").find(e=>/fixed grid lose/.test(e.innerText)).querySelector("[data-testid=board-open]").click(); return 1;' >/dev/null; sleep 1.2
  check Q3 "the opened question links its discussion" 'await waitFor(()=>q("[data-testid=item-discussions]")); return [/Discussions:/.test(txt("[data-testid=item-discussions]")), txt("[data-testid=item-discussions]")];'
  ;;

L)  # the journal over dates, and the Discussions view
  go "/research?view=journal"; sleep 2
  click '[data-testid=discuss-entries]'; sleep 1
  check L1 "Discuss these entries: the last 7 days by default" 'const d=q("[role=dialog]"); return [/Last 7 days/.test(d.innerText) && q("[role=dialog] [aria-pressed=true]")?.innerText==="Last 7 days", norm(q("[role=dialog] [aria-pressed=true]")?.innerText)];'
  click '[data-testid=start-discussion]'; sleep 2
  say "@skeptic use the journal: what's the weakest thing I did this week?"
  idle 60
  check L2 "a journal discussion is named after its dates and reads the entries in range" 'const last=agentTurns().at(-1); return [/^Journal, /.test(txt("h1")) && /I checked the journal: [1-9]/.test(last?.innerText||""), txt("h1")+" · "+norm(last?.innerText||"").slice(0,60)];'
  go "/research?view=discussions"; sleep 2
  shot L3-discussions-tab
  check L3 "Research's Discussions view lists all three, newest first" 'const r=qa("[data-testid=discussion-list] .drow").map(e=>norm(e.innerText)); return [r.length===3 && /^Journal/.test(r[0]), r.map(x=>x.slice(0,24)).join(" | ")];'
  ;;

B)  # Look back (M10-4): the Reviewer leads, opens with a question, and "Write it up" drafts a journal note
  go "/research?view=journal"; sleep 2
  click '[data-testid=look-back]'; sleep 1
  check B1 "the Look back drawer: the Reviewer leads (not a checkbox), others are optional, Start Look back" '
    const d=q("[role=dialog]"); const boxes=qa("[role=dialog] input[data-agent]");
    return [/Look back/.test(txt("[role=dialog] h2")) && /Reviewer/.test(d.innerText) && /doesn.t lecture/.test(d.innerText) && /Also invite \(optional\)/.test(d.innerText)
      && !q("[role=dialog] input[data-agent=reviewer]") && boxes.every(b=>!b.checked) && btnByText("Start Look back") && !btnByText("Start Look back").disabled, boxes.map(b=>b.dataset.agent).join()];'
  shot B1-look-back-drawer
  click '[data-testid=start-discussion]'; sleep 2
  idle 60
  shot B2-opening
  check B2 "the Reviewer opens with a question about the entries; the header counts them; Answer the Reviewer…" '
    const a=agentTurns(); return [a.length===1 && a[0].dataset.speaker==="Reviewer" && /\?/.test(a[0].innerText) && /^Look back: /.test(txt("h1")) && /entr(y|ies) · \d+ experiment/.test(txt("[data-testid=counts]"))
      && box().placeholder==="Answer the Reviewer…" && /Look back/.test(txt("header > span")) && !!btnByText("Write it up…"), txt("h1")+" · "+txt("[data-testid=counts]")];'
  say "I set out to test the 4x4 grid; one seed wasn't enough."
  idle 60
  check B3 "your answer goes to the Reviewer, who answers" 'const a=agentTurns(); return [a.length===2 && a[1].dataset.speaker==="Reviewer" && a[1].dataset.status==="ok", a.map(e=>e.dataset.speaker).join()];'
  js 'btnByText("Write it up…").click(); return 1;' >/dev/null
  waitJs 20 'q("[role=dialog] textarea[aria-label=Summary]")'
  shot B4-write-it-up
  check B4 "Write it up drafts what you set out to do, what the runs showed and what is next, for you to edit" 'const v=q("[role=dialog] textarea[aria-label=Summary]")?.value||""; return [/What I set out to do/.test(v) && /What the runs showed/.test(v) && /What.s next/.test(v) && /write-up/.test(txt("[role=dialog]")), v.slice(0,50)];'
  click '[data-testid=save-summary]'; sleep 1.2
  go "/research?view=discussions"; sleep 2
  check B5 "saved: the Look back is listed as written up, and the note is in the journal" '
    const r=qa("[data-testid=discussion-list] .drow").map(e=>norm(e.innerText)).find(x=>/^Look back/.test(x)); const es=(await api("/journal")).body.entries;
    return [!!r && /written up/.test(r) && es.some(e=>e.source&&e.source.summary&&/What I set out to do/.test(e.body)), r||"none"];'
  ;;

R)  # the paper's discussions in the reader's Threads tab
  go "/read/$(PAPER)"; sleep 3
  js 'q("[aria-label=Threads]")?.click() || btnByText("Threads")?.click(); return 1;' >/dev/null; sleep 1
  js 'qa("aside nav button").find(b=>/^Threads/.test(norm(b.innerText)))?.click(); return 1;' >/dev/null; sleep 1.5
  shot R1-reader-discussions
  check R1 "the reader lists the discussions that include this paper" 'const s=q("[data-testid=paper-discussions]"); return [!!s && /Smaller pooling grid/.test(s.innerText), norm(s?.innerText||"none").slice(0,90)];'
  ;;

W)  # layout at 1280 and 390 px
  D=$(sql "select id from discussions where kind='experiment' limit 1")
  for w in 1280 390; do
    $AB set viewport $w 900 >/dev/null 2>&1
    for p in "/discussions/$D" /preferences/agents "/research?view=discussions"; do
      go "$p"; sleep 2.5
      n=$(echo "$p" | tr '/?=' '___')
      check "W$w$n" "no horizontal scroll at ${w}px on $p" 'await sleep(400); return [document.documentElement.scrollWidth<=innerWidth+1, document.documentElement.scrollWidth+"/"+innerWidth];'
      shot "W-$w$n"
    done
  done
  $AB set viewport 1280 900 >/dev/null 2>&1
  ;;

Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors$( [ "$n" != 0 ] && $AB errors 2>&1 | head -3 | tr '\n' ' ')"
  ;;
esac
