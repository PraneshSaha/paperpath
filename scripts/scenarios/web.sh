#!/bin/zsh
# Path-builder search scenarios (docs/testing/web-search-scenarios.md), driven through a real, headed browser.
# Usage: web.sh <section>   up · W (fake planner, which has a web search) · O (live: local Ollama) · Z · down
# Needs: AB, EVIDENCE, RESULTS (see lib.sh), HOMEDIR (server data folder), WORK (scratch: logs, keyring).
# Port 7917. The scholarly sources are the offline synthetic world; in O the model is local Ollama, so
# nothing leaves this machine.
set -u
HERE=${0:A:h}
ROOT=${HERE:h:h}
: ${BASE:=http://127.0.0.1:7917}
source "$HERE/lib.sh"
SEC=${1:?section}
: ${HOMEDIR:?} ${WORK:?}
: ${OLLAMA_MODEL:=qwen3.5:4b}
DB=$HOMEDIR/paperpath.db
PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const logTxt=()=>norm(q('[aria-label=\"Build log\"]')?.innerText);
const stepTxt=(s)=>norm(q('[aria-label=\"Build log\"] [data-step=\"'+s+'\"]')?.innerText);
const webCard=()=>q('[aria-labelledby=\"web-h\"]');"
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
seg() { js "const b=qa('[role=radiogroup][aria-label=\"$1\"] [role=radio], [aria-label=\"$1\"] button').find(x=>norm(x.innerText).startsWith('$2')); if(!b) return 'missing'; b.click(); return 'ok';" >/dev/null; sleep $PAUSE; }
buildTopic() {  # buildTopic "<topic>" SECS — through the form; waits until the build ends
  go /paths/new; sleep 1
  fill '#topic-in' "$1"
  seg Depth Quick
  btn "Build path"
  waitJs ${2:-90} "q('[aria-label=\"Build log\"]') && /done|failed/.test(norm(q('[aria-label=\"Build log\"]').innerText.split('\n')[1]))" || echo "  (build didn't end)"
  sleep 1
}
server_up() {
  (cd "$ROOT" && PYTHONPATH=$ROOT PAPERPATH_HOME=$HOMEDIR PAPERPATH_DEV=1 PAPERPATH_SCHOLAR=synthetic \
    PYTHON_KEYRING_BACKEND=tests.backend.fixtures.file_keyring.FileKeyring PP_TEST_KEYRING=$WORK/keyring.json \
    nohup uv run paperpath serve --port ${BASE##*:} >> $WORK/server.log 2>&1 & echo $! > $WORK/server.pid)
  for i in $(seq 1 60); do curl -s $BASE/api/health >/dev/null && return 0; sleep 1; done; echo "  (server didn't start)"
}
server_down() {
  [ -s "$WORK/server.pid" ] || return 0
  local p=$(cat "$WORK/server.pid"); pkill -TERM -P $p 2>/dev/null; kill -TERM $p 2>/dev/null
  for i in $(seq 1 20); do curl -s $BASE/api/health >/dev/null || break; sleep 0.5; done
  : > "$WORK/server.pid"
}

case $SEC in
up)
  mkdir -p $HOMEDIR
  server_up
  apiSh POST /providers '{"kind":"api","provider":"test","model":"planner","name":"Fake planner"}' >/dev/null
  echo "up: app $BASE"
  ;;
down)
  server_down
  ;;
W)  # the fake planner reports a web search, like DeepSeek's deepseek-flash or an Anthropic/OpenAI key
  go /preferences/data-sources
  check W1 "Data sources: a web search card, on by default, naming the provider that will search" '
    const c = await waitFor(()=>webCard()?.querySelector("[data-testid=web-search-status][data-reason]") && webCard());
    if (!c) return [false, "no web search card"];
    const ds = (await api("/settings/data-sources")).body; const w = ds.web_search;
    const box = c.querySelector("input[type=checkbox]"); const reason = c.querySelector("[data-testid=web-search-status]").dataset.reason;
    const pill = norm(c.querySelector("h2")?.parentElement?.parentElement?.innerText);
    // server: on, and the routed Fake planner searches itself; page: the switch, the plan and the pill follow it
    return [ds.path_web_search === true && w.available && !w.fallback && !w.chosen && w.provider === "Fake planner"
      && box?.checked === true && reason === "self" && pill.includes(w.provider), JSON.stringify(w)+" · reason "+reason];'
  $AB scrollintoview '[aria-labelledby="web-h"]' >/dev/null 2>&1; shot W1-data-sources-on
  buildTopic "R-CNN and how object detection got fast" 90
  PID=$(sql "select id from paths order by created_at desc limit 1")
  # what the steps stored (result_json), to compare the log against
  stepJson() { sql "select coalesce(result_json,'null') from path_build_steps where path_id='$PID' and step='$1'"; }
  INTENT=$(stepJson intent); WEB=$(stepJson web)
  check W2 "the topic step searched the paper database before answering, and the log says what it searched" '
    const r = '"${INTENT:-null}"'; const s = (r && r.searches) || [];
    const st = (await api("/paths/'"$PID"'")).body.steps.find(x=>x.step==="intent");
    const li = q("[aria-label=\"Build log\"] [data-step=intent]");
    // one search, against OpenAlex, stored by the step; the log shows exactly what was stored
    return [s.length === 1 && /^OpenAlex:/.test(s[0]) && st?.status === "ok" && li?.dataset.status === "ok"
      && norm(li.querySelector(".det")?.innerText) === norm(st.detail) && st.detail.includes(s[0]), JSON.stringify(s)];'
  check W3 "a new “Search the web” step names the provider and what it found" '
    const r = '"${WEB:-null}"'; const ps = (r && r.papers) || [];
    const li = q("[aria-label=\"Build log\"] [data-step=web]"); const d = norm(li?.querySelector(".det")?.innerText);
    // the step (2nd in the log) ran on the Fake planner by itself, found 4 papers incl. Focal loss, and the log lists each
    const idx = qa("[aria-label=\"Build log\"] [data-step]").map(e=>e.dataset.step).indexOf("web");
    return [li?.dataset.status === "ok" && idx === 1 && r.provider === "Fake planner (planner)" && !r.for && !r.chosen
      && ps.length === 4 && ps.some(p=>/focal loss/i.test(p.title)) && ps.every(p=>d.includes(norm(p.title).slice(0,40))) && d.includes(r.provider),
      (r ? r.provider : "no result")+" · "+ps.map(p=>p.title.slice(0,30)).join(" | ")];'
  check W4 "web finds are matched to real records: 3 of 4 matched, the made-up one is named and left out" '
    const r = '"${WEB:-null}"'; const ps = (r && r.papers) || [];
    const st = (await api("/paths/'"$PID"'")).body.steps.find(x=>x.step==="seeds");
    // (landmark lines use the same ✓/✗ marks, so only lines naming a web paper count)
    const miss = (st?.detail||"").split("\n").filter(l=>l.startsWith("✗ "));
    const left = ps.filter(p=>miss.some(l=>l.includes(p.title.slice(0,40))));
    // of the 4 web papers, the made-up one is the only one left out; the other 3 resolved
    return [st?.status === "ok" && ps.length === 4 && left.length === 1 && /imaginary/i.test(left[0].title)
      && norm(q("[aria-label=\"Build log\"] [data-step=seeds] .det")?.innerText) === norm(st.detail),
      (ps.length - left.length)+" of "+ps.length+" matched; left out: "+left.map(p=>p.title).join(", ")];'
  check W5 "the draft is built, and the made-up paper is nowhere in it" '
    const p = (await api("/paths/'"$PID"'")).body;
    const titles = (p.nodes||[]).map(n=>n.title);
    return [p.status === "draft" && titles.length > 0 && !titles.some(x=>/imaginary/i.test(x)), p.status+" · "+titles.length+" papers"];'
  $AB scrollintoview '[aria-label="Build log"]' >/dev/null 2>&1; shot W2-build-log-web
  # off: the switch in Data sources
  go /preferences/data-sources; sleep 1.5
  js 'const b=webCard().querySelector("input[type=checkbox]"); b.scrollIntoView({block:"center"}); return "ok";' >/dev/null
  click '[aria-labelledby="web-h"] input[type="checkbox"]'; sleep 1
  go /preferences/data-sources; sleep 1.5
  check W6 "turned off: the card says off, and it is saved (reloaded)" '
    const c = await waitFor(()=>webCard());
    const t = norm(c.innerText); const box = c.querySelector("input[type=checkbox]");
    return [/\boff\b/.test(t) && box.checked === false, t.slice(0,80)];'
  shot W3-data-sources-off
  buildTopic "Mask R-CNN instance segmentation" 90
  check W7 "with it off, the web step is skipped and says why; the build still completes from OpenAlex and arXiv" '
    const t = stepTxt("web"); const d = stepTxt("done");
    return [/Skipped: web search is off in Preferences → Data sources\. Seeds come from OpenAlex and arXiv\./.test(t) && /Draft ready/.test(d), t.slice(0,200)];'
  check W8 "the topic step still searches with web search off" '
    const t = stepTxt("intent"); return [/searched 1×: OpenAlex/.test(t), t.slice(0,160)];'
  shot W4-build-log-skipped
  # back on, then route the path builder to a provider with no web search
  apiSh PUT /settings/data-sources '{"path_web_search": true}' >/dev/null
  OL=$(apiSh POST /providers "{\"kind\":\"ollama\",\"model\":\"$OLLAMA_MODEL\",\"name\":\"Ollama\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  apiSh PUT /routing "{\"path_builder\": \"$OL\"}" >/dev/null
  go /preferences/data-sources; sleep 1.5
  check W9 "routed to Ollama (no web search): the card says the Fake planner you also added runs the search for it" '
    const t = norm((await waitFor(()=>webCard())).innerText);
    return [/on · Fake planner/.test(t) && /Ollama \('"$OLLAMA_MODEL"'\) builds the path but has no web search, so Fake planner \(planner\) runs the search/.test(t), t.slice(0,260)];'
  $AB scrollintoview '[aria-labelledby="web-h"]' >/dev/null 2>&1; shot W5-data-sources-fallback
  # a fake provider without web search builds the path; the Fake planner searches for it
  NW=$(apiSh POST /providers '{"kind":"api","provider":"test","model":"planner-no-web","name":"Fake no-web"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
  apiSh PUT /routing "{\"path_builder\": \"$NW\"}" >/dev/null
  buildTopic "R-CNN detectors" 90
  check W10 "a build on a provider without web search: the Fake planner searched the web for it, and the log says so" '
    const t = stepTxt("web"); return [/Fake planner \(planner\) searched the web for Fake no-web \(planner-no-web\), which can.t: 4 papers recommended/.test(t), t.slice(0,200)];'
  FP=$(sql "select id from providers where name='Fake planner'")
  WS=$(sql "select provider_id from agent_runs where agent='path_web_scout' order by created_at desc, rowid desc limit 1")
  OTHER=$(sql "select group_concat(distinct provider_id) from (select provider_id from agent_runs where agent in ('path_intent','path_concepts','path_pedagogy') order by created_at desc, rowid desc limit 3)")
  shcheck W11 "the search ran on the Fake planner; the topic, concept and pedagogy steps on the routed provider" \
    $([ "$WS" = "$FP" -a "$OTHER" = "$NW" ] && echo 1 || echo 0) "web scout on $WS (Fake planner $FP); others on $OTHER (routed $NW)"
  $AB scrollintoview '[aria-label="Build log"]' >/dev/null 2>&1; shot W6-build-log-fallback
  # "Search with": pick the provider yourself
  go /preferences/data-sources; sleep 1.5
  check W12 "Search with lists Automatic plus only the providers that can search (not Ollama, not the no-web fake)" '
    const s = await waitFor(()=>q("#web-provider")); const opts = [...s.options].map(o=>norm(o.textContent));
    return [JSON.stringify(opts) === JSON.stringify(["Automatic","Fake planner (planner)"]) && s.value === "" && !s.disabled, JSON.stringify(opts)];'
  pick '#web-provider' "$FP"; sleep 1
  go /preferences/data-sources; sleep 1.5
  check W13 "picked: saved across a reload, and the card says it runs the search as you chose" '
    const s = await waitFor(()=>q("#web-provider")); const t = norm(webCard().innerText);
    return [s.value === "'"$FP"'" && /Fake planner \(planner\) runs the search, as you chose; Fake no-web \(planner-no-web\) builds the path/.test(t), s.value+" · "+t.slice(t.indexOf("Fake planner (planner) runs"), t.indexOf("Fake planner (planner) runs")+110)];'
  $AB scrollintoview '[aria-labelledby="web-h"]' >/dev/null 2>&1; shot W7-search-with
  buildTopic "Feature pyramid detectors" 90
  check W14 "the build log says the search ran on your choice" '
    const t = stepTxt("web"); return [/Fake planner \(planner\) searched the web \(your choice under Search with\): 4 papers recommended/.test(t), t.slice(0,160)];'
  ;;
O)  # live: a real local model (Ollama) on the topic step, with the search tools; its web step is skipped
  buildTopic "diffusion models for image generation" 600
  check O1 "live (Ollama): the topic step ran on the real model and the log lists the searches it chose" '
    const t = stepTxt("intent"); return [/TopicSpec\{/.test(t), t.slice(0,320)];'
  check O2 "live (Ollama): Ollama has no web search, so the Fake planner (also added) searched for it" '
    const t = stepTxt("web"); return [/searched the web for Ollama \('"$OLLAMA_MODEL"'\), which can.t/.test(t), t.slice(0,160)];'
  shot O1-build-log-ollama
  echo "  agent runs: $(sql "select agent||' '||status||' '||coalesce(input_tokens,'-')||'/'||coalesce(output_tokens,'-')||' '||duration_ms||'ms' from agent_runs where provider_id like 'pv-%' and agent='path_intent' order by created_at desc limit 1")"
  echo "  intent searches: $(sql "select result_json from path_build_steps where step='intent' order by updated_at desc limit 1" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("searches"))')"
  ;;
Z)
  n=$(page_errors)
  shcheck Z1 "no page errors during the run" $([ "$n" = 0 ] && echo 1 || echo 0) "$n errors"
  key=$(grep -c "sk-\|rp_" $WORK/server.log 2>/dev/null || true)
  shcheck Z2 "no key-looking strings in the server log" $([ "${key:-0}" = 0 ] && echo 1 || echo 0) "${key:-0} matches"
  ;;
esac
