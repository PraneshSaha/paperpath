/** Pass 4: implement one core mechanism in code (docs/phases/M16.md §16.1.3–16.1.5). Shared by the reader's
 * accordion and the wide view: Choose a mechanism (suggestions, Use this, Write my own), the Pass 4 code row
 * (experiments linked as pass 4's, Start an experiment, Use for pass 4) and the Mark done gate. The server
 * decides everything (what counts as code, what Use this writes); these show it. */
import { useIsMutating, useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useRef, useState } from "react";
import { ApiError } from "../../lib/api";
import { journal, type Purpose } from "../../lib/journal";
import { answerMutationKey, answerSavesLanded, fillTexts, mechanisms, passes, type Mechanism, type MechanismCard, type PaperPasses, type Pass4Experiment } from "../../lib/passes";
import { shortDate } from "../../lib/speed";
import { StartExperimentDrawer } from "../journal/StartExperiment";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { ErrorText } from "../ui/field";
import { Modal } from "../ui/modal";
import { Pill } from "../ui/pill";
import { showAnswerBox } from "./Passes";

const MECH = "p4.mechanism";
const PLAN = "p4.plan";
const fold = (t: string | undefined) => (t ?? "").split(/\s+/).filter(Boolean).join(" ");

/** The text "Use this" wrote for an answer key, if the latest suggestion was used (the "from a suggestion" hint). */
export function filledText(data: PaperPasses, key: string): string | undefined {
  const s = data.pass4?.suggestion;
  const m = s?.chosen_n != null ? s.candidates.find((c) => c.n === s.chosen_n) : undefined;
  return m ? (fillTexts(m) as Record<string, string>)[key] : undefined;
}

/** Whether an answer box shows "from a suggestion": its text is the filled text, unedited. */
export const isFromSuggestion = (text: string, filled: string | undefined) => Boolean(filled && fold(text) && fold(text) === fold(filled));

/** Mark done on a `needs_code` pass of a primary paper: off until code ran in a pass 4 experiment. */
export function codeGate(data: PaperPasses, n: number): { locked: boolean; reason: string | null; confirmReopen: boolean } {
  const ps = data.passes[n - 1];
  const code = data.pass4?.code;
  if (!ps?.needs_code || !code) return { locked: false, reason: null, confirmReopen: false };
  const done = data.done.includes(n);
  return {
    locked: !done && !code.ok,
    reason: !done && !code.ok ? "Pass 4 needs some code: run a cell or the command once in a pass 4 experiment" : null,
    confirmReopen: done && !code.ok, // done before M16: Mark done would then need code
  };
}

/** "Reopen?" for a pass 4 marked done before code was needed. Cancel changes nothing. */
export function ReopenConfirm({ open, onCancel, onReopen }: { open: boolean; onCancel: () => void; onReopen: () => void }) {
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <Modal
      open={open}
      onOpenChange={(v) => !v && onCancel()}
      title="Reopen pass 4?"
      description="Mark done will then need code run in a pass 4 experiment."
      initialFocus={cancel}
      testId="reopen-confirm"
      footer={
        <>
          <Button ref={cancel} onClick={onCancel} data-testid="reopen-cancel">
            Cancel
          </Button>
          <Button variant="primary" onClick={onReopen} data-testid="reopen-ok">
            Reopen
          </Button>
        </>
      }
    />
  );
}

// ---- Choose a mechanism --------------------------------------------------------------------------------
type View = "auto" | "own" | "list";

export function ChooseMechanism({ data }: { data: PaperPasses }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [view, setView] = useState<View>("auto");
  const [replacing, setReplacing] = useState<{ m: Mechanism; current: Record<string, string> } | null>(null);
  const s = data.pass4?.suggestion ?? null;
  const model = data.pass4?.model;
  const refresh = () => void qc.invalidateQueries({ queryKey: ["passes", data.paper_id] });
  const suggest = useMutation({
    mutationFn: async (again: boolean) => {
      await answerSavesLanded(qc, data.paper_id);
      return mechanisms.suggest(data.paper_id, again, data.path?.id);
    },
    onSuccess: () => (setView("list"), refresh()),
  });
  const stop = useMutation({ mutationFn: (id: string) => mechanisms.stop(id), onSuccess: () => (refresh(), toast("Stopped. Nothing was suggested")) });
  const afterFill = (written: Record<string, string>) => {
    qc.setQueriesData<PaperPasses>({ queryKey: ["passes", data.paper_id] }, (old) => (old ? { ...old, answers: { ...old.answers, ...written } } : old));
    refresh();
    setView("auto");
    setTimeout(() => {
      showAnswerBox(data.paper_id, PLAN, false);
      showAnswerBox(data.paper_id, MECH, true);
      const box = document.getElementById(`ans-${data.paper_id}-${MECH}`) as HTMLTextAreaElement | null;
      box?.setSelectionRange(box.value.length, box.value.length); // the caret after "Why this one: "
    }, 80);
  };
  const use = useMutation({
    mutationFn: async (m: Mechanism) => {
      await answerSavesLanded(qc, data.paper_id);
      return mechanisms.choose(s!.id, m.n);
    },
    onSuccess: (r) => afterFill(r.answers),
    onError: (e, m) => {
      const cur = e instanceof ApiError && e.status === 409 ? (e.body as { detail?: { current?: Record<string, string> } })?.detail?.current : undefined;
      if (cur) setReplacing({ m, current: cur });
    },
  });
  const replace = useMutation({
    mutationFn: (m: Mechanism) => mechanisms.choose(s!.id, m.n, true),
    onSuccess: (r) => {
      const prev = replacing?.current ?? {};
      setReplacing(null);
      afterFill(r.answers);
      toast("Answers replaced", {
        label: "Undo",
        run: () =>
          void Promise.all([passes.answer(data.paper_id, MECH, prev[MECH] ?? ""), passes.answer(data.paper_id, PLAN, prev[PLAN] ?? "")]).then(() => {
            qc.setQueriesData<PaperPasses>({ queryKey: ["passes", data.paper_id] }, (old) => (old ? { ...old, answers: { ...old.answers, [MECH]: prev[MECH] ?? "", [PLAN]: prev[PLAN] ?? "" } } : old));
            refresh();
          }),
      });
    },
  });
  const keep = useMutation({
    mutationFn: () => mechanisms.choose(s!.id, null),
    onSuccess: () => (setReplacing(null), setView("auto"), refresh(), toast("Kept your answers. Nothing was written")),
  });
  const own = () => {
    setView("own");
    setTimeout(() => showAnswerBox(data.paper_id, MECH, true), 60);
  };
  const err = <ErrorText error={suggest.error ?? stop.error ?? (use.error instanceof ApiError && use.error.status === 409 ? null : use.error) ?? replace.error ?? keep.error} />;
  const hasAnswers = Boolean(fold(data.answers[MECH]) || fold(data.answers[PLAN]));
  const noModel = model && !model.ok;
  const suggestBtn = (label: string, primary: boolean, again = false) => (
    <Button size="sm" variant={primary ? "primary" : "default"} onClick={() => suggest.mutate(again)} disabled={suggest.isPending || Boolean(noModel)} title={noModel ? (model?.reason ?? undefined) : undefined} data-testid={again ? "suggest-again" : "suggest"}>
      {label}
    </Button>
  );
  const noModelNote = noModel && (
    <span className="text-xs text-muted" data-testid="suggest-no-model">
      Suggestions need an AI model ·{" "}
      <Link to="/preferences" className="text-accent underline">
        Preferences
      </Link>
    </span>
  );

  let body: React.ReactNode;
  if (view === "own") {
    body = (
      <div className="choose" data-testid="choose-own">
        <span className="text-[13px]">
          Writing your own mechanism.{" "}
          <button type="button" className="link" onClick={() => setView("list")}>
            Show suggestions
          </button>
        </span>
      </div>
    );
  } else if (s?.status === "running") {
    body = (
      <div className="choose" data-testid="choose-running">
        <div className="choose-h">
          <h3>Choose a mechanism</h3>
          <Button size="sm" variant="ghost" onClick={() => stop.mutate(s.id)} disabled={stop.isPending} data-testid="suggest-stop">
            Stop
          </Button>
        </div>
        <span className="text-[13px] text-muted" role="status">
          <span className="spin" aria-hidden /> Reading the method and your pass 2–3 answers…
        </span>
        <div className="mechs">
          {[0, 1, 2].map((i) => (
            <div key={i} className="mech-skel" aria-hidden>
              <div className="bar w-[70%]" />
              <div className="bar" />
              <div className="bar w-[85%]" />
              <div className="bar w-[55%]" />
            </div>
          ))}
        </div>
      </div>
    );
  } else if (s?.status === "failed" && (view === "list" || !hasAnswers)) {
    body = (
      <div className="choose" data-testid="choose-failed">
        <h3>Choose a mechanism</h3>
        <span className="text-[13px] text-warn">{s.error === "Stopped." ? "Stopped. Nothing was suggested." : s.error}</span>
        <div className="flex flex-wrap gap-1.5">
          {suggestBtn("Try again", true, true)}
          <Button size="sm" variant="ghost" onClick={own}>
            Write my own
          </Button>
        </div>
      </div>
    );
  } else if (s?.status === "done" && (view === "list" || (view === "auto" && s.chosen_at == null))) {
    body = <Candidates data={data} s={s} onUse={(m) => use.mutate(m)} busy={use.isPending || replace.isPending} onOwn={own} again={suggestBtn("Suggest again", false, true)} />;
  } else if (s?.status === "done" && s.chosen_n != null) {
    const m = s.candidates.find((c) => c.n === s.chosen_n);
    body = (
      <div className="choose" data-testid="choose-chosen">
        <div className="choose-h">
          <span className="min-w-0 flex-1 text-[13px]">
            Chosen: <b>{m?.name}</b>
          </span>
          <Button size="sm" variant="ghost" onClick={() => setView("list")} data-testid="choose-change">
            Change
          </Button>
        </div>
      </div>
    );
  } else if (s?.status === "done") {
    body = (
      <div className="choose soft" data-testid="choose-kept">
        <span className="text-[13px]">You kept your own answers.</span>
        <Button size="sm" variant="ghost" className="self-start" onClick={() => setView("list")}>
          Show suggestions
        </Button>
      </div>
    );
  } else if (hasAnswers) {
    // answers written before (or without) suggestions: kept as they are, help on request
    body = (
      <div className="choose soft" data-testid="choose-quiet">
        <span className="text-[13px]">Your answers are kept as they are. Want help narrowing to one mechanism?</span>
        <div className="flex flex-wrap items-center gap-1.5">
          {suggestBtn("Suggest mechanisms", false)}
          {noModelNote}
        </div>
      </div>
    );
  } else {
    body = (
      <div className="choose" data-testid="choose-empty">
        <h3>Choose a mechanism</h3>
        <span className="text-[13px] text-muted">
          Not sure which idea to implement? Get 2–3 mechanisms from the paper's method and your pass 2 and 3 answers, each with the smallest experiment that would show it working.
        </span>
        <div className="flex flex-wrap items-center gap-1.5">
          {suggestBtn("Suggest mechanisms", true)}
          <Button size="sm" variant="ghost" onClick={own} data-testid="write-own">
            Write my own
          </Button>
          {noModelNote}
        </div>
      </div>
    );
  }
  return (
    <>
      {body}
      {err}
      {replacing && <ReplaceDialog m={replacing.m} current={replacing.current} busy={replace.isPending || keep.isPending} onKeep={() => keep.mutate()} onReplace={() => replace.mutate(replacing.m)} />}
    </>
  );
}

function Candidates({ data, s, onUse, busy, onOwn, again }: { data: PaperPasses; s: MechanismCard; onUse: (m: Mechanism) => void; busy: boolean; onOwn: () => void; again: React.ReactNode }) {
  return (
    <div className="choose" data-testid="choose-ready">
      <div className="choose-h">
        <h3>Choose a mechanism</h3>
        <span className="text-xs text-muted">From the paper and your answers</span>
        {again}
      </div>
      {s.stale && (
        <div className="callout-row warn" data-testid="mech-stale">
          Your pass 2 or 3 answers changed since these suggestions.
        </div>
      )}
      {s.paper_only && <span className="text-xs text-muted">From the paper only: your pass 2 and 3 answers make these more specific.</span>}
      <div className="mechs">
        {s.candidates.map((m) => (
          <MechCard key={m.n} data={data} m={m} picked={s.chosen_n === m.n} onUse={() => onUse(m)} busy={busy} />
        ))}
      </div>
      <Button size="sm" variant="ghost" className="self-start" onClick={onOwn} data-testid="write-own">
        Write my own instead
      </Button>
    </div>
  );
}

/** One suggested mechanism: name, what, why, the answers it builds on (a click flashes that answer), the smallest
 * experiment, Done when, the page its quote was found on ("no page" when it wasn't), Use this. */
export function MechCard({ data, m, picked, onUse, busy }: { data: PaperPasses; m: Mechanism; picked: boolean; onUse: () => void; busy: boolean }) {
  const toast = useToast((s) => s.show);
  return (
    <article className="mech" data-picked={picked || undefined} aria-label={m.name} data-testid="mech">
      <div className="mech-name">{m.name}</div>
      <div className="text-[13px]">{m.what}</div>
      {m.why && <div className="text-xs text-muted">{m.why}</div>}
      {m.from.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {m.from.map((f) => (
            <button
              key={f.key}
              type="button"
              className="mech-chip"
              title={`Builds on your answer to: ${f.question}`}
              data-testid="mech-from"
              onClick={() => {
                if (!showAnswerBox(data.paper_id, f.key, false)) toast(`Builds on your answer to: ${f.question}`);
              }}
            >
              <span>↳ {f.question}</span>
            </button>
          ))}
        </div>
      )}
      <dl className="mech-dl">
        <div>
          <dt>Smallest experiment · ~{m.experiment.hours} h</dt>
          <dd>
            {m.experiment.setup}
            <br />
            <span className="text-muted">Data: {m.experiment.data}</span>
          </dd>
        </div>
        <div>
          <dt>Done when</dt>
          <dd>{m.done_when}</dd>
        </div>
      </dl>
      <div className="mt-auto flex items-center justify-between gap-2">
        {m.page0 != null ? (
          <Link to="/read/$paperId" params={{ paperId: String(data.paper_id) }} search={{ page: m.page0 + 1 }} className="page-chip" title={`“${m.quote}”`} data-testid="mech-page">
            p. {m.page0 + 1}
          </Link>
        ) : (
          <span className="page-chip none" title="The quote wasn't found in the paper, so no page is shown" data-testid="mech-nopage">
            no page
          </span>
        )}
        <Button size="sm" variant="primary" onClick={onUse} disabled={busy} data-testid="mech-use">
          Use this
        </Button>
      </div>
    </article>
  );
}

/** "Replace your answers?": both versions side by side; Keep mine (focused) writes nothing. */
export function ReplaceDialog({ m, current, busy, onKeep, onReplace }: { m: Mechanism; current: Record<string, string>; busy: boolean; onKeep: () => void; onReplace: () => void }) {
  const keepRef = useRef<HTMLButtonElement>(null);
  const f = fillTexts(m);
  return (
    <Modal
      open
      onOpenChange={(v) => !v && onKeep()}
      title="Replace your answers?"
      description={`“${m.name}” would replace what you wrote for the mechanism and the plan. “What did you find?” isn't touched.`}
      initialFocus={keepRef}
      testId="replace-dialog"
      footer={
        <>
          <Button ref={keepRef} onClick={onKeep} disabled={busy} data-testid="replace-keep">
            Keep mine
          </Button>
          <Button variant="primary" onClick={onReplace} disabled={busy} data-testid="replace-ok">
            Replace
          </Button>
        </>
      }
    >
      <div className="two-up">
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-xs text-muted">Yours now</span>
          <div className="text-box">{[current[MECH], current[PLAN]].filter(Boolean).join("\n\n")}</div>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <span className="text-xs text-muted">From the suggestion</span>
          <div className="text-box">{`${f[MECH]}…\n\n${f[PLAN]}`}</div>
        </div>
      </div>
    </Modal>
  );
}

// ---- the Pass 4 code row ----------------------------------------------------------------------------------
export function CodePill({ code }: { code: Pass4Experiment["code"] }) {
  return code.ok ? (
    <Pill tone="good" data-testid="code-ran">
      ✓ code ran{code.at ? ` · ${shortDate(code.at)}` : ""}
    </Pill>
  ) : (
    <Pill tone="warn" data-testid="code-none">
      no code run yet
    </Pill>
  );
}

const STATUS_TONE = { done: "good", running: "acc", planned: "neutral", dropped: "neutral" } as const;

/** Experiments linked as pass 4's (each with whether code ran), Start an experiment, and this paper's other
 * experiments with Use for pass 4 / Count toward Reproduce. Nothing gets a purpose on its own. */
export function Pass4Code({ data }: { data: PaperPasses }) {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const [drawer, setDrawer] = useState(false);
  const saving = useIsMutating({ mutationKey: answerMutationKey(data.paper_id) }) > 0;
  const exps = data.pass4?.experiments ?? [];
  const mine = exps.filter((e) => e.purpose === "pass4");
  const other = exps.filter((e) => e.purpose === null);
  const purpose = useMutation({
    mutationFn: ({ e, p }: { e: Pass4Experiment; p: Purpose | null }) => journal.setPurpose(e.id, data.paper_id, p),
    onSuccess: (_r, { e, p }) => {
      void qc.invalidateQueries({ queryKey: ["passes", data.paper_id] });
      void qc.invalidateQueries({ queryKey: ["reproduce", data.paper_id] });
      void qc.invalidateQueries({ queryKey: ["steps", data.paper_id] });
      toast(p === "pass4" ? "Now pass 4's experiment" : p === "reproduce" ? "Counted toward Reproduce" : "No longer pass 4's", {
        label: "Undo",
        run: () => void journal.setPurpose(e.id, data.paper_id, e.purpose).then(() => void qc.invalidateQueries({ queryKey: ["passes", data.paper_id] })),
      });
    },
  });
  const gate = codeGate(data, 4);
  const s = data.pass4?.suggestion;
  const chosen = s?.chosen_n != null ? s.candidates.find((c) => c.n === s.chosen_n) : undefined;
  const mech = (data.answers[MECH] ?? "").trim();
  const plan = (data.answers[PLAN] ?? "").trim();
  const firstLine = (t: string) => t.split(/\n/)[0].replace(/\s+/g, " ").slice(0, 120).replace(/[.?!…:]$/, "");
  const title = chosen ? `Pass 4: ${chosen.name}` : mech ? `Pass 4: ${firstLine(mech)}` : `Pass 4: one mechanism of ${firstLine(data.title)}`;
  const hypothesis = chosen ? `Done when: ${chosen.done_when}\n\n${chosen.experiment.setup}` : plan || mech;
  return (
    <div className="flex flex-col gap-1.5" data-testid="pass4-code">
      <span className="eyebrow">Pass 4 code</span>
      {mine.length ? (
        mine.map((e) => (
          <div key={e.id} className="exp-row" data-testid="pass4-exp">
            <span className="min-w-0 flex-1 truncate" title={e.title}>
              {e.title}
            </span>
            <Pill tone={STATUS_TONE[e.status]}>{e.status}</Pill>
            <CodePill code={e.code} />
            <Button size="sm" asChild>
              <Link to="/journal/$expId" params={{ expId: e.id }}>
                Open
              </Link>
            </Button>
            <Button size="sm" variant="ghost" onClick={() => purpose.mutate({ e, p: null })} disabled={purpose.isPending} title="Stop counting it as pass 4's experiment" data-testid="pass4-unuse">
              Not pass 4's
            </Button>
          </div>
        ))
      ) : (
        <span className="text-xs text-muted">None yet. One notebook, toy data, a few hours.</span>
      )}
      <Button size="sm" className="self-start" onClick={() => setDrawer(true)} disabled={saving} title={saving ? "Saving your answers…" : undefined} data-testid="pass4-experiment">
        Start an experiment
      </Button>
      {gate.locked && (
        <span className="text-xs text-warn" data-testid="pass4-need">
          Mark done unlocks once code has run in a pass 4 experiment.
        </span>
      )}
      {other.length > 0 && (
        <details className="more" open={!mine.length || undefined} data-testid="pass4-other">
          <summary>Experiments on this paper ({other.length})</summary>
          <div className="mt-1.5 flex flex-col gap-1.5">
            {other.map((e) => (
              <div key={e.id} className="exp-row" data-testid="pass4-untagged">
                <span className="min-w-0 flex-1">
                  <span className="block truncate" title={e.title}>
                    {e.title}
                  </span>
                  <span className="text-xs text-muted">
                    {e.status} · {e.code.ok ? `code ran ${e.code.at ? shortDate(e.code.at) : ""}` : "no code run yet"}
                  </span>
                </span>
                <Button size="sm" onClick={() => purpose.mutate({ e, p: "pass4" })} disabled={purpose.isPending} data-testid="use-for-pass4">
                  Use for pass 4
                </Button>
                <Button size="sm" onClick={() => purpose.mutate({ e, p: "reproduce" })} disabled={purpose.isPending} data-testid="count-reproduce">
                  Count toward Reproduce
                </Button>
              </div>
            ))}
            <span className="text-xs text-muted">Not tagged, because they were started before this change or elsewhere. Nothing moves unless you press one of these.</span>
          </div>
        </details>
      )}
      <ErrorText error={purpose.error} />
      <StartExperimentDrawer
        open={drawer}
        onClose={() => setDrawer(false)}
        prefill={{
          title: title.slice(0, 200),
          hypothesis: hypothesis.slice(0, 4000),
          papers: [{ id: data.paper_id, title: data.title, year: null }],
          from: "Pass 4",
          purpose: { kind: "pass4", paperId: data.paper_id },
          doneWhen: chosen?.done_when,
        }}
      />
    </div>
  );
}
