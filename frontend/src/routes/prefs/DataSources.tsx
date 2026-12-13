import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { CheckboxField, ErrorText, Field } from "../../components/ui/field";
import { BusyPill, Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { get, post, put, type DataSources as DS } from "../../lib/api";
import { formatWebPlan, webPlan } from "../../lib/dataSources";

interface S2Test {
  ok: boolean;
  has_key: boolean;
  detail?: string;
  error?: string;
  rate_limited?: boolean;
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function DataSources() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const ds = useQuery({ queryKey: ["data-sources"], queryFn: () => get<DS>("/settings/data-sources") });
  const [key, setKey] = useState("");
  const [email, setEmail] = useState<string | null>(null);
  const [test, setTest] = useState<S2Test | "running" | null>(null);
  const [oaKey, setOaKey] = useState("");
  const [oaTest, setOaTest] = useState<S2Test | "running" | null>(null);
  const [emailError, setEmailError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => put<DS>("/settings/data-sources", body),
    onSuccess: (data) => {
      qc.setQueryData(["data-sources"], data);
      setKey("");
      setOaKey("");
      setEmail(null);
      setTest(null);
      setOaTest(null);
      toast("Saved");
    },
  });
  async function runTest() {
    setTest("running");
    try {
      setTest(await post<S2Test>("/settings/data-sources/test-s2"));
    } catch (e) {
      setTest({ ok: false, has_key: false, error: e instanceof Error ? e.message : String(e) });
    }
  }
  async function runOaTest() {
    setOaTest("running");
    try {
      setOaTest(await post<S2Test>("/settings/data-sources/test-openalex"));
    } catch (e) {
      setOaTest({ ok: false, has_key: false, error: e instanceof Error ? e.message : String(e) });
    }
  }
  if (!ds.data) return <QueryState pending={ds.isPending} error={ds.error}>{null}</QueryState>;
  const masked = ds.data.s2_key_masked;
  const oaMasked = ds.data.openalex_key_masked;
  return (
    <div className="flex flex-col gap-3">
      <Card aria-labelledby="s2-h" role="region">
        <CardHeader
          title={<h2 id="s2-h">Semantic Scholar API key</h2>}
          badges={masked ? <Pill tone="good">set · {masked}</Pill> : <Pill tone="warn">not set · keyless</Pill>}
        />
        <p className="text-[13px] text-muted">
          Optional. Without a key, PaperPath shares Semantic Scholar's public pool at about 1 request every 3 s and often gets
          rate-limited, so a path build can take several minutes. With a key it runs at 1 request/s. The key is stored in your OS keychain.
        </p>
        <Field label={masked ? "Replace key" : "Key"} htmlFor="s2-key">
          <input id="s2-key" type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
        </Field>
        <Toolbar>
          <Button variant="primary" disabled={!key.trim() || save.isPending} onClick={() => save.mutate({ s2_key: key.trim() })}>
            Save key
          </Button>
          <Button onClick={runTest} disabled={test === "running"}>
            Test
          </Button>
          {masked && (
            <Button variant="danger" onClick={() => save.mutate({ s2_key: "" })}>
              Remove key
            </Button>
          )}
          {test === "running" && <BusyPill>testing…</BusyPill>}
          {test &&
            test !== "running" &&
            (test.ok ? (
              <Pill tone="good">✓ {test.detail}</Pill>
            ) : test.rate_limited ? (
              <Pill tone="warn" wrap>
                {test.error}
              </Pill>
            ) : (
              <Pill tone="bad" wrap>
                ✗ {test.error}
              </Pill>
            ))}
        </Toolbar>
      </Card>
      <Card aria-labelledby="oak-h" role="region">
        <CardHeader
          title={<h2 id="oak-h">OpenAlex API key</h2>}
          badges={oaMasked ? <Pill tone="good">set · {oaMasked}</Pill> : <Pill tone="warn">not set · shared daily budget</Pill>}
        />
        <p className="text-[13px] text-muted">
          Recommended. Without a key, OpenAlex counts every request against a small free daily budget shared by everyone on your
          network, and path builds stop when it runs out until it resets at midnight UTC. A free key from openalex.org gives you a
          larger budget of your own. It is stored in your OS keychain and sent to OpenAlex only.
        </p>
        <Field label={oaMasked ? "Replace key" : "Key"} htmlFor="oa-key">
          <input id="oa-key" type="password" autoComplete="off" value={oaKey} onChange={(e) => setOaKey(e.target.value)} />
        </Field>
        <Toolbar>
          <Button
            variant="primary"
            disabled={!oaKey.trim() || save.isPending}
            onClick={() => save.mutate({ openalex_key: oaKey.trim() })}
          >
            Save key
          </Button>
          <Button onClick={runOaTest} disabled={oaTest === "running" || !oaMasked}>
            Test
          </Button>
          {oaMasked && (
            <Button variant="danger" onClick={() => save.mutate({ openalex_key: "" })}>
              Remove key
            </Button>
          )}
          {oaTest === "running" && <BusyPill>testing…</BusyPill>}
          {oaTest &&
            oaTest !== "running" &&
            (oaTest.ok ? (
              <Pill tone="good">✓ {oaTest.detail}</Pill>
            ) : oaTest.rate_limited ? (
              <Pill tone="warn" wrap>
                {oaTest.error}
              </Pill>
            ) : (
              <Pill tone="bad" wrap>
                ✗ {oaTest.error}
              </Pill>
            ))}
        </Toolbar>
      </Card>
      <Card aria-labelledby="oa-h" role="region">
        <CardHeader
          title={<h2 id="oa-h">OpenAlex contact email</h2>}
          badges={ds.data.openalex_email ? <Pill tone="good">set</Pill> : <Pill tone="warn">not set</Pill>}
        />
        <p className="text-[13px] text-muted">
          Optional. OpenAlex serves requests that include a contact email from its faster "polite pool" (10 requests/s instead of
          3). It is sent to OpenAlex only, and only when you set it.
        </p>
        <Field label="Email" htmlFor="oa-email">
          <input id="oa-email" type="email" value={email ?? ds.data.openalex_email ?? ""} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        {emailError && <p role="alert" className="text-[13px] text-bad">{emailError}</p>}
        <Toolbar>
          <Button
            variant="primary"
            disabled={email === null || !email.trim()}
            onClick={() => {
              const v = email?.trim() ?? "";
              if (!EMAIL_RE.test(v)) return setEmailError("That doesn't look like an email address (name@domain.org).");
              setEmailError(null);
              save.mutate({ openalex_email: v });
            }}
          >
            Save email
          </Button>
          {ds.data.openalex_email && (
            <Button variant="danger" onClick={() => save.mutate({ clear_openalex_email: true })}>
              Remove
            </Button>
          )}
        </Toolbar>
      </Card>
      <Card aria-labelledby="web-h" role="region">
        <CardHeader
          title={<h2 id="web-h">Web search when building a path</h2>}
          badges={
            !ds.data.path_web_search ? (
              <Pill>off</Pill>
            ) : ds.data.web_search.available ? (
              <Pill tone="good">on · {ds.data.web_search.provider}</Pill>
            ) : (
              <Pill tone="warn">on · provider can't search</Pill>
            )
          }
        />
        <p className="text-[13px] text-muted">
          Before the citation graph is built, an AI provider with a web search (the path builder's, or another one you added) looks for the papers people recommend
          for your topic: reading lists, syllabi, surveys and recent work. Every paper it finds is matched to a real record in
          OpenAlex or Semantic Scholar, and the ones that don't match are left out. The path builder searches arXiv and OpenAlex either way.
        </p>
        <WebSearchStatus w={ds.data.web_search} />
        <CheckboxField
          label="Let the provider search the web"
          checked={ds.data.path_web_search}
          onChange={(v) => save.mutate({ path_web_search: v })}
        />
        <Field
          label="Search with"
          htmlFor="web-provider"
          hint={
            ds.data.web_search_choices.length
              ? "Automatic uses the path builder's provider if it can search, otherwise your default, then the others in the order you added them."
              : "None of your providers has a web search. Add DeepSeek (deepseek-flash), Anthropic or OpenAI under Providers."
          }
        >
          <select
            id="web-provider"
            value={ds.data.web_search_choices.some((c) => c.id === ds.data.path_web_search_provider) ? (ds.data.path_web_search_provider ?? "") : ""}
            disabled={!ds.data.path_web_search || !ds.data.web_search_choices.length}
            onChange={(e) => save.mutate({ path_web_search_provider: e.target.value })}
          >
            <option value="">Automatic</option>
            {ds.data.web_search_choices.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.model})
              </option>
            ))}
          </select>
        </Field>
      </Card>
      <ErrorText error={save.error} />
      <p className="text-xs text-muted" data-testid="attribution">
        Paper data from{" "}
        <a href="https://www.semanticscholar.org/" target="_blank" rel="noreferrer" className="text-accent hover:underline">
          Semantic Scholar
        </a>{" "}
        (Allen Institute for AI, used under its API licence) and{" "}
        <a href="https://openalex.org/" target="_blank" rel="noreferrer" className="text-accent hover:underline">
          OpenAlex
        </a>{" "}
        (CC0). Thank you to arXiv for use of its open access interoperability. PaperPath isn't affiliated with any of them.
      </p>
      <p className="text-xs text-muted">
        Terminal equivalents: <code className="font-mono">paperpath config set s2-key</code> and{" "}
        <code className="font-mono">paperpath config set openalex-key</code> (both prompt, never echoed), and{" "}
        <code className="font-mono">paperpath config set openalex-email you@example.org</code>.
      </p>
    </div>
  );
}

/** Who runs the web search, in a sentence; the plan's reason is on the element for tests and scenarios. */
function WebSearchStatus({ w }: { w: DS["web_search"] }) {
  const plan = webPlan(w);
  return (
    <p className="text-[13px] text-muted" data-testid="web-search-status" data-reason={plan.reason}>
      {formatWebPlan(plan)}
    </p>
  );
}
