#!/bin/zsh
# M4 acceptance scenarios (docs/testing/M4-scenarios.md), driven through a real, headed browser.
# Usage: m4.sh <section>   run order: S Q R M T H L W Z   (O: live Claude Code on quiz + grader, last)
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (server data folder), PDFS (M2 fixture PDFs).
# The server runs with PAPERPATH_DEV=1 PAPERPATH_SCHOLAR=synthetic. Before starting it, seed past days:
#   PAPERPATH_HOME=$HOMEDIR PAPERPATH_DEV=1 uv run paperpath dev seed-habit --days 60
set -u
source "${0:A:h}/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db

PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const ST=()=>q('[data-st]')?.dataset.st;
const toastTxt=()=>norm(qa('[role=status]').map(e=>e.innerText).join(' '));"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
waitJs() {  # waitJs SECS '<expr>'
  local i r; for i in $(seq 1 $(( $1 / 2 ))); do
    r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2
  done; return 1
}
sql() { sqlite3 "$DB" "$1"; }
PATHID() { sql "select id from paths where status='active' order by created_at desc limit 1"; }
NODE1() { sql "select id from path_nodes where path_id='$(PATHID)' order by order_idx limit 1"; }
PAPER1() { sql "select paper_id from path_nodes where id='$(NODE1)'"; }
NODE2() { sql "select id from path_nodes where path_id='$(PATHID)' and is_on_spine=1 order by order_idx limit 1 offset 1"; }
selectText() {  # drag-select across a text-layer span: selectText '<regex>' [fraction]
  local pos
  pos=$(js "const s=qa('.textLayer span').find(e=>new RegExp('$1').test(e.textContent)); if(!s) return 'none'; s.scrollIntoView({block:'center'}); await sleep(400); const r=s.getBoundingClientRect(); const f=${2:-0.6}; return [Math.round(r.left+2),Math.round(r.top+r.height/2),Math.round(r.left+r.width*f),Math.round(r.top+r.height/2)].join(' ');")
  [ "$pos" = none ] && { echo "  (no span /$1/)"; return 1; }
  set -- ${=pos}
  $AB mouse move $1 $2 >/dev/null; $AB mouse down >/dev/null
  $AB mouse move $(( ($1+$3)/2 )) $2 >/dev/null; $AB mouse move $3 $4 >/dev/null; $AB mouse up >/dev/null
  sleep 0.8
}
# answer the open quiz: option $1 (0-3) on every MCQ, the given text on every short answer
answerQuiz() {
  local ids=$(js 'return qa("[data-testid=question][data-kind=mcq]").map(e=>e.dataset.qid).join(" ");')
  for id in ${=ids}; do click "[data-qid=\"$id\"] label.opt:nth-child($(( $1 + 1 )))"; done
  local n=$(js 'return qa("[data-testid=question][data-kind=short]").map(e=>e.querySelector(".qnum").innerText.match(/Q(\d+)/)[1]).join(" ");')
  local i=0
  for k in ${=n}; do
    i=$((i+1))
    fill "textarea[aria-label=\"Answer to question $k\"]" "${${(P)2}[$i]}"
  done
  click 'h1'  # blur the last answer so it is saved
}

case $SEC in
S)  # setup through the API (the same calls the UI makes): fake model, synthetic topic path, finalise,
    # attach a real PDF to the open paper, read three pages (heartbeats) so the quiz is pre-written
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  P=$(apiSh POST /paths '{"kind":"topic","topic":"R-CNN and fast object detection","depth":"overview","branches":true,"frontier_months":24}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  for i in $(seq 1 60); do st=$(sql "select status from paths where id='$P'"); [ "$st" = draft -o "$st" = failed ] && break; sleep 2; done
  apiSh POST /paths/$P/finalise >/dev/null
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/gridpool.pdf" $BASE/api/library/papers/$(PAPER1)/upload >/dev/null
  for i in $(seq 1 30); do s=$(sql "select parse_status from paper_files where paper_id=$(PAPER1) order by id desc limit 1"); [ "$s" = parsed ] && break; sleep 2; done
  shcheck S1 "setup: active path, first paper has a parsed PDF, the rest locked" $([ "$s" = parsed ] && [ "$(sql "select count(*) from path_nodes where path_id='$P' and status='locked'")" -ge 3 ] && echo 1 || echo 0) "path $P, parse $s, $(sql "select group_concat(status,',') from (select status from path_nodes where path_id='$P' order by order_idx)")"
  ;;

Q)  # quiz: written while you read, answered, graded, unlocks, review cards, retake, require-pass
  N1=$(NODE1); PID=$(PATHID); PP=$(PAPER1)
  go "/read/$PP?node=$N1"; sleep 2
  check Q1 "reader of a path paper: stepper Read → Quiz (Reproduce an optional chip beside it), back link to the path, Quiz button" '
    await waitFor(()=>q("nav.psteps")); const s = txt("nav.psteps"); const b = q("[data-testid=reader-quiz]"); const c = await waitFor(()=>q("[data-testid=reproduce-chip]"),5000);
    return [/Read.*Quiz/.test(s) && !/Implement/.test(s) && !!c && !q("nav.psteps").contains(c) && !!b && !!qa("a").find(a=>norm(a.innerText)==="Path" && /\/paths\//.test(a.getAttribute("href"))), s+" · button: "+norm(b?.innerText)];'
  for p in 2 3; do fill 'input[aria-label="Page number"]' "$p"; $AB press Enter >/dev/null; sleep 1; done
  # reading heartbeats come every 15 s of active reading; three of them, one per page, as the reader sends them
  for p in 0 1 2; do apiSh PUT /papers/$PP/progress "{\"page\":$p,\"active_s\":15}" >/dev/null; done
  waitJs 40 '/Take the quiz/.test(norm(q("[data-testid=reader-quiz]")?.innerText))'
  check Q2 "after reading 70% of the pages the quiz is written in the background; the reader button says so" '
    return [/Take the quiz/.test(norm(q("[data-testid=reader-quiz]")?.innerText)), norm(q("[data-testid=reader-quiz]")?.innerText)];'
  shot Q2-reader-quiz-ready
  click '[data-testid=reader-quiz]'; sleep 1.5
  check Q3 "quiz page: 3 multiple-choice + 3 short answers with concept and page; the key is not sent before submit" '
    await waitFor(()=>qa("[data-testid=question]").length);
    const qs = qa("[data-testid=question]"); const v = (await api("/quiz/node/'$N1'")).body;
    const leak = v.questions.some(x=>x.correct!=null || x.answer || x.rubric);
    return [qs.length===6 && qs.filter(e=>e.dataset.kind==="mcq").length===3 && !leak && qs.every(e=>/page \d+/.test(e.innerText)), qs.length+" questions, key sent: "+leak];'
  shot Q3-quiz
  SHORTS=("GridPool shares one feature map across regions and pools each region into a fixed grid, which makes region-based detection fast." "It pools regions on a shared feature map." "no idea")
  answerQuiz 1 SHORTS
  go "/paths/$PID/papers/$N1/quiz"; sleep 2
  check Q4 "answers are saved as you go: a reload keeps them" '
    await waitFor(()=>qa("[data-testid=question]").length);
    const radios = qa("input[type=radio]:checked").length; const ta = qa("textarea").filter(t=>t.value.trim()).length;
    return [radios===3 && ta===3, radios+" options picked, "+ta+" short answers kept"];'
  btn "Submit answers"
  waitJs 30 'q("[data-testid=quiz-result]")'
  check Q5 "submit: a score, feedback on every question, model answers, page links" '
    const fb = qa("[data-testid=feedback]"); const links = fb.filter(f=>f.querySelector("a[href*=\"page=\"]")).length;
    return [fb.length===6 && links===6 && /Score \d+%/.test(document.body.innerText) && qa("[data-testid=feedback]").filter(f=>/Model answer/.test(f.innerText)).length===3, txt("[data-testid=quiz-result]").slice(0,140)];'
  shot Q5-result
  check Q6 "the next spine paper unlocks (no pass required by default) and the result says so" '
    const p = (await api("/paths/'$PID'")).body; const n1 = p.nodes.find(n=>n.id==="'$N1'"); const n2 = p.nodes.find(n=>n.spine && n.order===1) || p.nodes.filter(n=>n.spine)[1];
    return [["done","needs_review"].includes(n1.status) && n2.status!=="locked" && /is unlocked/.test(txt("[data-testid=quiz-result]")), "paper 1 "+n1.status+", next "+n2.status];'
  check Q7 "every missed question (under 60%) became a review card, and the nav badge counts them" '
    const v = (await api("/quiz/node/'$N1'")).body; const miss = v.questions.filter(x=>x.result.score<0.6).length;
    const c = (await api("/review/count")).body.due; await waitFor(()=>q("[data-testid=nav-review-count]") || c===0);
    return [v.cards_added===miss && c===miss && (c===0 || txt("[data-testid=nav-review-count]")===String(c)), miss+" misses, "+v.cards_added+" cards, "+c+" due"];'
  check Q8 "a page link in the feedback opens the reader at that page" '
    const a = qa("[data-testid=feedback] a[href*=\"page=\"]").pop(); const pg = new URL(a.href).searchParams.get("page"); a.click();
    const ok = await waitFor(()=>location.pathname.startsWith("/read/") && q("input[aria-label=\"Page number\"]")?.value===pg, 15000);
    return [!!ok, location.pathname+location.search+" · page box "+q("input[aria-label=\"Page number\"]")?.value];'
  shot Q8-feedback-link
  go "/paths/$PID"; sleep 2
  click 'input[type=checkbox]'; sleep 1
  check Q9 "path setting: require a pass to unlock (saved on the path)" '
    const p = (await api("/paths/'$PID'")).body; return [p.require_pass===true && q("input[type=checkbox]").checked, "require_pass "+p.require_pass];'
  FIRST=$(js 'return (await api("/quiz/node/'$N1'")).body.questions.map(x=>x.prompt).join("|");')
  go "/paths/$PID/papers/$N1/quiz"; sleep 1.5
  btn "Retake with new questions"
  waitJs 40 'qa("[data-testid=question]").length===6 && !q("[data-testid=quiz-result]")'
  check Q10 "retake writes a fresh set of questions and the page says a pass is now required" '
    const ok = qa("[data-testid=question]").length===6 && !q("[data-testid=quiz-result]");
    const now = qa("[data-testid=question] h3").map(h=>norm(h.innerText)); const before = '"$(printf '%s' "$FIRST" | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')"'.split("|");
    const same = now.filter(p=>before.includes(p)).length;
    return [!!ok && same===0 && /this path requires a pass/.test(document.body.innerText), same+" of 6 prompts repeated"];'
  btn "Submit answers"
  waitJs 30 'q("[data-testid=quiz-result]")'
  check Q11 "an empty retake scores 0, but a later fail never undoes a completed paper (still needs review, attempt 2)" '
    const v = (await api("/quiz/node/'$N1'")).body;
    return [v.score===0 && v.node.status==="needs_review" && v.attempt===2 && /needs review/.test(txt("[data-testid=quiz-result]")), "score "+v.score+", status "+v.node.status+", attempt "+v.attempt];'
  shot Q11-retake-after-complete
  # the next paper's first attempt under "require a pass": attach a PDF, write its quiz, submit it empty
  N2=$(NODE2); P2=$(sql "select paper_id from path_nodes where id='$N2'")
  curl -s -H "x-paperpath-token: $(tokcurl)" -F "files=@$PDFS/authoryear.pdf" $BASE/api/library/papers/$P2/upload >/dev/null
  for i in $(seq 1 30); do s=$(sql "select parse_status from paper_files where paper_id=$P2 order by id desc limit 1"); [ "$s" = parsed ] && break; sleep 2; done
  go "/paths/$PID/papers/$N2/quiz"; sleep 1.5
  btn "Write the quiz now"
  waitJs 40 'qa("[data-testid=question]").length>=3'
  btn "Submit answers"
  waitJs 30 'q("[data-testid=quiz-result]")'
  check Q12 "require a pass, first attempt below 70%: marked retake, the next paper stays locked, the result says why" '
    const v = (await api("/quiz/node/'$N2'")).body; const p = (await api("/paths/'$PID'")).body;
    const n3 = p.nodes.filter(n=>n.spine).sort((a,b)=>a.order-b.order)[2];
    return [v.node.status==="retake" && n3.status==="locked" && /requires a pass/.test(txt("[data-testid=quiz-result]")) && /stays locked until you pass/.test(txt("[data-testid=quiz-result]")), "status "+v.node.status+", next "+n3.status+" · "+txt("[data-testid=quiz-result]").slice(0,120)];'
  shot Q12-retake-required
  ;;

R)  # spaced review
  go /review; sleep 2
  check R1 "review page: due count matches the nav badge and the API" '
    await waitFor(()=>q("[data-testid=flashcard]")); const c = (await api("/review/count")).body.due;
    return [c>0 && txt("[data-testid=due-count]")===`${c} cards due` && txt("[data-testid=nav-review-count]")===String(c), txt("[data-testid=due-count]")+" · badge "+txt("[data-testid=nav-review-count]")];'
  B0=$(js 'return (await api("/review/count")).body.due;')
  fill 'textarea[aria-label="Your answer"]' "Shared feature maps let every region be pooled into a fixed grid quickly."
  btn "Check answer"
  check R2 "check: the answer is shown, the agent grades yours and suggests a rating; intervals on each button" '
    await waitFor(()=>q("[data-testid=card-back]"));
    const b = qa(".rate button"); const sugg = b.filter(x=>x.classList.contains("sugg"));
    return [b.length===4 && sugg.length===1 && b.every(x=>norm(x.querySelector("small")?.innerText)) && /Agent grade: \d+%/.test(txt("[data-testid=grade]")), txt("[data-testid=grade]")+" · "+b.map(x=>norm(x.innerText)).join(" / ")];'
  shot R2-checked
  C1=$(js 'return q("[data-testid=flashcard]").dataset.card;')
  click '.rate button[data-rating=good]'
  check R3 "rate Good: the next card comes up, one fewer due, the session pill counts points" '
    await waitFor(()=>q("[data-testid=flashcard]")?.dataset.card!=="'$C1'");
    const c = (await api("/review/count")).body.due;
    return [c==='$B0'-1 && /1 reviewed · \+0\.5 pts/.test(document.body.innerText), c+" due · "+norm(qa("span").find(s=>/reviewed/.test(s.innerText))?.innerText)];'
  btn "Check answer"
  check R4 "an empty answer counts as Again (no grading call)" '
    await waitFor(()=>q("[data-testid=card-back]")); const s = q(".rate button.sugg")?.dataset.rating;
    return [s==="again" && !/Agent grade/.test(txt("[data-testid=grade]")), "suggested "+s+" · "+txt("[data-testid=grade]")];'
  click '.rate button[data-rating=again]'
  # the reader: a Confusing highlight and Add to review both make cards
  N1=$(NODE1); PP=$(PAPER1)
  B1=$(js 'return (await api("/review/due")).body.total;')
  go "/read/$PP?node=$N1&page=2"; sleep 2.5
  selectText '^GridPool divides every region' 0.95
  $AB find role button click --name "Highlight: Confusing" >/dev/null 2>&1 || echo "  (no Confusing tag)"; sleep 1.5
  waitJs 12 'qa(".pp-hl").length>=1'
  check R5 "a Confusing highlight becomes a review card (quote on the front)" '
    const r = (await api("/review/due")).body; const d = r.cards.find(c=>c.kind==="highlight");
    const ok = r.total==='$B1'+1;
    return [!!ok && !!d && /GridPool divides/.test(d.front), d ? d.front.slice(0,80) : "no card"];'
  shot R5-confusing
  $AB press Escape >/dev/null; sleep 0.4
  selectText 'Region-based detectors' 0.9
  js 'const m = qa("[role=menuitem]").find(b=>/^Add to review/.test(norm(b.innerText))); m?.click(); return !!m;' >/dev/null; sleep 1.5
  check R6 "selection menu → Add to review: highlighted and carded" '
    const r = (await api("/review/due")).body; const ok = r.total==='$B1'+2;
    return [ok && /added to review/i.test(toastTxt() + document.body.innerText), r.total+" cards in all (was '$B1')"];'
  go /review; sleep 2
  # work through the queue (Easy on each) to reach the done state
  for i in $(seq 1 40); do
    id=$(js 'return q("[data-testid=flashcard]")?.dataset.card || "";'); [ -z "$id" ] && break
    btn "Check answer"; waitJs 10 'q(".rate button[data-rating=easy]")'
    click '.rate button[data-rating=easy]'; waitJs 10 'q("[data-testid=flashcard]")?.dataset.card!=="'$id'"'
  done
  check R7 "an empty queue says when the next card is due" '
    return [/All done for today/.test(txt("[data-testid=due-count]")) && /next one is due/.test(document.body.innerText), norm(qa("p,div").find(e=>/next one is due/.test(e.innerText) && e.children.length<3)?.innerText)];'
  shot R7-done
  check R8 "review points stop at the daily cap (15)" '
    const t = (await api("/today")).body; const r = t.legend.find(l=>/Review/.test(l.label));
    return [r && r.points<=15 && r.points>0, JSON.stringify(r)];'
  ;;

M)  # mastery on the concept map
  PID=$(PATHID)
  go "/paths/$PID"; sleep 2
  js 'const b=qa("[role=radiogroup][aria-label=View] [role=radio], [aria-label=View] button").find(x=>norm(x.innerText)==="Concept map"); b?.click(); return !!b;' >/dev/null; sleep 1.5
  check M1 "concept map: mastery legend and coloured concept nodes after quiz + review" '
    await waitFor(()=>q("[data-testid=mastery-legend]")); const lv = qa("g.cnode").map(g=>g.dataset.level);
    const seen = lv.filter(l=>l!=="unseen");
    return [seen.length>0 && !!q("[data-testid=mastery-legend]"), seen.length+" of "+lv.length+" concepts seen: "+[...new Set(lv)].join(",")];'
  shot M1-concept-map
  CID=$(js 'return qa("g.cnode").find(g=>g.dataset.level!=="unseen")?.dataset.concept || "";')
  click "g.cnode[data-concept=\"$CID\"]"; sleep 1.2
  check M2 "concept drawer shows the mastery bar with its level, matching the API" '
    await waitFor(()=>q("[data-testid=mastery]")); const p = (await api("/paths/'$PID'")).body; const c = p.concepts.find(x=>String(x.id)==="'$CID'");
    const t = txt("[data-testid=mastery]");
    return [t.includes(Math.round(c.mastery*100)+"%") && new RegExp(c.level,"i").test(t), t+" · api "+c.level+" "+c.mastery.toFixed(2)];'
  shot M2-mastery
  ;;

T)  # Today
  go /; sleep 2
  check T1 "streak card: the seeded streak and longest, freezes" '
    await waitFor(()=>q("[data-testid=streak-current]")); const s = (await api("/streak")).body;
    return [txt("[data-testid=streak-current]")===String(s.streak.current) && s.streak.current>=40, "streak "+txt("[data-testid=streak-current]")+" · "+txt("[data-testid=streak-card]").slice(0,90)];'
  check T2 "focus points ring: today's points and goal; legend has reading, quiz, reviews, path finalised" '
    const t = (await api("/today")).body; const pc = txt("[data-testid=points-card]"); const lg = txt("[data-testid=legend]");
    const quiz = t.legend.find(l=>/Quiz/.test(l.label));
    return [pc.includes("of "+t.goal+" pts") && quiz.points>=5 && /Reading/.test(lg) && /Reviews/.test(lg) && /Path finalised/.test(lg), "points "+t.points+" / goal "+t.goal+" · "+lg];'
  js 'q("[data-testid=why-goal] summary").click(); return 1;' >/dev/null; sleep 0.5
  check T3 "Why is today's goal N? explains the rule in a sentence" '
    const d = q("[data-testid=why-goal]"); const t = (await api("/today")).body; const w = t.why || {};
    // the seeded 40+ day streak is past onboarding, so a history rule set the goal; the page shows the explanation and number from the server
    return [d.open && ["grow","plateau","ease_off"].includes(w.rule) && w.goal===t.goal && norm(d.querySelector("summary").innerText).includes(String(t.goal))
      && norm(d.innerText).includes(norm(t.why_text)), "rule "+w.rule+" · goal "+t.goal+" · "+norm(d.innerText).slice(0,120)];'
  shot T3-today
  check T4 "heatmap: 26 weeks, coloured by points against that day's goal" '
    const cells = qa(".heat i[data-day]"); const lv = cells.map(c=>c.dataset.l); const h = (await api("/streak/heatmap")).body;
    return [cells.length===h.days.length && lv.filter(l=>l!=="0").length>=40, cells.length+" days, "+lv.filter(l=>l!=="0").length+" active, avg "+h.avg_points];'
  check T5 "current path card: now reading, up next, mastery count, Continue / Quiz / Open path" '
    const p = txt("[data-testid=path-card]");
    return [/R-CNN and fast object detection/.test(p) && /Now reading/.test(p) && /Concepts mastered/.test(p) && /Open path/.test(p), p.slice(0,180)];'
  check T6 "due card: review count from the API, the paper that needs a retake" '
    const t = (await api("/today")).body; const d = txt("[data-testid=due-card]");
    return [d.includes(String(t.due.review)) && (t.due.retakes.length===0 || /retake/i.test(d)), "review "+t.due.review+", retakes "+t.due.retakes.length+" · "+d.slice(0,140)];'
  fill '[data-testid=due-card] input' "diffusion models"
  btn "Build"
  check T7 "quick build: opens New path with the topic filled in" '
    await waitFor(()=>location.pathname==="/paths/new"); return [q("#topic-in")?.value==="diffusion models", location.pathname+location.search+" · "+q("#topic-in")?.value];'
  go /; sleep 1.5
  click '[data-testid=now-reading]'; sleep 2
  check T8 "sidebar Now reading opens the current path paper in the reader, with its stepper" '
    const n = (await api("/today")).body.path.now; await waitFor(()=>q("nav.psteps") || /No PDF/.test(document.body.innerText), 5000);
    const back = qa("a").find(a=>norm(a.innerText)==="Path");
    return [location.pathname==="/read/"+n.paper_id && location.search.includes(n.id) && (!!q("nav.psteps") || /No PDF/.test(document.body.innerText)) && !!back, location.pathname+location.search+" · "+n.short+(q("nav.psteps")?" · stepper":" · no PDF yet, Get the PDF offered")+" · back link: Path"];'
  ;;

H)  # Preferences → Habit
  go /preferences/habit; sleep 1.5
  fill '#h-floor' "30"; fill '#h-ceil' "20"
  check H1 "a ceiling below the floor is refused before saving" '
    const save = qa("button").find(b=>norm(b.innerText)==="Save");
    return [save.disabled && /ceiling can.t be below the floor/.test(document.body.innerText), "save disabled "+save.disabled];'
  fill '#h-floor' "12"; fill '#h-ceil' "90"
  pick '#h-hour' "3"
  btn "Save"
  check H2 "floor, ceiling and day start are saved" '
    const s = await waitFor(async()=>{ const x = (await api("/settings/habit")).body; return x.daily_goal_floor===12 && x; }, 5000) || (await api("/settings/habit")).body;
    return [s.daily_goal_floor===12 && s.daily_goal_ceiling===90 && s.day_rollover_hour===3, JSON.stringify({floor:s.daily_goal_floor,ceil:s.daily_goal_ceiling,hour:s.day_rollover_hour})];'
  js 'const l = qa("label").find(x=>/Remind me if the goal/.test(x.innerText)); l.querySelector("input").click(); return 1;' >/dev/null; sleep 1.5
  fill 'input[aria-label="Reminder time"]' "20:30"
  btn "Save"
  check H3 "daily reminder: switched on with a time; the page says how it is shown and offers the CLI for no-tab reminders" '
    const s = await waitFor(async()=>{ const x = (await api("/settings/habit")).body; return x.reminder_enabled && x; }, 5000) || (await api("/settings/habit")).body;
    const n = await waitFor(()=>/--at 20:30/.test(txt("[data-testid=notify-state]")) && txt("[data-testid=notify-state]"), 3000) || txt("[data-testid=notify-state]");
    return [s.reminder_enabled && s.reminder_time==="20:30" && /paperpath remind install --at 20:30/.test(n), n.slice(0,160)];'
  shot H3-habit
  # put the defaults back so later sections see the usual goal
  apiSh PUT /settings/habit '{"daily_goal_floor":15,"daily_goal_ceiling":60,"day_rollover_hour":4,"require_quiz_pass":false,"reminder_enabled":false,"reminder_time":"21:00"}' >/dev/null
  ;;

L)  # the reminder outside the browser
  cd "${0:A:h}/../.."
  out=$(PAPERPATH_HOME=$HOMEDIR PAPERPATH_DEV=1 PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring uv run paperpath remind check 2>&1)
  shcheck L1 "paperpath remind check: says how many points are left today" $(echo "$out" | grep -qiE "points? (to go|left)|goal met" && echo 1 || echo 0) "$(echo "$out" | tail -1)"
  out=$(PAPERPATH_HOME=$HOMEDIR uv run paperpath remind install --at 21:15 --dry-run 2>&1)
  shcheck L2 "paperpath remind install --dry-run: a launchd job at 21:15, nothing written" $(echo "$out" | grep -q "dev.paperpath.remind" && echo "$out" | grep -q "<integer>21</integer>" && [ ! -f ~/Library/LaunchAgents/dev.paperpath.remind.plist ] && echo 1 || echo 0) "$(echo "$out" | grep -c . ) lines; label $(echo "$out" | grep -o 'dev.paperpath.remind' | head -1)"
  ;;

O)  # live: Claude Code (haiku) routed to quiz + grader; one quiz written and graded (two model calls)
  if ! command -v claude >/dev/null 2>&1; then shcheck O1 "live quiz on Claude Code" 0 "skipped: claude CLI not available"; exit 0; fi
  apiSh POST /providers '{"kind":"claude_code","model":"haiku","name":"Claude Code"}' >/dev/null
  CC=$(apiSh GET /providers | python3 -c "import json,sys; print(next(p['id'] for p in json.load(sys.stdin) if p['name']=='Claude Code'))")
  apiSh PUT /routing "{\"quiz\": \"$CC\", \"grader\": \"$CC\"}" >/dev/null
  N1=$(NODE1); PID=$(PATHID)
  go "/paths/$PID/papers/$N1/quiz"; sleep 1.5
  btn "Retake with new questions"
  waitJs 300 'qa("[data-testid=question]").length>=3 || /couldn.t be written/.test(document.body.innerText)' || echo "  (live quiz still being written)"
  check O1 "Claude Code writes a quiz from the paper (default provider unchanged)" '
    const qs = qa("[data-testid=question]"); const d = (await api("/providers")).body.find(p=>p.is_default);
    return [qs.length>=3 && d?.name!=="Claude Code" && qs.filter(e=>e.dataset.kind==="mcq").every(e=>e.querySelectorAll("label.opt").length===4), qs.length+" questions · first: "+norm(qs[0]?.querySelector("h3")?.innerText).slice(0,90)];'
  shot O1-live-quiz
  LIVE=("GridPool pools every region of interest from one shared convolutional feature map into a fixed grid, so the network runs once per image instead of once per region." "It shares computation across regions." "Region proposals.")
  answerQuiz 0 LIVE
  btn "Submit answers"
  waitJs 300 'q("[data-testid=quiz-result]") || /Grading failed/.test(document.body.innerText)' || echo "  (live grading still running)"
  check O2 "…and grades the short answers with written feedback" '
    const fb = qa("[data-testid=question][data-kind=short] [data-testid=feedback]").map(f=>norm(f.innerText));
    return [!!q("[data-testid=quiz-result]") && fb.length>=1 && fb.every(f=>f.length>30), fb.map(f=>f.slice(0,70)).join(" | ")];'
  shot O2-live-graded
  ;;

W)  # layout: phone width and desktop
  PID=$(PATHID); N1=$(NODE1)
  $AB set viewport 390 844 >/dev/null 2>&1; sleep 0.5
  for u in "/" "/review" "/paths/$PID/papers/$N1/quiz" "/preferences/habit"; do
    go "$u"; sleep 1.8
    id="W$(( ${W_N:=0} + 1 ))"; W_N=$(( W_N + 1 ))
    check $id "390 px: $u has no sideways page scroll and nothing pokes out" '
      const de = document.documentElement; const over = qa("main *").filter(e=>{const r=e.getBoundingClientRect(); return r.width>0 && r.right>innerWidth+1 && !e.closest(".heat,.graph-box,pre,.overflow-x-auto,nav.tabs");}).length;
      return [de.scrollWidth<=innerWidth+1 && over===0, "scrollWidth "+de.scrollWidth+" / "+innerWidth+", "+over+" elements past the edge"];'
  done
  go /; sleep 1.5; shot W1-today-390
  $AB set viewport 1280 900 >/dev/null 2>&1; go /; sleep 1.5
  check W5 "1280 px: Today puts streak, points and heatmap in one row and the path and due cards in the next" '
    const t = (s)=>q(s).getBoundingClientRect().top; const a=t("[data-testid=streak-card]"), b=t("[data-testid=points-card]"), c=t("[data-testid=path-card]"), d=t("[data-testid=due-card]");
    return [Math.abs(a-b)<2 && Math.abs(c-d)<2 && c>a, "row tops "+[a,b,c,d].map(Math.round).join(", ")];'
  ;;

Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors$( [ "$n" != 0 ] && $AB errors 2>&1 | head -3 | tr '\n' ' ')"
  ;;
esac
