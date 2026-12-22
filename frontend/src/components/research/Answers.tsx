/** Find answers (docs/phases/M12.md §12.1): papers that may already answer a question, found among the papers
 * citing its paper (then wider), ranked on this computer and, with an AI provider, read for a reason and a
 * quoted sentence. The line on a question's card, the Possible answers drawer and one candidate. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { Search } from "lucide-react";
import { useState } from "react";
import { answers, authorsShort, LIKELY_LABEL, shortTitle, useAnswers, type Answers, type Candidate, type Likely } from "../../lib/answers";
import type { ResearchItem } from "../../lib/passes";
import { ago } from "../../lib/volumes";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText } from "../ui/field";
import { Pill, type Tone } from "../ui/pill";
import { QueryState } from "../ui/state";

const ICON = { size: 14, strokeWidth: 1.6 } as const;
const LIKELY_TONE: Record<Likely, Tone> = { may_answer: "good", related: "warn", unlikely: "neutral" };
const FIND_TITLE = "Looks through the papers that cite this one, then wider. Sends the question's key terms to OpenAlex and, for reasons, the question and the abstracts to your AI provider.";

/** Start a search (or the wider one, or ranking again); the drawer and the card follow it by events. */
export function useFindAnswers(itemId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (how: "search" | "wider" | "rank") => (how === "rank" ? answers.rank(itemId) : answers.search(itemId, how === "wider")),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["answers", itemId] });
      void qc.invalidateQueries({ queryKey: ["bank"] });
    },
  });
}

/** The line on a question's card: Find answers; looking (with the stage); "6 possible answers · 2 may answer". */
export function AnswersLine({ item, onOpen, compact }: { item: ResearchItem; onOpen: () => void; compact?: boolean }) {
  const find = useFindAnswers(item.id);
  const live = useAnswers(item.answers?.status === "running" ? item.id : null).data?.search;
  if (item.kind !== "question") return null;
  const a = item.answers;
  const running = a?.status === "running" || find.isPending;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-[12.5px]" data-testid="answers-line">
      {running ? (
        <>
          <span className="spin" />
          <span className="text-muted">{live?.stage ?? "Looking for answers…"}</span>
          <button type="button" className="text-accent hover:underline" onClick={onOpen}>
            Show
          </button>
        </>
      ) : a && a.status !== "failed" ? (
        <>
          <button type="button" className="text-accent hover:underline" onClick={onOpen} data-testid="answers-open">
            {a.count} possible answer{a.count === 1 ? "" : "s"}
          </button>
          {a.likely > 0 && <Pill tone="good">{a.likely} may answer</Pill>}
        </>
      ) : (
        <>
          <Button size="sm" onClick={() => find.mutate("search")} title={FIND_TITLE} data-testid="find-answers">
            <Search {...ICON} /> {item.stage === "answered" ? "Find more" : "Find answers"}
          </Button>
          {a?.status === "failed" && (
            <button type="button" className="text-muted hover:text-accent" onClick={onOpen} title="What went wrong">
              last try failed
            </button>
          )}
        </>
      )}
      {!compact && a?.status === "done" && a.ok_at && <span className="text-muted">· looked {ago(a.ok_at)}</span>}
      <ErrorText error={find.error} />
    </div>
  );
}

/** The Possible answers drawer for one question. */
export function AnswersDrawer({ itemId, onClose }: { itemId: string | null; onClose: () => void }) {
  return (
    <Drawer open={itemId !== null} onOpenChange={(v) => !v && onClose()} title="Possible answers">
      {itemId && <AnswersBody itemId={itemId} />}
    </Drawer>
  );
}

const STEPS = ["Looking up", "Follow-ups of", "Searching by topic", "Getting the similarity model", "Comparing", "Reading", "Ranking again"];

function AnswersBody({ itemId }: { itemId: string }) {
  const [showDismissed, setShowDismissed] = useState(false);
  const [showUnlikely, setShowUnlikely] = useState(false);
  const q = useAnswers(itemId, showDismissed);
  const find = useFindAnswers(itemId);
  const d = q.data;
  const s = d?.search;
  return (
    <QueryState pending={q.isPending} error={q.error}>
      {d && (
        <div className="flex flex-col gap-3" data-testid="answers-drawer">
          <div className="flex flex-col gap-1 rounded-[var(--radius-control)] bg-surface-2 px-2.5 py-2 text-[13px]">
            <span>{d.question.text}</span>
          </div>
          {!s ? (
            <div className="flex flex-col items-start gap-2 text-[13px]">
              <p className="m-0 text-muted">{FIND_TITLE}</p>
              <Button variant="primary" onClick={() => find.mutate("search")} data-testid="find-answers">
                <Search {...ICON} /> Find answers
              </Button>
            </div>
          ) : s.status === "running" ? (
            <Running stage={s.stage} />
          ) : (
            <>
              {s.status === "failed" && (
                <Callout tone="warn">
                  {s.error ?? "That search didn't finish."} {s.ok_at ? "The list below is from the last search that did." : ""}
                </Callout>
              )}
              {s.seeds.filter((x) => !x.found).map((x) => (
                <p key={x.paper_id} className="m-0 text-[12.5px] text-muted" data-testid="seed-not-found">
                  Couldn't find {shortTitle(x.title)} on OpenAlex; searched by topic.
                </p>
              ))}
              {s.ok_at && <Ranking d={d} onRetry={() => find.mutate("rank")} retrying={find.isPending} />}
              {s.ok_at && <List d={d} showUnlikely={showUnlikely} onUnlikely={() => setShowUnlikely((v) => !v)} />}
              {d.dismissed > 0 && (
                <button type="button" className="self-start text-[12.5px] text-accent hover:underline" onClick={() => setShowDismissed((v) => !v)} data-testid="show-dismissed">
                  {showDismissed ? "Hide" : "Show"} {d.dismissed} dismissed
                </button>
              )}
              <div className="flex flex-wrap items-center gap-1.5 border-t border-line pt-2 text-[12px] text-muted" data-testid="answers-foot">
                <span className="mr-auto min-w-0">{footLine(d)}</span>
                <Button size="sm" onClick={() => find.mutate("wider")} disabled={s.wider || find.isPending || !s.ok_at} data-testid="search-wider" title={s.wider ? "The wider search is already in this list" : "Add a topic search on the question's key terms"}>
                  Search more widely
                </Button>
                <Button size="sm" variant="ghost" onClick={() => find.mutate("search")} disabled={find.isPending} data-testid="search-again">
                  Search again
                </Button>
              </div>
            </>
          )}
          <ErrorText error={find.error} />
        </div>
      )}
    </QueryState>
  );
}

function Running({ stage }: { stage: string | null }) {
  const at = stage ? STEPS.findIndex((x) => stage.startsWith(x)) : -1;
  return (
    <div className="flex flex-col gap-2 text-[13px]" data-testid="answers-running">
      <span className="flex items-center gap-2">
        <span className="spin" /> {stage ?? "Starting"}
      </span>
      <span className="text-[12.5px] text-muted">
        {at <= 1 ? "Looking through the papers that cite yours, newest and most cited." : at === 5 ? "Your AI provider is reading the closest abstracts." : "Matching them with your question."}
      </span>
      <span className="text-[12px] text-muted">It keeps going if you close this; the card shows when it's ready.</span>
    </div>
  );
}

function Ranking({ d, onRetry, retrying }: { d: Answers; onRetry: () => void; retrying: boolean }) {
  const r = d.search?.ranked;
  if (r === "similarity")
    return (
      <Callout tone="warn" data-testid="ranked-similarity">
        Ranked by similarity only.{" "}
        <Link to="/preferences/providers" className="text-accent hover:underline">
          Set up an AI provider in Preferences
        </Link>{" "}
        for reasons and quotes.
      </Callout>
    );
  if (r === "ai_failed" || (r === "ai" && d.candidates.some((c) => !c.screened && !c.dismissed)))
    return (
      <Callout tone="warn" data-testid="ranked-failed">
        <span className="flex flex-wrap items-center gap-2">
          <span className="mr-auto">{r === "ai_failed" ? "AI ranking failed. Ranked by similarity for now." : "Some papers aren't ranked yet."}</span>
          <Button size="sm" onClick={onRetry} disabled={retrying} data-testid="retry-ranking">
            Retry ranking
          </Button>
        </span>
      </Callout>
    );
  return null;
}

function List({ d, showUnlikely, onUnlikely }: { d: Answers; showUnlikely: boolean; onUnlikely: () => void }) {
  const ai = d.search?.ranked === "ai";
  const live = d.candidates.filter((c) => !c.dismissed);
  const gone = d.candidates.filter((c) => c.dismissed);
  if (!d.candidates.length) return <p className="m-0 text-[13px] text-muted">No papers turned up. Try Search more widely.</p>;
  if (!ai)
    return (
      <div className="flex flex-col gap-2" data-testid="answers-list">
        {[...live].sort((a, b) => (b.similarity ?? 0) - (a.similarity ?? 0)).map((c) => <CandidateCard key={c.id} c={c} itemId={d.question.id} ai={false} />)}
        {gone.map((c) => <CandidateCard key={c.id} c={c} itemId={d.question.id} ai={false} />)}
      </div>
    );
  const groups: [string, Candidate[]][] = [
    ["May answer it", live.filter((c) => c.likely === "may_answer")],
    ["Related", live.filter((c) => c.likely === "related")],
    ["Not ranked yet", live.filter((c) => c.likely === null)],
  ];
  const unlikely = live.filter((c) => c.likely === "unlikely");
  return (
    <div className="flex flex-col gap-2" data-testid="answers-list">
      {groups.map(([label, cs]) =>
        cs.length ? (
          <section key={label} aria-label={label} className="flex flex-col gap-2">
            <h3 className="label">{label}</h3>
            {cs.map((c) => (
              <CandidateCard key={c.id} c={c} itemId={d.question.id} ai />
            ))}
          </section>
        ) : null,
      )}
      {unlikely.length > 0 && (
        <button type="button" className="self-start text-[12.5px] text-accent hover:underline" onClick={onUnlikely} data-testid="show-unlikely">
          {showUnlikely ? "Hide" : "Show"} {unlikely.length} unlikely
        </button>
      )}
      {showUnlikely && unlikely.map((c) => <CandidateCard key={c.id} c={c} itemId={d.question.id} ai />)}
      {gone.map((c) => (
        <CandidateCard key={c.id} c={c} itemId={d.question.id} ai />
      ))}
    </div>
  );
}

function footLine(d: Answers): string {
  const s = d.search;
  if (!s?.ok_at) return "";
  const live = d.candidates.filter((c) => !c.dismissed);
  const seeds = s.seeds.filter((x) => x.found);
  const cites = live.filter((c) => c.origin === "follow_up").length;
  const wide = live.length - cites;
  const parts = [`Looked ${ago(s.ok_at)}`];
  if (seeds.length) parts.push(`${cites} cite ${seeds.length === 1 ? shortTitle(seeds[0].title) : "your papers"}`);
  if (wide) parts.push(`${wide} from a wider search`);
  if (s.ranked === "ai") parts.push("reasons by your AI provider");
  return parts.join(" · ");
}

/** One paper that may answer the question. */
export function CandidateCard({ c, itemId, ai }: { c: Candidate; itemId: string; ai: boolean }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const done = () => {
    void qc.invalidateQueries({ queryKey: ["answers", itemId] });
    void qc.invalidateQueries({ queryKey: ["bank"] });
  };
  const dismiss = useMutation({
    mutationFn: (v: boolean) => answers.dismiss(c.id, v),
    onSuccess: (_r, v) => {
      done();
      if (v) toast("Dismissed: not relevant", { label: "Undo", run: () => void answers.dismiss(c.id, false).then(done) });
    },
  });
  const read = useMutation({
    mutationFn: () => answers.read(c.id),
    onSuccess: (r) => {
      done();
      void navigate({ to: "/read/$paperId", params: { paperId: String(r.paper_id) }, search: { item: itemId } });
    },
  });
  const meta = [authorsShort(c), c.year, c.venue, c.citations != null ? `${c.citations.toLocaleString()} citation${c.citations === 1 ? "" : "s"}` : null].filter(Boolean).join(" · ");
  return (
    <article className={`flex flex-col gap-1.5 rounded-[var(--radius-card)] border border-line bg-surface p-2.5 text-[13px] ${c.dismissed ? "opacity-60" : ""}`} data-testid="answer-candidate" data-likely={c.likely ?? ""}>
      <b className="font-paper text-[14px] leading-snug">{c.title}</b>
      {meta && <span className="text-[11.5px] text-muted">{meta}</span>}
      <span className="flex flex-wrap items-center gap-1.5">
        <Pill tone={c.origin === "follow_up" ? "acc" : "neutral"}>{c.origin === "follow_up" && c.cites ? `cites ${shortTitle(c.cites.title)}` : "wider search"}</Pill>
        {c.in_library ? <Pill tone="good">In your library</Pill> : c.pdf ? <Pill>PDF may be available</Pill> : <Pill tone="warn">No PDF found</Pill>}
        {ai && c.likely ? (
          <Pill tone={LIKELY_TONE[c.likely]} data-testid="likely">
            {LIKELY_LABEL[c.likely]}
          </Pill>
        ) : c.similarity != null ? (
          <span className="text-[11.5px] text-muted">similarity {c.similarity.toFixed(2)}</span>
        ) : null}
        {!c.has_abstract && <Pill>No abstract available</Pill>}
        {c.dismissed && <Pill>dismissed</Pill>}
      </span>
      {ai && c.why && (
        <span className="text-[12.5px]">
          <Pill className="mr-1.5">AI</Pill>
          {c.why}
        </span>
      )}
      {ai && c.evidence && (
        <p className="m-0 border-l-[3px] border-accent pl-2 font-paper text-[12.5px] italic" data-testid="evidence">
          “{c.evidence}”<span className="not-italic text-muted"> — from the abstract</span>
        </p>
      )}
      <span className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="primary" onClick={() => read.mutate()} disabled={read.isPending} data-testid="read-now">
          {c.paper_id ? "Open" : "Read now"}
        </Button>
        <span className="flex-1" />
        {c.dismissed ? (
          <Button size="sm" variant="ghost" onClick={() => dismiss.mutate(false)} data-testid="undismiss">
            Undo
          </Button>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => dismiss.mutate(true)} disabled={dismiss.isPending} data-testid="not-relevant">
            Not relevant
          </Button>
        )}
      </span>
      <ErrorText error={read.error ?? dismiss.error} />
    </article>
  );
}
