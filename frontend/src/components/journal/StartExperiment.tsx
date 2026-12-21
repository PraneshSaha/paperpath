/** "Start experiment" (docs/phases/M9a.md §9.2): from an idea in Questions, or a blank one from the Journal.
 * Creates the experiment and its folder (main.py, requirements.txt), then opens its page. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { journal, type PaperBrief } from "../../lib/journal";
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
  itemId,
  onClose,
  prefill,
}: {
  open: boolean;
  itemId?: string | null;
  onClose: () => void;
  prefill?: { title: string; hypothesis: string; papers: PaperBrief[]; from?: string };
}) {
  const description = itemId ? "From your experiment idea. Everything here can be changed later." : prefill?.from ? `From ${prefill.from}. Everything here can be changed later.` : "A folder you edit and run, with its own journal.";
  return (
    <Drawer open={open} onOpenChange={(v) => !v && onClose()} title="Start an experiment" description={description}>
      {open && (itemId ? <FromIdea key={itemId} itemId={itemId} onClose={onClose} /> : <ExperimentForm onClose={onClose} title={prefill?.title} hypothesis={prefill?.hypothesis} papers={prefill?.papers} />)}
    </Drawer>
  );
}

function FromIdea({ itemId, onClose }: { itemId: string; onClose: () => void }) {
  const pre = useQuery({ queryKey: ["journal", "prefill", itemId], queryFn: () => journal.prefill([itemId]) });
  const d = pre.data;
  return (
    <QueryState pending={pre.isPending} error={pre.error}>
      {d && (
        <>
          <p className="quote-line m-0">{d.items[0]?.text}</p>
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
          <ExperimentForm onClose={onClose} itemIds={[itemId]} title={d.title} papers={d.papers} />
        </>
      )}
    </QueryState>
  );
}

function ExperimentForm({
  onClose,
  itemIds,
  title: t0 = "",
  hypothesis: h0 = "",
  papers: p0 = [],
}: {
  onClose: () => void;
  itemIds?: string[];
  title?: string;
  hypothesis?: string;
  papers?: PaperBrief[];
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
      const r = await journal.create({ title: title.trim(), hypothesis: hypothesis.trim(), paper_ids: papers.map((p) => p.id).filter((id) => on.has(id)), item_ids: itemIds });
      if (runner && runner.id !== dflt?.id) await journal.update(r.id, { runner_id: runner.id });
      if (paid && machines[paid]) await journal.setMachine(r.id, paid, machines[paid] ?? null);
      return r;
    },
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["journal"] });
      void qc.invalidateQueries({ queryKey: ["bank"] });
      onClose();
      toast(itemIds?.length ? "Experiment created · the idea is under test" : "Experiment created");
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
        A folder is made for it with <code>main.py</code> and <code>requirements.txt</code>, under <code>~/.paperpath/experiments/</code>.
        {itemIds?.length ? " The idea shows on it as under test." : null}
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
