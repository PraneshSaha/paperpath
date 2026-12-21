/** Questions under test (docs/phases/M11.md §11.4): the questions an experiment tests, each with its stage, its
 * findings from this experiment and "Record finding"; add more from the Board's questions, or stop testing one. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { journal, type Experiment } from "../../lib/journal";
import { bank } from "../../lib/passes";
import { Button } from "../ui/button";
import { Card } from "../ui/card";
import { ErrorText } from "../ui/field";
import type { FindingTarget } from "./FindingForm";
import { FindingList } from "./Findings";
import { STAGE_LABEL } from "./ItemCard";

export function QuestionsUnderTest({ e, onRecord }: { e: Experiment; onRecord: (t: FindingTarget) => void }) {
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["journal"] });
    void qc.invalidateQueries({ queryKey: ["bank"] });
  };
  const unlink = useMutation({ mutationFn: (id: string) => journal.unlinkItem(e.id, id), onSuccess: refresh });
  const link = useMutation({ mutationFn: (id: string) => journal.linkItems(e.id, [id]), onSuccess: () => (setAdding(false), refresh()) });
  const record = (ids: string[]) => onRecord({ candidates: e.items, itemIds: ids, experiment: { id: e.id, runs: e.runs } });
  return (
    <Card className="min-w-0 gap-2" data-testid="questions-under-test">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2>Questions under test</h2>
        <span className="flex gap-1.5">
          {e.items.length > 1 && (
            <Button size="sm" onClick={() => record(e.items.map((i) => i.id))}>
              Record finding…
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => setAdding((v) => !v)} data-testid="add-question">
            + Add question
          </Button>
        </span>
      </div>
      {adding && <AddQuestion exclude={e.items.map((i) => i.id)} onPick={(id) => link.mutate(id)} />}
      {e.items.length ? (
        <ul className="m-0 flex list-none flex-col p-0">
          {e.items.map((i) => (
            <li key={i.id} className="flex flex-col gap-1.5 border-b border-line py-2 last:border-b-0" data-testid="test-row">
              <span className="flex flex-wrap items-start gap-2">
                <Link to="/research" search={{ item: i.id }} className="min-w-0 flex-1 text-[13.5px] hover:text-accent">
                  {i.text}
                </Link>
                <span className="text-xs text-muted" data-testid="item-stage">
                  {STAGE_LABEL[i.stage]}
                </span>
                <Button size="sm" onClick={() => record([i.id])} data-testid="row-record">
                  Record finding
                </Button>
                <Button size="sm" variant="ghost" onClick={() => unlink.mutate(i.id)} disabled={unlink.isPending} title="It stays on the Board; its findings are kept">
                  Stop testing
                </Button>
              </span>
              <FindingList list={i.findings.filter((f) => f.experiment?.id === e.id)} hideExperiment={e.id} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="m-0 text-[13px] text-muted">
          None yet. Add a question this experiment tests, or tick some on the{" "}
          <Link to="/research" className="text-accent hover:underline">
            Board
          </Link>
          .
        </p>
      )}
      <ErrorText error={unlink.error ?? link.error} />
    </Card>
  );
}

function AddQuestion({ exclude, onPick }: { exclude: string[]; onPick: (id: string) => void }) {
  const q = useQuery({ queryKey: ["bank", "board", "pick"], queryFn: () => bank.list() });
  const items = (q.data?.items ?? []).filter((i) => !exclude.includes(i.id) && i.stage !== "dropped");
  return (
    <select aria-label="Add a question" value="" onChange={(ev) => ev.target.value && onPick(ev.target.value)}>
      <option value="">{q.isPending ? "Loading…" : items.length ? "Pick a question…" : "No other questions"}</option>
      {items.map((i) => (
        <option key={i.id} value={i.id}>
          {i.text.length > 110 ? `${i.text.slice(0, 110)}…` : i.text}
        </option>
      ))}
    </select>
  );
}
