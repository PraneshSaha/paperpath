/** Start an experiment (docs/phases/M9a.md §9.2), or test questions in one (M11 §11.4): with questions, a new
 * experiment testing them or an existing one they're added to; without, a blank one, or a fork of up to four
 * earlier ones (M17: "Start from", picked files copied with their provenance). Creating makes the folder and
 * opens the experiment's page. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { ApiError } from "../../lib/api";
import { bytes } from "../../lib/impl";
import { journal, type ForkPlan, type PaperBrief, type Purpose } from "../../lib/journal";
import { Clashes, Notebooks, Requirements, StartFrom, Volumes, forkTitle, useFork } from "./ForkFrom";
import { isPaid, runnerLabel, useRunners, type Machine } from "../../lib/runners";
import { MachinePicker } from "../impl/MachinePicker";
import { usableRunners } from "../impl/RunnerPicker";
import { Segmented } from "../ui/bits";
import { shortTitle } from "../../lib/onward";
import { PaperSearch } from "../PaperSearch";
import { useToast } from "../toast";
import { Button } from "../ui/button";
import { Callout } from "../ui/callout";
import { Drawer } from "../ui/drawer";
import { ErrorText, Field } from "../ui/field";
import { QueryState } from "../ui/state";
import { Toolbar } from "../ui/toolbar";

/** `prefill` (a discussion turn, M10): the title and hypothesis to start from; never a command or files. */
export function StartExperimentDrawer({
  open,
  itemIds,
  onClose,
  prefill,
  forkFrom,
}: {
  open: boolean;
  /** "Fork…" on an experiment's page (M17): that experiment as the first parent, every file ticked */
  forkFrom?: { id: string; title: string };
  /** the questions to test (M11) */
  itemIds?: string[] | null;
  onClose: () => void;
  /** `purpose` (M16): link that paper as the experiment's pass 4 or Reproduce paper; `doneWhen` goes into main.py */
  prefill?: { title: string; hypothesis: string; papers: PaperBrief[]; from?: string; purpose?: { kind: Purpose; paperId: number }; doneWhen?: string };
}) {
  const testing = Boolean(itemIds?.length);
  const [forking, setForking] = useState(Boolean(forkFrom));
  useEffect(() => setForking(Boolean(forkFrom)), [forkFrom, open]);
  const description = testing ? "Everything here can be changed later." : prefill?.from ? `From ${prefill.from}. Everything here can be changed later.` : "A folder you edit and run, with its own journal.";
  return (
    <Drawer
      open={open}
      onOpenChange={(v) => !v && onClose()}
      title={testing ? "Test in an experiment" : forking ? "Fork an experiment" : "Start an experiment"}
      description={forking ? "Picked files are copied into a new folder. Everything else here can be changed later." : description}
    >
      {open &&
        (testing ? (
          <TestQuestions key={itemIds!.join(",")} itemIds={itemIds!} onClose={onClose} />
        ) : (
          <ExperimentForm
            onClose={onClose}
            title={prefill?.title}
            hypothesis={prefill?.hypothesis}
            papers={prefill?.papers}
            purpose={prefill?.purpose}
            doneWhen={prefill?.doneWhen}
            forkFrom={forkFrom}
            canFork={!prefill?.purpose}
            onForking={setForking}
          />
        ))}
    </Drawer>
  );
}

function TestQuestions({ itemIds, onClose }: { itemIds: string[]; onClose: () => void }) {
  const pre = useQuery({ queryKey: ["journal", "prefill", ...itemIds], queryFn: () => journal.prefill(itemIds) });
  const exps = useQuery({ queryKey: ["journal", "experiments"], queryFn: journal.experiments });
  const [target, setTarget] = useState<"new" | "existing">("new");
  const d = pre.data;
  return (
    <QueryState pending={pre.isPending} error={pre.error}>
      {d && (
        <div className="flex flex-col gap-4" data-testid="test-questions">
          <ul aria-label="Questions to test" className="m-0 flex list-none flex-col gap-1.5 p-0">
            {d.items.map((i) => (
              <li key={i.id} className="quote-line m-0">
                {i.text}
              </li>
            ))}
          </ul>
          {d.existing.length > 0 && (
            <Callout tone="info">
              Also tested in{" "}
              {d.existing.map((e, i) => (
                <span key={e.id}>
                  {i > 0 && ", "}
                  <Link to="/journal/$expId" params={{ expId: e.id }} className="text-accent hover:underline" onClick={onClose}>
                    {e.title}
                  </Link>
                </span>
              ))}
              . A question can have several tests.
            </Callout>
          )}
          {(exps.data?.experiments.length ?? 0) > 0 && (
            <Segmented
              label="Experiment"
              value={target}
              onChange={setTarget}
              options={[
                { value: "new", label: "New experiment" },
                { value: "existing", label: "Add to an existing one" },
              ]}
            />
          )}
          {target === "new" ? (
            <ExperimentForm onClose={onClose} itemIds={itemIds} title={d.title} papers={d.papers} />
          ) : (
            <AddToExisting itemIds={itemIds} experiments={exps.data?.experiments ?? []} onClose={onClose} />
          )}
        </div>
      )}
    </QueryState>
  );
}

function AddToExisting({ itemIds, experiments, onClose }: { itemIds: string[]; experiments: { id: string; title: string }[]; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const [eid, setEid] = useState(experiments[0]?.id ?? "");
  const add = useMutation({
    mutationFn: () => journal.linkItems(eid, itemIds),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["journal"] });
      void qc.invalidateQueries({ queryKey: ["bank"] });
      onClose();
      toast(`${itemIds.length} question${itemIds.length === 1 ? "" : "s"} under test`);
      void navigate({ to: "/journal/$expId", params: { expId: eid } });
    },
  });
  return (
    <div className="flex flex-col gap-3">
      <Field label="Experiment" htmlFor="test-exp">
        <select id="test-exp" value={eid} onChange={(e) => setEid(e.target.value)}>
          {experiments.map((x) => (
            <option key={x.id} value={x.id}>
              {x.title}
            </option>
          ))}
        </select>
      </Field>
      <Toolbar end>
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" onClick={() => add.mutate()} disabled={!eid || add.isPending} data-testid="add-to-experiment">
          Add and open
        </Button>
      </Toolbar>
      <ErrorText error={add.error} />
    </div>
  );
}

export function ExperimentForm({
  onClose,
  itemIds,
  title: t0 = "",
  hypothesis: h0 = "",
  papers: p0 = [],
  purpose,
  doneWhen,
  forkFrom,
  canFork = false,
  onForking,
}: {
  onClose: () => void;
  itemIds?: string[];
  title?: string;
  hypothesis?: string;
  papers?: PaperBrief[];
  purpose?: { kind: Purpose; paperId: number };
  doneWhen?: string;
  forkFrom?: { id: string; title: string };
  /** offer "Start from" (not when testing questions or for a pass 4 / Reproduce paper) */
  canFork?: boolean;
  onForking?: (on: boolean) => void;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const [title, setTitle] = useState(t0);
  const [hypothesis, setHypothesis] = useState(h0);
  const [edited, setEdited] = useState({ title: Boolean(t0), hypothesis: Boolean(h0) });
  const fork = useFork(forkFrom);
  const forking = fork.live.length > 0;
  const plan = fork.plan;
  const [changed, setChanged] = useState<string | null>(null);
  useEffect(() => onForking?.(forking), [forking, onForking]);
  // the prefill follows the parents until the learner edits it
  const shownTitle = forking && !edited.title ? forkTitle(fork.live.map((p) => p.title)) : title;
  const shownHyp = forking && !edited.hypothesis && plan ? plan.prefill.hypothesis : hypothesis;
  const [papers, setPapers] = useState<PaperBrief[]>(p0);
  const [on, setOn] = useState<Set<number>>(new Set(p0.map((p) => p.id)));
  const [finding, setFinding] = useState(false);
  // Where it runs (docs/phases/M9a.md §9.10.2): a runner, and for a paid one its machine (null: Compute's defaults)
  const rs = useRunners();
  const usable = usableRunners(rs.data?.runners);
  const dflt = usable.find((r) => r.is_default) ?? usable.find((r) => r.kind === "local");
  const [runnerId, setRunnerId] = useState<string | null>(null);
  const runner = usable.find((r) => r.id === (runnerId ?? dflt?.id));
  const paid = runner && isPaid(runner.kind) ? runner.kind : null;
  const [machines, setMachines] = useState<Partial<Record<"modal" | "runpod", Machine>>>({});
  useEffect(() => {
    if (!plan) return;
    const add = plan.prefill.papers.filter((x) => !papers.some((p) => p.id === x.id));
    if (add.length) {
      setPapers((xs) => [...xs, ...add]);
      setOn((s) => new Set([...s, ...add.map((x) => x.id)]));
    }
  }, [plan]); // eslint-disable-line react-hooks/exhaustive-deps
  const create = useMutation({
    mutationFn: async () => {
      setChanged(null);
      const req = forking ? fork.request() : undefined;
      const r = await journal.create({
        title: shownTitle.trim(),
        hypothesis: shownHyp.trim(),
        ...(req ? { fork: req } : {}),
        paper_ids: papers.map((p) => p.id).filter((id) => on.has(id)),
        item_ids: itemIds,
        pass4_paper_id: purpose?.kind === "pass4" ? purpose.paperId : null,
        reproduce_paper_id: purpose?.kind === "reproduce" ? purpose.paperId : null,
        done_when: doneWhen ?? "",
      });
      if (runner && runner.id !== dflt?.id) await journal.update(r.id, { runner_id: runner.id });
      if (paid && machines[paid]) await journal.setMachine(r.id, paid, machines[paid] ?? null);
      return r;
    },
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["journal"] });
      void qc.invalidateQueries({ queryKey: ["bank"] });
      if (purpose) {
        void qc.invalidateQueries({ queryKey: ["passes", purpose.paperId] });
        void qc.invalidateQueries({ queryKey: ["reproduce", purpose.paperId] });
      }
      onClose();
      toast(
        itemIds?.length
          ? `Experiment created · ${itemIds.length} question${itemIds.length === 1 ? "" : "s"} under test`
          : forking && plan
            ? `Experiment created · ${plan.totals.files} file${plan.totals.files === 1 ? "" : "s"} copied from ${fork.live.length} experiment${fork.live.length === 1 ? "" : "s"}`
            : "Experiment created",
      );
      void navigate({ to: "/journal/$expId", params: { expId: r.id } });
    },
    onError: (err) => {
      // the plan changed since it was shown: the fresh one re-renders, the ticks are kept (§17.1.10)
      const d = err instanceof ApiError ? (err.body as { detail?: { message?: string; plan?: ForkPlan | null; removed?: string[] } } | undefined)?.detail : undefined;
      if (!d || typeof d !== "object") return;
      if (d.plan) qc.setQueryData(fork.planKey, d.plan);
      if (d.removed?.length) fork.setParents((ps) => ps.map((p) => (d.removed!.includes(p.id) ? { ...p, removed: true } : p)));
      setChanged(d.message ?? null);
    },
  });
  const blocked = forking && (!plan || fork.stale || fork.todo > 0);
  const toggle = (id: number) => setOn((s) => (s.has(id) ? new Set([...s].filter((x) => x !== id)) : new Set([...s, id])));
  return (
    <div className="flex flex-col gap-4" data-testid="start-experiment">
      {canFork && <StartFrom fork={fork} />}
      {forking && (
        <QueryState pending={!plan && !fork.planError} error={fork.planError}>
          {plan && <Clashes fork={fork} plan={plan} />}
        </QueryState>
      )}
      <Field label="Title" htmlFor="exp-title">
        <input
          id="exp-title"
          value={shownTitle}
          onChange={(e) => (setTitle(e.target.value), setEdited((x) => ({ ...x, title: true })))}
          maxLength={200}
          placeholder="e.g. Binned vs. continuous actions on fine placement"
          autoFocus={!t0 && !forkFrom}
        />
      </Field>
      <Field label="Hypothesis or question" htmlFor="exp-hyp" hint={forking && fork.live[0] ? `Prefilled from ${fork.live[0].title}.` : "What you expect, so the result can prove you wrong."}>
        <textarea id="exp-hyp" rows={3} value={shownHyp} onChange={(e) => (setHypothesis(e.target.value), setEdited((x) => ({ ...x, hypothesis: true })))} maxLength={4000} />
      </Field>
      {forking && plan && (
        <>
          <Requirements fork={fork} plan={plan} />
          <Volumes fork={fork} plan={plan} />
          <Notebooks fork={fork} plan={plan} />
          {plan.warnings.map((w) => (
            <p key={w} className="m-0 text-[12.5px] text-warn" data-testid="fork-warning">
              {w}
            </p>
          ))}
        </>
      )}
      <div className="flex flex-col gap-1">
        <span className="text-[12.5px] font-medium">Papers</span>
        {papers.length > 0 && (
          <ul aria-label="Papers" className="m-0 flex list-none flex-col gap-1 rounded-[var(--radius-control)] border border-line p-2">
            {papers.map((p) => (
              <li key={p.id}>
                <label className="flex items-start gap-2 text-[13px]">
                  <input type="checkbox" className="mt-[3px]" checked={on.has(p.id)} onChange={() => toggle(p.id)} />
                  <span>
                    <span className="font-paper">{shortTitle(p.title)}</span> <span className="text-muted">{p.year ?? ""}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        )}
        {finding ? (
          <PaperSearch
            exclude={papers.map((p) => p.id)}
            onPick={(id, t) => {
              setPapers((xs) => [...xs, { id, title: t, year: null }]);
              setOn((s) => new Set([...s, id]));
              setFinding(false);
            }}
          />
        ) : (
          <Button size="sm" variant="ghost" className="self-start" onClick={() => setFinding(true)}>
            + Add a paper
          </Button>
        )}
      </div>
      {usable.length > 1 && runner && (
        <div className="flex flex-col gap-2" data-testid="start-where">
          <span className="text-[12.5px] font-medium">Where it runs</span>
          <Segmented
            label="Runner"
            value={runner.id}
            onChange={setRunnerId}
            options={usable.map((r) => ({ value: r.id, label: <>{r.kind === "ssh" ? `${runnerLabel(r)} (SSH)` : runnerLabel(r)}{isPaid(r.kind) ? <span className="text-[11px] opacity-70">pay per second</span> : null}</> }))}
          />
          <span className="text-[12px] text-muted">
            {paid
              ? "Starts from your defaults in Compute. Each provider keeps its own machine, so switching back restores it. You'll see the most a run can cost before each run."
              : "Free. You can change this later on the experiment's Run card."}
          </span>
          {paid && <MachinePicker key={paid} provider={paid} value={machines[paid] ?? null} onChange={(m) => setMachines((x) => ({ ...x, [paid]: m }))} idPrefix="se" />}
        </div>
      )}
      {forking && plan ? (
        <Callout tone="info">
          A new folder is made under <code>~/.paperpath/experiments/</code> with {plan.totals.files} copied file{plan.totals.files === 1 ? "" : "s"} and the merged <code>requirements.txt</code>. Each copied file remembers where it came from. Command and time limit come from{" "}
          {fork.live[0].title}.
        </Callout>
      ) : (
      <Callout tone="info">
        {purpose && <>Linked as this paper's {purpose.kind === "pass4" ? "pass 4 experiment" : "reproduction"}. Add a notebook from the experiment page. </>}
        A folder is made for it with <code>main.py</code> and <code>requirements.txt</code>, under <code>~/.paperpath/experiments/</code>.
        {itemIds?.length ? " The questions show on it, under test." : null}
      </Callout>
      )}
      {changed && (
        <Callout tone="warn" data-testid="fork-changed">
          {changed}
        </Callout>
      )}
      <Toolbar end>
        {forking && plan && (
          <span className={fork.todo ? "mr-auto text-[12px] text-warn" : "mr-auto text-[12px] text-muted"} data-testid="fork-footer">
            {fork.todo ? `${fork.todo} to resolve above` : `${plan.totals.files} files · ${bytes(plan.totals.bytes)}`}
          </span>
        )}
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" onClick={() => create.mutate()} disabled={!shownTitle.trim() || create.isPending || blocked} data-testid="create-experiment">
          {create.isPending ? (forking ? "Copying…" : "Creating…") : "Create experiment"}
        </Button>
      </Toolbar>
      {!changed && <ErrorText error={create.error} />}
    </div>
  );
}
