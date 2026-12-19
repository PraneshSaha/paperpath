#!/bin/zsh
# M10a acceptance (docs/phases/M10a.md): a primary paper follows passes → quiz → implementation → finish,
# driven through a real, headed browser.
# Usage: m10a.sh <section>   run order: A P R N Z
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), PDFS (fixture PDFs), HOMEDIR (the scratch server's data folder),
# BASE. The path rows are written straight into the scratch DB (building a path needs the synthetic world;
# the steps are what's tested here). The quiz's grading is M4's (m4.sh); here passing it is a node status.
set -u
source "${0:A:h}/lib.sh"
SEC=${1:?section}
: ${PDFS:?} ${HOMEDIR:?}
DB=$HOMEDIR/paperpath.db
NOW=2026-12-19T10:00:00+00:00

PRELUDE="$PRELUDE
const bar=()=>q('[data-testid=primary-steps]');
const stepEl=(id)=>q('[data-testid=primary-steps] [data-step='+id+']');
const panel=()=>q('aside[aria-label=\"Reader panel\"]');
const cardEl=(id)=>q('[data-card='+id+']');
const btnIn=(el,name)=>[...(el?.querySelectorAll('button,a')||[])].find(b=>norm(b.innerText)===name||b.getAttribute('aria-label')===name);"

tokcurl() { curl -s $BASE/ | grep -o 'paperpath-token" content="[^"]*' | cut -d'"' -f3; }
apiSh() {  # apiSh METHOD PATH [json]
  local t=$(tokcurl)
  if [ $# -ge 3 ]; then curl -s -X $1 -H "x-paperpath-token: $t" -H 'content-type: application/json' -d "$3" $BASE/api$2
  else curl -s -X $1 -H "x-paperpath-token: $t" $BASE/api$2; fi
}
waitJs() {
  local i r; for i in $(seq 1 $(( $1 / 2 ))); do
    r=$(js "return !!($2);"); [ "$r" = True ] || [ "$r" = true ] && return 0; sleep 2
  done; return 1
}
waitIdle() {
  local i; for i in $(seq 1 ${1:-150}); do
    apiSh GET /library/papers | python3 -c 'import json,sys
d=json.load(sys.stdin); busy=[i for i in d["items"] if i.get("job") or (i["file"] and i["file"]["parse_status"] in ("queued","parsing"))]
sys.exit(1 if busy else 0)' && return 0
    sleep 2
  done; return 1
}
paperId() { apiSh GET /library/papers | python3 -c "import json,re,sys; print(next(i['id'] for i in json.load(sys.stdin)['items'] if re.search(r'$1', i['title'] or '', re.I)))"; }
sql() { sqlite3 "$DB" "$1"; }
openRead() { go "/read/$1$2"; waitJs 30 "qa('.textLayer span').length>0" || echo "  (reader didn't load)"; sleep 1.5; }
clickStep() { js "stepEl('$1').click(); return 1;" >/dev/null; sleep 0.8; }

case $SEC in
A)  # two papers; GridPool is primary on an active path (implementable: partial, levels 1–2), with a written quiz
  TOK=$(tokcurl)
  curl -s -H "x-paperpath-token: $TOK" -F "files=@$PDFS/gridpool.pdf" -F "files=@$PDFS/injected.pdf" $BASE/api/library/import >/dev/null
  sleep 2; waitIdle
  G=$(paperId "^GridPool"); O=$(paperId "^(?!GridPool)")
  sql "INSERT INTO paths(id, title, input_kind, status, created_at, updated_at) VALUES ('pa','Object detection','topic','active','$NOW','$NOW');
       INSERT INTO path_nodes(id, path_id, paper_id, order_idx, is_on_spine, status, implementability) VALUES ('ndg','pa',$G,0,1,'reading','partial');
       INSERT INTO path_nodes(id, path_id, paper_id, order_idx, is_on_spine, status, implementability) VALUES ('ndo','pa',$O,1,1,'available','none');
       INSERT INTO path_primary(path_id, paper_id, is_primary, decided_at) VALUES ('pa',$G,1,'$NOW');
       INSERT INTO quizzes(id, path_node_id, paper_id, status, created_at) VALUES ('qz','ndg',$G,'ready','$NOW');
       INSERT INTO quiz_questions(id, quiz_id, idx, qtype, prompt) VALUES ('qq','qz',0,'short','Why does GridPool use a fixed grid?');"
  r=$(apiSh GET /papers/$G/steps)
  shcheck A1 "the steps API sees a primary paper at its first pass" $(echo "$r" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(1 if d["primary"] and d["next"]=="passes" else 0)') "$(echo $r | cut -c1-160)"
  ;;

P)  # the whole sequence in the reader
  G=$(paperId "^GridPool")
  openRead $G "?node=ndg"
  shot P1-primary-opens
  check P1 "a primary paper opens with the step bar and its passes in view" '
    return [!!bar() && bar().dataset.next==="passes" && !q("[aria-pressed][title=\"Mark finished\"]") && panel() && /Passes/.test(q("aside nav [aria-current=page]")?.innerText||"") && !!q("[data-testid=passes-button]"),
      "next "+bar()?.dataset.next+", panel tab "+norm(q("aside nav [aria-current=page]")?.innerText||"")];'
  check P2 "passes go in order: 2–5 wait, the quiz, implementation and Finish are locked" '
    return [!!q("[data-testid=pass-locked-2]") && !!q("[data-testid=pass-locked-5]") && ["quiz","impl","finish"].every(i=>stepEl(i)?.classList.contains("off")) && /After the five passes/.test(cardEl("quiz")?.innerText||"") && q("[data-testid=steps-finish]")?.disabled,
      ["quiz","impl","finish"].map(i=>i+":"+stepEl(i)?.className).join(" ")];'
  clickStep finish
  shot P3-before-finish
  check P3 "Finish early lists what is left" 'const b=q("[data-testid=before-finish]"); return [!!b && /pass 1/.test(b.innerText) && /quiz/.test(b.innerText) && /implementation level 2/.test(b.innerText), norm(b?.innerText||"")];'
  $AB press Escape >/dev/null; sleep 0.4
  go "/paths/pa/papers/ndg/quiz"; waitJs 15 'q("[data-testid=quiz-locked]") || q("textarea")'
  shot P4-quiz-locked
  check P4 "the quiz page says it opens after the passes, with no questions" 'return [!!q("[data-testid=quiz-locked]") && !q("textarea"), norm(q("[data-testid=quiz-locked]")?.innerText||"").slice(0,90)];'
  openRead $G "?node=ndg"
  for n in 1 2 3 4 5; do
    js "q('[data-testid=done-$n]')?.click(); return 1;" >/dev/null; sleep 1.2
  done
  check P5 "marking the five passes in order unlocks the quiz" 'return [bar()?.dataset.next==="quiz" && /Passes 5\/5/.test(bar().innerText) && /Ready/.test(cardEl("quiz")?.innerText||"") && !qa("[data-testid^=pass-locked]").length, "next "+bar()?.dataset.next+"; "+norm(cardEl("quiz")?.innerText||"").slice(0,60)];'
  shot P5-quiz-unlocked
  go "/paths/pa/papers/ndg/quiz"; waitJs 15 'q("textarea") || q("[data-testid=quiz-locked]")'
  check P6 "…and the quiz now shows its question" 'return [!q("[data-testid=quiz-locked]") && /fixed grid/.test(document.body.innerText), q("textarea") ? "question shown" : "no question"];'
  sql "UPDATE path_nodes SET status = 'done' WHERE id = 'ndg';"   # passing the quiz (graded by M4's flow)
  openRead $G "?node=ndg"
  check P7 "a passed quiz unlocks implementation: levels 1 and 2 are required" 'return [bar()?.dataset.next==="impl" && /Implement 0\/2/.test(bar().innerText) && /Open implementation/.test(cardEl("impl")?.innerText||""), norm(cardEl("impl")?.innerText||"").slice(0,120)];'
  sql "INSERT INTO impl_exercises(id, path_node_id, paper_id, created_at) VALUES ('ex','ndg',$G,'$NOW');
       INSERT INTO impl_levels(id, exercise_id, level, status, passed_at, created_at) VALUES ('l1','ex',1,'ready','$NOW','$NOW'),('l2','ex',2,'ready','$NOW','$NOW');"
  openRead $G "?node=ndg"
  check P8 "with every level passed, Finish is offered" 'return [bar()?.dataset.next==="finish" && !stepEl("finish").classList.contains("off") && !q("[data-testid=steps-finish]")?.disabled, "next "+bar()?.dataset.next];'
  clickStep finish; sleep 1
  shot P9-finished
  check P9 "Finish marks it finished" 'return [/Finished/.test(stepEl("finish")?.innerText||"") && bar()?.dataset.next==="finished", norm(stepEl("finish")?.innerText||"")];'
  ;;

R)  # a paper finished before it was primary is reopened when it becomes primary, with a notice said once
  O=$(paperId "^(?!GridPool)")
  apiSh PUT /papers/$O/progress '{"page":0,"finished":true}' >/dev/null
  r=$(apiSh PUT /paths/pa/primary/$O '{"value":true}')
  openRead $O "?node=ndo"
  shot R1-reopened
  check R1 "made primary after finishing: reopened, with the notice and what is left" 'const n=q("[data-testid=steps-reopened]"); return [!!n && /open again/.test(n.innerText) && /pass 1/.test(n.innerText) && bar()?.dataset.next==="passes", norm(n?.innerText||"").slice(0,120)];'
  js 'btnIn(q("[data-testid=steps-reopened]"),"OK").click(); return 1;' >/dev/null; sleep 1
  openRead $O "?node=ndo"
  check R2 "…the notice goes once dismissed" 'return [!q("[data-testid=steps-reopened]"), "notice "+!!q("[data-testid=steps-reopened]")];'
  ;;

N)  # not primary: today's Mark finished, and reading to the end finishes it
  apiSh PUT /paths/pa/primary/$(paperId "^(?!GridPool)") '{"value":false}' >/dev/null
  O=$(paperId "^(?!GridPool)")
  openRead $O ""
  check N1 "a paper that isn't primary keeps the plain Mark finished (and the Passes button)" 'return [!bar() && !!q("[title=\"Mark finished\"]") && !!q("[data-testid=passes-button]"), "bar "+!!bar()];'
  js 'q("[title=\"Mark finished\"]").click(); return 1;' >/dev/null; sleep 1
  check N2 "…and it finishes with no steps" 'return [/^Finished/.test(norm(q("[title=\"Mark finished\"]")?.innerText||"")), norm(q("[title=\"Mark finished\"]")?.innerText||"")];'
  ;;

Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors$( [ "$n" != 0 ] && $AB errors 2>&1 | head -3 | tr '\n' ' ')"
  ;;
esac
