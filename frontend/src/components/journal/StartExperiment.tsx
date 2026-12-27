/** Start an experiment (docs/phases/M9a.md §9.2), or test questions in one (M11 §11.4): with questions, a new
 * experiment testing them or an existing one they're added to; without, a blank one. Creating makes the folder
 * (main.py, requirements.txt) and opens the experiment's page. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { journal, type PaperBrief, type Purpose } from "../../lib/journal";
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
}: {
  open: boolean;
  /** the questions to test (M11) */
  itemIds?: string[] | null;
  onClose: () => void;
  /** `purpose` (M16): link that paper as the experiment's pass 4 or Reproduce paper; `doneWhen` goes into main.py */
  prefill?: { title: string; hypothesis: string; papers: PaperBrief[]; from?: string; purpose?: { kind: Purpose; paperId: number }; doneWhen?: string };
}) {
  const testing = Boolean(itemIds?.length);
  const description = testing ? "Everything here can be changed later." : prefill?.from ? `From ${prefill.from}. Everything here can be changed later.` : "A folder you edit and run, with its own journal.";
  return (
    <Drawer open={open} onOpenChange={(v) => !v && onClose()} title={testing ? "Test in an experiment" : "Start an experiment"} description={description}>
      {open &&
        (testing ? (
          <TestQuestions key={itemIds!.join(",")} itemIds={itemIds!} onClose={onClose} />
        ) : (
          <ExperimentForm onClose={onClose} title={prefill?.title} hypothesis={prefill?.hypothesis} papers={prefill?.papers} purpose={prefill?.purpose} doneWhen={prefill?.doneWhen} />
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

function ExperimentForm({
  onClose,
  itemIds,
  title: t0 = "",
  hypothesis: h0 = "",
  papers: p0 = [],
  purpose,
  doneWhen,
}: {
  onClose: () => void;
  itemIds?: string[];
  title?: string;
  hypothesis?: string;
  papers?: PaperBrief[];
  purpose?: { kind: Purpose; paperId: number };
  doneWhen?: string;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast((s) => s.show);
  const [title, setTitle] = useState(t0);
  const [hypothesis, setHypothesis] = useState(h0);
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
  const create = useMutation({
    mutationFn: async () => {
      const r = await journal.create({
        title: title.trim(),
        hypothesis: hypothesis.trim(),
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
      toast(itemIds?.length ? `Experiment created · ${itemIds.length} question${itemIds.length === 1 ? "" : "s"} under test` : "Experiment created");
      void navigate({ to: "/journal/$expId", params: { expId: r.id } });
    },
  });
  const toggle = (id: number) => setOn((s) => (s.has(id) ? new Set([...s].filter((x) => x !== id)) : new Set([...s, id])));
  return (
    <div className="flex flex-col gap-4" data-testid="start-experiment">
      <Field label="Title" htmlFor="exp-title">
        <input id="exp-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} placeholder="e.g. Binned vs. continuous actions on fine placement" autoFocus={!t0} />
      </Field>
      <Field label="Hypothesis or question" htmlFor="exp-hyp" hint="What you expect, so the result can prove you wrong.">
        <textarea id="exp-hyp" rows={3} value={hypothesis} onChange={(e) => setHypothesis(e.target.value)} maxLength={4000} />
      </Field>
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
      <Callout tone="info">
        {purpose && <>Linked as this paper's {purpose.kind === "pass4" ? "pass 4 experiment" : "reproduction"}. Add a notebook from the experiment page. </>}
        A folder is made for it with <code>main.py</code> and <code>requirements.txt</code>, under <code>~/.paperpath/experiments/</code>.
        {itemIds?.length ? " The questions show on it, under test." : null}
      </Callout>
      <Toolbar end>
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" onClick={() => create.mutate()} disabled={!title.trim() || create.isPending} data-testid="create-experiment">
          {create.isPending ? "Creating…" : "Create experiment"}
        </Button>
      </Toolbar>
      <ErrorText error={create.error} />
    </div>
  );
}
