#!/bin/zsh
# M0 acceptance scenarios (docs/testing/M0-scenarios.md), driven through a real browser.
# Usage: m0.sh <section>   sections: A B C D E F1 F2 F3 R F4  (R = after a server restart)
# Safety: fake keys only. The fake OpenAI key targets an unreachable localhost URL. The fake S2 key is
# never tested. No OpenAlex email is set while a build runs.
set -u
source "${0:A:h}/lib.sh"
pickl() { $AB select "$1" "$2" --by label >/dev/null 2>&1 || echo "  (select failed: $1=$2)"; sleep $PAUSE; }
# API helpers, as in the other milestone scripts; prov(name) is a provider with its saved test result
PRELUDE="$PRELUDE
const tok=()=>q('meta[name=paperpath-token]').content;
const api=async(p,o={})=>{const r=await fetch('/api'+p,{...o,headers:{'x-paperpath-token':tok(),...(o.json?{'content-type':'application/json'}:{}),...(o.headers||{})},body:o.json?JSON.stringify(o.json):o.body}); const t=await r.text(); try{return {status:r.status,body:JSON.parse(t)}}catch{return {status:r.status,body:t}}};
const prov=async(n)=>(await api('/providers')).body.find(p=>p.name===n);
const lastTest=async(n)=>(await prov(n))?.capabilities?.last_test ?? null;
const routing=async()=>(await api('/routing')).body.routing;
const catalogue=async()=>(await api('/providers/catalogue')).body;
const ds=async()=>(await api('/settings/data-sources')).body;"
SEC=${1:?section}

case $SEC in
A)
  go /
  check A1 "shell, nav and first-run state" '
    const nav = txt("nav[aria-label=Main]");
    const want = ["New path","Today","Paths","Library","Review","Preferences","Now reading"];
    const miss = want.filter(w => !nav.toLowerCase().includes(w.toLowerCase()));
    const ok = !miss.length && nav.includes("No AI provider yet") && (await waitFor(()=>nav.includes("live") || txt("nav[aria-label=Main]").includes("live")));
    return [ok, miss.length ? "missing "+miss : "nav complete, no provider, live"];'
  shot A1-shell
  # every milestone has landed, so no route shows a "Coming in M<n>" placeholder; each renders its own page
  for pair in "/|[data-testid=streak-card]" "/paths|main h1" "/library|main h1" "/review|[data-testid=due-count]" "/paths/new|main h1" \
              "/preferences/compute|[data-testid=local-runner]" "/preferences/habit|main h1"; do
    p=${pair%%|*}; sel=${pair#*|}; go $p
    check A2 "$p renders its page, not a placeholder" "const el = await waitFor(()=>q('$sel'));
      const soon = qa('main .label').map(e=>norm(e.innerText)).filter(t=>/^coming in m\\d/i.test(t));
      return [!!el && !soon.length && location.pathname === '$p', el ? (soon[0] || norm(el.innerText).slice(0,40)) : 'no $sel'];"
  done
  n=$(page_errors); shcheck A2 "no page errors while navigating" $([ "$n" = 0 ] && echo 1 || echo 0) "$n uncaught errors"
  go /nope
  check A3 "unknown URL → not-found page with a way back" '
    const t = await waitFor(()=>txt("main")); const a = qa("main a").find(x=>x.getAttribute("href")==="/");
    return [t.includes("Page not found") && !!a, t.slice(0,80)];'
  shot A3-notfound
  $AB find text "Go to Today" click >/dev/null 2>&1; sleep 1
  check A3 "…and the link goes home" 'return [location.pathname === "/", location.pathname];'
  for pair in "/preferences/roles:Preferences" "/paths/spike:Spike B: deterministic path builder"; do
    p=${pair%%:*}; h=${pair#*:}; go $p
    check A4 "deep link $p renders" "const h = await waitFor(()=>txt('h1')); return [h === '$h', h];"
  done
  check A5 "API needs the token; header works" '
    const tok = q("meta[name=paperpath-token]").content; const st = async (u,o)=>(await fetch(u,o)).status;
    const r = {none: await st("/api/settings"), header: await st("/api/settings",{headers:{"x-paperpath-token":tok}}),
      wrong: await st("/api/settings",{headers:{"x-paperpath-token":"nope"}}),
      put: await st("/api/settings",{method:"PUT",headers:{"content-type":"application/json"},body:"{}"})};
    return [r.none===403 && r.header===200 && r.wrong===403 && r.put===403, JSON.stringify(r)];'
  check A6 "?t= token refused outside events/files" '
    const tok = q("meta[name=paperpath-token]").content; const s = (await fetch("/api/settings?t="+tok)).status;
    return [s === 403, "status "+s];'
  ;;

B)
  go /preferences/providers
  check B1 "empty state recommends an Anthropic API key" 'const t = await waitFor(()=>txt("main [class*=rounded]")); return [/No AI provider yet/.test(t) && /Anthropic API key/.test(t), t.slice(0,120)];'
  btn "+ Add provider"
  check B1 "add form pre-selects API key" 'return [q("#pv-kind")?.value === "api", q("#pv-kind")?.selectedOptions[0]?.text];'
  shot B1-form-default
  # B2: Claude Code (subscription)
  pick "#pv-kind" claude_code
  check B2 "subscription warning + no default checkbox" '
    const n = await waitFor(()=>txt("[role=note]")); const link = q("[role=note] a")?.href ?? "";
    const cat = await catalogue(); const warn = cat.terms.warning.claude_code;
    const cb = qa("label").some(l=>/Make this the default/.test(l.innerText));
    return [!!n && n.includes(norm(warn)) && link === cat.terms.url && link.includes("agent-sdk") && !cb, n.slice(0,90)+" | link "+link];'
  shot B2-terms-warning
  btn "Add provider"
  check B2 "added as non-default, marked subscription" '
    const c = await waitFor(()=>card("Claude Code")); const btns = qa("[data-testid=\"provider-Claude Code\"] button").map(b=>norm(b.innerText));
    const p = await prov("Claude Code");
    return [p?.kind === "claude_code" && p.is_default === false && /subscription login/.test(c) && !isDefault("Claude Code") && !btns.includes("Make default"),
      "api is_default: "+p?.is_default+"; badge: "+isDefault("Claude Code")+"; buttons: "+btns.join(",")];'
  check B2 "no-default callout + sidebar badge" '
    const t = txt("main"); const side = txt("nav[aria-label=Main]");
    return [t.includes("No default provider") && side.includes("No default provider"), "sidebar: "+side.slice(-40)];'
  # B3
  cardbtn "Claude Code" Test
  check B3 "Claude Code test: connected + full capability" '
    const c = await waitFor(()=>/connected|✗/.test(card("Claude Code")) && card("Claude Code"), 90000);
    const r = await lastTest("Claude Code");
    return [!!c && r?.ok === true && r.full_capability === true && /connected/.test(c), JSON.stringify(r).slice(0,140)];'
  shot B3-claude-tested
  # B8: dev fake API provider becomes the default
  btn "+ Add provider"
  pick "#pv-provider" test; fill "#pv-name" "Fake API"; fill "#pv-model" "test-model"
  btn "Add provider"
  check B8 "first API-key provider becomes default" 'await waitFor(()=>card("Fake API")); const ps = (await api("/providers")).body.filter(p=>p.is_default).map(p=>p.name);
    return [isDefault("Fake API") && JSON.stringify(ps) === JSON.stringify(["Fake API"]), "page: "+defaults()+"; api: "+ps];'
  cardbtn "Fake API" Test
  check B8 "fake API test: full capability" 'const c = await waitFor(()=>/connected|✗/.test(card("Fake API")) && card("Fake API"), 30000); const r = await lastTest("Fake API");
    return [!!c && r?.ok === true && r.full_capability === true && /connected/.test(c), JSON.stringify(r).slice(0,120)];'
  check B8 "sidebar shows the default" 'const s = txt("nav[aria-label=Main]"); return [s.includes("Fake API"), s.slice(-50)];'
  # B4: Ollama
  btn "+ Add provider"; pick "#pv-kind" ollama; btn "Add provider"
  check B4 "empty model is caught inline" 'const a = await waitFor(()=>txt("form [role=alert]")); return [a === "Pick or type an Ollama model.", a];'
  check B4 "local models offered as suggestions" 'const n = qa("#ollama-models option").length; return [n > 0, n+" models"];'
  fill "#pv-model" "qwen3:1.7b"; btn "Add provider"
  cardbtn "Ollama" Test
  check B4 "small model tests as limited, not broken" 'const c = await waitFor(()=>/connected|✗/.test(card("Ollama")) && card("Ollama"), 120000); const r = await lastTest("Ollama");
    return [!!c && r?.ok === true && r.full_capability === false && /limited/.test(c), JSON.stringify(r).slice(0,120)];'
  # B5: unreachable Ollama
  btn "+ Add provider"; pick "#pv-kind" ollama
  fill "#pv-name" "Ollama bad URL"; fill "#pv-model" "qwen3:1.7b"; fill "#pv-url" "http://127.0.0.1:9"; btn "Add provider"
  cardbtn "Ollama bad URL" Test
  check B5 "unreachable endpoint fails readably" 'const c = await waitFor(()=>/connected|✗/.test(card("Ollama bad URL")) && card("Ollama bad URL"), 60000); const r = await lastTest("Ollama bad URL");
    const err = r?.error ?? r?.checks?.find(x=>!x.ok)?.error ?? "";
    // a failed result with a one-line reason (no stack trace), and the card shows that reason
    return [!!c && r?.ok === false && !!err && !/Traceback|File \"/.test(err) && c.includes(norm(err).slice(0,40)), (err||"no error").slice(0,120)];'
  shot B5-ollama
  # B6: Codex form only
  btn "+ Add provider"; pick "#pv-kind" codex
  check B6 "Codex: subscription warning + login explanation" 'const t = await waitFor(()=>txt("form [role=note]") && txt("form")); const cat = await catalogue();
    const expl = cat.codex.usable ? "ChatGPT login" : (cat.codex.hint ?? "codex login");
    return [!!t && t.includes(norm(cat.terms.warning.codex)) && t.includes(norm(expl)) && !qa("form label").some(l=>/Make this the default/.test(l.innerText)), t.slice(0,160)];'
  shot B6-codex
  btn "Cancel"
  # B7: API key validation, then a fake key aimed at an unreachable local URL
  btn "+ Add provider"; pick "#pv-provider" openai; btn "Add provider"
  check B7 "model required" 'const a = await waitFor(()=>txt("form [role=alert]")); return [a === "Enter a model name.", a];'
  fill "#pv-model" "gpt-5"; btn "Add provider"
  check B7 "key required" 'const a = await waitFor(()=>txt("form [role=alert]")); return [a === "An API key is required.", a];'
  fill "#pv-name" "OpenAI fake"; fill "#pv-key" "sk-test-fake-0000"; fill "#pv-url" "http://127.0.0.1:9"; btn "Add provider"
  check B7 "added; key stored in the keychain, not shown" 'const c = await waitFor(()=>card("OpenAI fake")); const p = await prov("OpenAI fake");
    return [p?.has_key === true && !JSON.stringify(p).includes("sk-test") && /key in OS keychain/.test(c) && !/sk-test/.test(document.body.innerText), "has_key "+p?.has_key+" · "+c.slice(0,80)];'
  cardbtn "OpenAI fake" Test
  check B7 "fake key test fails readably" 'const c = await waitFor(()=>/connected|✗/.test(card("OpenAI fake")) && card("OpenAI fake"), 60000); const r = await lastTest("OpenAI fake");
    const err = r?.error ?? r?.checks?.find(x=>!x.ok)?.error ?? "";
    return [!!c && r?.ok === false && !!err && !/Traceback/.test(err) && !err.includes("sk-test") && c.includes(norm(err).slice(0,40)), (err||"no error").slice(0,140)];'
  check B11 "API refuses making a subscription provider default" '
    const tok = q("meta[name=paperpath-token]").content; const ps = await (await fetch("/api/providers",{headers:{"x-paperpath-token":tok}})).json();
    const cc = ps.find(p=>p.kind==="claude_code"); const r = await fetch("/api/providers/"+cc.id,{method:"PATCH",headers:{"x-paperpath-token":tok,"content-type":"application/json"},body:JSON.stringify({is_default:true})});
    return [r.status === 422, "status "+r.status];'
  shot B-providers
  ;;

C)
  go /preferences/roles
  pickl "#role-reader_qa" "Ollama · qwen3:1.7b"
  check C1 "routing saved" 'const id = (await prov("Ollama"))?.id; const r = await waitFor(async()=>{ const x = await routing(); return x.reader_qa === id && x; }, 4000);
    return [!!id && !!r, "reader_qa = "+(r ? r.reader_qa : "unchanged")+" (Ollama "+id+")"];'
  check C1 "reader_qa shows the limited warning" 'const r = q("#role-reader_qa").closest("tr"); return [/limited/.test(norm(r.innerText)), norm(r.innerText).slice(0,120)];'
  pickl "#role-socratic" "Claude Code"
  check C1b "socratic → Claude Code shows the subscription pill" 'const id = (await prov("Claude Code"))?.id;
    const r = await waitFor(()=>{ const tr = q("#role-socratic").closest("tr"); return /subscription login/.test(norm(tr.innerText)) && tr; }, 4000);
    return [!!r && (await routing()).socratic === id, norm(q("#role-socratic").closest("tr").innerText).slice(0,120)];'
  pickl "#role-grader" "OpenAI fake · gpt-5"
  check C2 "failed provider flagged" 'const r = await waitFor(()=>{ const tr = q("#role-grader").closest("tr"); return /last test failed/.test(norm(tr.innerText)) && tr; }, 4000);
    return [!!r && (await lastTest("OpenAI fake"))?.ok === false, norm(q("#role-grader").closest("tr").innerText).slice(0,120)];'
  pickl "#role-path_builder" "Fake API · test-model"
  check C5 "the path steps sit under Path builder and, unset, follow it" '
    await waitFor(async()=>(await routing()).path_builder);
    const rows = ["path_topic","path_concepts","path_pedagogy"].map(r=>q("#role-"+r)?.closest("tr"));
    const order = qa("tbody tr").map(tr=>tr.dataset.role); const at = order.indexOf("path_builder");
    const labels = rows.map(tr=>tr?.querySelector("select").selectedOptions[0].text);
    return [rows.every(Boolean) && order.slice(at+1, at+4).join()==="path_topic,path_concepts,path_pedagogy" && labels.every(t=>t==="Same as Path builder (Fake API)") && rows.every(tr=>tr.dataset.parent==="path_builder"), labels.join(" | ")];'
  pickl "#role-path_concepts" "Ollama · qwen3:1.7b"
  check C6 "a step can have its own model; the others still follow Path builder" '
    const id = (await prov("Ollama"))?.id; const r = await waitFor(async()=>{ const x = await routing(); return x.path_concepts === id && x; }, 4000);
    return [!!r && !r.path_topic && !r.path_pedagogy && q("#role-path_topic").selectedOptions[0].text==="Same as Path builder (Fake API)", "concepts="+(r&&r.path_concepts)];'
  pickl "#role-path_concepts" "Same as Path builder (Fake API)"
  shot C-roles
  go /preferences/roles
  check C3 "routing persists after reload" '
    await waitFor(()=>q("#role-reader_qa"));
    const v = (id)=>q(id).selectedOptions[0].text;
    const got = [v("#role-reader_qa"), v("#role-socratic"), v("#role-grader"), v("#role-path_builder")];
    return [got[0].startsWith("Ollama") && got[1].startsWith("Claude Code") && got[2].startsWith("OpenAI fake") && got[3].startsWith("Fake API"), got.join(" | ")];'
  pickl "#role-reader_qa" "Default (Fake API)"
  check C4 "back to Default clears the warning" 'const cleared = await waitFor(async()=>!(await routing()).reader_qa, 4000);
    const r = await waitFor(()=>{ const tr = q("#role-reader_qa").closest("tr"); return q("#role-reader_qa").value === "" && !/limited|failed|not tested/.test(norm(tr.innerText)) && tr; }, 4000);
    return [!!cleared && !!r, norm(q("#role-reader_qa").closest("tr").innerText).slice(0,100)];'
  # B9 / B10 / C2b / B11 / B12 (need the routing above)
  go /preferences/providers
  cardbtn "Ollama" Edit; fill "#pv-name" "Ollama local"; btn "Save"
  check B9 "rename keeps the saved test result" 'const c = await waitFor(()=>card("Ollama local")); const r = await lastTest("Ollama local");
    return [r?.ok === true && r.full_capability === false && /limited/.test(c), c.slice(0,100)];'
  cardbtn "Ollama local" Edit; fill "#pv-model" "qwen3.5:0.8b"; btn "Save"
  check B10 "model change clears the stale test result" 'const c = await waitFor(()=>/qwen3.5:0.8b/.test(card("Ollama local")) && card("Ollama local")); const p = await prov("Ollama local");
    return [!!c && p?.model === "qwen3.5:0.8b" && !p.capabilities?.last_test && !/connected|✗/.test(c), (c||card("Ollama local")).slice(0,100)];'
  go /preferences/roles
  pickl "#role-impl" "Ollama local · qwen3.5:0.8b"
  check C2 "never-tested provider shows not tested" 'const r = await waitFor(()=>{ const tr = q("#role-impl").closest("tr"); return /not tested/.test(norm(tr.innerText)) && tr; }, 4000);
    const p = await prov("Ollama local");
    return [!!r && (await routing()).impl === p?.id && !p.capabilities?.last_test, norm(q("#role-impl").closest("tr").innerText).slice(0,100)];'
  go /preferences/providers
  cardbtn "Ollama local" "Make default"
  check B11 "default moves; sidebar follows" '
    const ok = await waitFor(()=>isDefault("Ollama local") && !isDefault("Fake API"));
    const s = txt("nav[aria-label=Main]"); return [!!ok && s.includes("Ollama local"), "sidebar: "+s.slice(-45)];'
  cardbtn "Ollama local" Remove
  check B12 "removing the default promotes the next API/Ollama provider" '
    const d = await waitFor(()=>!card("Ollama local") && defaults().length===1 && defaults());
    return [!!d && d[0] !== "Claude Code", "new default: "+(d ? d[0] : "none")];'
  go /preferences/roles
  check B12 "role routed to the removed provider falls back to Default" 'await waitFor(()=>q("#role-impl")); const v = q("#role-impl").value; return [v === "", "impl = "+(q("#role-impl").selectedOptions[0].text)];'
  shot C-after-remove
  ;;

R)
  go /preferences/providers
  check B13 "providers, default, test results and keys survive a restart" '
    await waitFor(()=>card("OpenAI fake"));
    const all = qa("[data-testid^=provider-]").map(e=>norm(e.innerText));
    const cc = card("Claude Code"), oa = card("OpenAI fake");
    const def = defaults();
    return [all.length === 4 && /structured output OK/.test(cc) && /key in OS keychain/.test(oa) && def.length === 1, all.length+" providers; default: "+def];'
  ;;

D)
  go /preferences/data-sources
  check D1 "fresh: keyless + email not set" 'const t = await waitFor(()=>/keyless/.test(txt("main")) && txt("main")); const d = await ds();
    return [!!t && d.s2_key_masked === null && d.openalex_email === null && /not set · keyless/.test(t) && /OpenAlex contact email not set/.test(t), "api: "+JSON.stringify({s2: d.s2_key_masked, email: d.openalex_email})];'
  regionbtn s2-h "Test"
  check D1 "keyless S2 test is green or amber, never red" '
    const p = await waitFor(()=>{ const s = qa("#s2-h ~ * , section *").length; const t = txt("[role=region]"); return /keyless \(shared pool\)|rate-limited|✗/.test(t) && t; }, 20000);
    return [!!p && !/✗/.test(p), (p||"timeout").match(/(✓[^|]*|reachable[^.]*|✗[^.]*)/)?.[0] ?? (p||"").slice(-80)];'
  fill "#s2-key" "fake-s2-key-000000000000"; regionbtn s2-h "Save key"
  check D2 "fake S2 key saved and masked" 'const t = await waitFor(()=>/set · /.test(txt("main")) && txt("main")); const m = (await ds()).s2_key_masked;
    // the server returns only a mask (never the key), and the page shows that mask
    return [!!t && !!m && m !== "fake-s2-key-000000000000" && m.startsWith("fake") && m.endsWith("0000") && t.includes("set · "+m) && !q("#s2-key").value, "mask "+m];'
  shot D2-key-masked
  regionbtn s2-h "Remove key"
  check D2 "removing the key returns to keyless" 'const t = await waitFor(()=>/not set · keyless/.test(txt("main"))); const m = (await ds()).s2_key_masked; return [!!t && m === null, t ? "keyless; api mask "+m : txt("main").slice(0,80)];'
  fill "#oa-email" "notanemail"; btn "Save email"
  check D3 "invalid email rejected inline, nothing saved" 'const a = txt("[role=region]:nth-of-type(2) [role=alert]") || qa("[role=alert]").map(e=>e.innerText).join(" / "); return [/look like an email/.test(a) && (await ds()).openalex_email === null, a];'
  fill "#oa-email" "test@example.org"; btn "Save email"
  go /preferences/data-sources
  check D4 "valid email persists across reload" 'const v = await waitFor(()=>q("#oa-email")?.value); return [v === "test@example.org" && (await ds()).openalex_email === "test@example.org", v];'
  btn "Remove"
  check D4 "remove clears it" 'const t = await waitFor(async()=>(await ds()).openalex_email === null && !q("#oa-email").value); return [!!t, t ? "cleared" : "still set"];'
  # D5: the OpenAlex API key (keyless requests share a small daily budget with the whole network). Test isn't
  # clicked: it would send this fake key to the real OpenAlex.
  check D5 "OpenAlex key: not set, Test disabled until one is saved" 'const r = await waitFor(()=>q("[aria-labelledby=oak-h]")); const t = r ? norm(r.innerText) : "";
    const test = [...r.querySelectorAll("button")].find(b=>norm(b.innerText)==="Test");
    return [/not set · shared daily budget/.test(t) && !!test && test.disabled && (await ds()).openalex_key_masked === null, t.slice(0,90)];'
  fill "#oa-key" "fake-oa-key-111111111111"; regionbtn oak-h "Save key"
  go /preferences/data-sources
  check D5 "OpenAlex key saved, masked, survives reload; S2 key untouched" 'const t = await waitFor(()=>{ const r=q("[aria-labelledby=oak-h]"); return r && /set · /.test(r.innerText) && norm(r.innerText); }); const d = await ds(); const m = d.openalex_key_masked;
    return [!!t && !!m && m !== "fake-oa-key-111111111111" && t.includes("set · "+m) && !q("#oa-key").value && d.s2_key_masked === null, "mask "+m];'
  shot D5-openalex-key
  regionbtn oak-h "Remove key"
  check D5 "removing the OpenAlex key" 'const t = await waitFor(async()=>(await ds()).openalex_key_masked === null && /not set · shared daily budget/.test(txt("[aria-labelledby=oak-h]"))); return [!!t, t ? "removed" : "still set"];'
  ;;

E)
  go /preferences/agents
  check E1 "four probes listed with versions" 'const li = await waitFor(()=>qa("ul[aria-label=Agents] li").length===4 && qa("ul[aria-label=Agents] li")); return [!!li, li ? li.map(l=>norm(l.innerText)).join(", ") : "not 4"];'
  $AB find text "probe_tools" click >/dev/null 2>&1; sleep 1
  check E2 "probe_tools shows deps, output and rendered prompt" '
    const t = await waitFor(()=>/Instructions/.test(txt("main")) && txt("main").includes("probe_tools") && txt("main"));
    const pre = qa("main pre").map(e=>e.innerText);
    return [!!t && /Deps/.test(t) && pre.length===2 && pre[0].length>40, (pre[0]||"").slice(0,70)];'
  shot E2-probe-tools
  ;;

F1|F2)
  go /paths/spike
  check F1 "keyless warning on Spike B" 'const t = await waitFor(()=>txt("[role=note]")); return [/No Semantic Scholar key/.test(t), t.slice(0,70)];'
  pickl "#spike-topic" "RLHF"; btn "Build path"
  check F2 "live log appears" 'const l = await waitFor(()=>/building|picked up|finding/.test(txt("main pre")) && txt("main pre"), 20000); return [!!l, (l||"no log").slice(0,90)];'
  btn "Cancel"
  check F2 "cancel → cancelled; Build enabled again" '
    const build = ()=>qa("main button").find(b=>norm(b.innerText)==="Build path");
    const j = await waitFor(async()=>{ const x = (await api("/jobs")).body[0]; return x && x.status === "cancelled" && x; }, 20000);
    const ok = await waitFor(()=>build() && !build().disabled && !q("#spike-topic").disabled, 5000);
    return [!!j && !!ok, "job "+(j ? j.status : "not cancelled")+"; Build "+(build() ? (build().disabled ? "disabled" : "enabled") : "missing")];'
  shot F2-cancelled
  ;;

F3)
  go /paths/spike
  pickl "#spike-topic" "R-CNN and region-based detection"; btn "Build path"
  check F3 "R-CNN build finishes (keyless; may be rate-limited)" '
    const st = await waitFor(()=>/succeeded|failed/.test(txt("main")) && txt("main").match(/succeeded|failed/)[0], 600000);
    return [st === "succeeded", st ? st+": "+(txt("main [role=alert]")||"").slice(0,150) : "still running after 10 min"];'
  check F3 "spine in year order with R-CNN → Fast → Faster" '
    const titles = qa("main b.font-paper").map(b=>b.innerText); if(!titles.length) return [false, "no spine (build did not succeed)"];
    const i = (s)=>titles.findIndex(t=>t.toLowerCase().startsWith(s));
    const a=i("rich feature hierarchies"), b=i("fast r-cnn"), c=i("faster r-cnn");
    return [a>=0 && b>a && c>b, titles.slice(0,6).join(" → ")];'
  shot F3-spine
  ;;

F4)
  go /paths/spike
  check F4 "job interrupted by the restart resumed on its own" '
    const tok = q("meta[name=paperpath-token]").content;
    const j = await waitFor(async()=>{ const js = await (await fetch("/api/jobs",{headers:{"x-paperpath-token":tok}})).json(); const x = js[0]; return x && x.status !== "queued" && x; }, 30000);
    const ev = j ? await (await fetch("/api/jobs/"+j.id,{headers:{"x-paperpath-token":tok}})).json() : null;
    return [!!j && ["running","succeeded","failed"].includes(j.status) && j.started_at !== null, j ? j.status+" · "+(j.error||"").slice(0,100) : "no job"];'
  ;;
esac
