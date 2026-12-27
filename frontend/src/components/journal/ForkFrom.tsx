/** Forking in the New experiment drawer (docs/phases/M17.md §17.1.1–§17.1.5): "Start from" picks up to four
 * parents and ticks files in each (a tick tree per parent); the server's plan (`journal.forkPlan`) says what
 * clashes, which requirements conflict and which volumes come along, and gives the digest Create sends back.
 * The choices here (take, keep both, leave out; a pin; a volume's mode) go into the create request. */
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useEffect, useMemo, useRef, useState } from "react";
import { bytes } from "../../lib/impl";
import { ALL, tickState, toggle, toRequest, type Rules, type Tick } from "../../lib/forkTicks";
import { journal, type Clash, type ClashChoice, type ForkPlan, type ForkRequest, type ExperimentStatus } from "../../lib/journal";
import type { TreeEntry } from "../../lib/workspace";
import { cn } from "../../lib/utils";
import { Segmented } from "../ui/bits";
import { Button } from "../ui/button";
import { Label } from "../ui/card";
import { Pill } from "../ui/pill";
import { QueryState } from "../ui/state";
import { TreeDir, TreeRow } from "./FileTree";
import { STATUS_TONE } from "./status";

export const MAX_PARENTS = 4;
const NAME = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$/;
const EDITABLE = [".py", ".txt", ".md", ".json", ".yaml", ".yml", ".toml", ".cfg", ".sh", ".csv"];
const FIXED = ["requirements.txt", "main.py"];
const fold = (s: string) => s.normalize("NFC").toLowerCase();

export interface ForkParentState {
  id: string;
  title: string;
  status?: ExperimentStatus;
  rules: Rules;
  removed?: boolean;
}
export type ClashPick = { kind: "take"; eid: string } | { kind: "both"; eid: string; to: string } | { kind: "leave" };
export type VolMode = "ro" | "rw" | "off";

/** The fork's state in the drawer, with the plan fetched (debounced) as ticks change. */
export function useFork(first?: { id: string; title: string }) {
  const [parents, setParents] = useState<ForkParentState[]>(first ? [{ id: first.id, title: first.title, rules: ALL }] : []);
  const [clear, setClear] = useState(false);
  const [clashes, setClashes] = useState<Record<string, ClashPick>>({});
  const [reqs, setReqs] = useState<Record<string, string>>({});
  const [vols, setVols] = useState<Record<string, VolMode>>({});
  const live = parents.filter((p) => !p.removed);
  const body = useMemo(() => ({ parents: live.map((p) => ({ experiment_id: p.id, ...toRequest(p.rules) })), clear_outputs: clear }), [live, clear]);
  const key = JSON.stringify(body);
  const [debounced, setDebounced] = useState(key);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(key), 300);
    return () => clearTimeout(t);
  }, [key]);
  const plan = useQuery({
    queryKey: ["fork-plan", debounced],
    queryFn: () => journal.forkPlan(JSON.parse(debounced) as typeof body),
    enabled: live.length > 0,
    placeholderData: (prev) => prev,
    retry: false,
  });
  const p = live.length ? plan.data : undefined;
  const choices = (pl: ForkPlan) => resolveCount(pl, clashes, reqs);
  return {
    parents,
    setParents,
    live,
    clear,
    setClear,
    clashes,
    setClashes,
    reqs,
    setReqs,
    vols,
    setVols,
    planKey: ["fork-plan", debounced] as const,
    stale: debounced !== key || plan.isFetching,
    plan: p,
    planError: live.length ? plan.error : null,
    todo: p ? choices(p) : 0,
    request: (): ForkRequest | null => (p ? forkRequest(p, body.parents, clear, clashes, reqs, vols) : null),
  };
}
export type Fork = ReturnType<typeof useFork>;

/** A clash's pick, defaulted (main.py: the first parent's). */
export function pickOf(c: Clash, picks: Record<string, ClashPick>): ClashPick | null {
  return picks[c.key] ?? (c.main ? { kind: "take", eid: c.options[0].experiment_id } : null);
}

/** Why a "keep both" name won't do, or null. The file rename rules: a plain name, the same kind of ending. */
export function renameError(c: Clash, eid: string, to: string, all: Clash[] = []): string | null {
  const name = to.trim();
  if (!name) return "Give it a name.";
  if (name.includes("/") || name.includes("\\")) return "A name, not a path: it stays in its folder.";
  if (!NAME.test(name) || name === "." || name === "..") return "Letters, digits, _ . - only, not starting with a dot.";
  const opt = c.options.find((o) => o.experiment_id === eid);
  const orig = (opt?.path ?? c.path).split("/").pop() ?? "";
  const dot = orig.lastIndexOf(".");
  const suffix = dot > 0 ? orig.slice(dot) : "";
  if (orig.endsWith(".ipynb")) {
    if (!name.endsWith(".ipynb") && name.includes(".")) return "A notebook keeps its .ipynb ending.";
  } else if (EDITABLE.includes(suffix)) {
    if (!EDITABLE.some((s) => name.endsWith(s))) return `Keep a ${suffix} (or another text) ending.`;
  } else if (suffix) {
    if (!name.endsWith(suffix)) return `Keep the ${suffix} ending.`;
  } else if (!name.endsWith(orig)) return `A file without an ending keeps its name at the end (…${orig}).`;
  const folder = (opt?.path ?? c.path).split("/").slice(0, -1).join("/");
  const full = folder ? `${folder}/${name}` : name;
  if (FIXED.includes(fold(full))) return `PaperPath uses ${full} by name: pick another.`;
  if (all.some((x) => x.key === fold(full))) return "That name is taken too.";
  return null;
}

function resolved(c: Clash, pick: ClashPick | null, all: Clash[]): boolean {
  if (!pick) return c.identical;
  if (pick.kind === "leave") return true;
  if (pick.kind === "take") return c.folder_from.length === 0;
  return renameError(c, pick.eid, pick.to, all) === null;
}

/** How many clashes and pins still need a choice (Create stays off until none). */
export function resolveCount(p: ForkPlan, picks: Record<string, ClashPick>, reqs: Record<string, string>): number {
  return p.clashes.filter((c) => !resolved(c, pickOf(c, picks), p.clashes)).length + p.requirements.conflicts.filter((c) => !(reqs[c.name] ?? "").trim()).length;
}

/** The create request's fork from the plan and the choices. */
export function forkRequest(
  p: ForkPlan,
  parents: ForkRequest["parents"],
  clear: boolean,
  picks: Record<string, ClashPick>,
  reqs: Record<string, string>,
  vols: Record<string, VolMode>,
): ForkRequest {
  const out: ClashChoice[] = [];
  for (const c of p.clashes) {
    const k = pickOf(c, picks);
    if (!k) continue;
    if (k.kind === "take") out.push({ path: c.path, take: k.eid });
    else if (k.kind === "leave") c.options.forEach((o) => out.push({ path: c.path, leave_out: o.experiment_id }));
    else {
      const other = c.options.find((o) => o.experiment_id !== k.eid);
      if (other && c.folder_from.length === 0) out.push({ path: c.path, take: other.experiment_id });
      out.push({ path: c.path, rename: { experiment_id: k.eid, to: k.to.trim() } });
    }
  }
  return {
    parents,
    clear_outputs: clear,
    digest: p.digest,
    clashes: out,
    requirements: Object.fromEntries(p.requirements.conflicts.map((c) => [c.name, (reqs[c.name] ?? "").trim()])),
    volumes: p.volumes.items.filter((v) => (vols[v.volume_id] ?? "ro") !== "off").map((v) => ({ volume_id: v.volume_id, mode: (vols[v.volume_id] ?? "ro") as "ro" | "rw" })),
  };
}

/** The prefilled title: one parent "<title> (fork)", more "<A> + <B>" (cut at 200). */
export function forkTitle(titles: string[]): string {
  return (titles.length === 1 ? `${titles[0]} (fork)` : titles.join(" + ")).slice(0, 200);
}

// ---- Start from: the parents and their tick trees -------------------------------------------------------
export function StartFrom({ fork }: { fork: Fork }) {
  const [picking, setPicking] = useState(false);
  const { parents, setParents, plan } = fork;
  const add = (x: { id: string; title: string; status: ExperimentStatus }) => (setParents((ps) => [...ps, { ...x, rules: {} }]), setPicking(false));
  return (
    <section className="flex flex-col gap-2" aria-label="Start from" data-testid="start-from">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto">
          <Label>Start from</Label>
        </span>
        {parents.length > 0 && <span className="text-[12px] text-muted">tick what to bring from each</span>}
      </div>
      {parents.map((p, i) => (
        <ParentBlock
          key={p.id}
          p={p}
          facts={plan?.parents.find((x) => x.id === p.id)}
          onRules={(rules) => setParents((ps) => ps.map((x, j) => (j === i ? { ...x, rules } : x)))}
          onDrop={() => setParents((ps) => ps.filter((_, j) => j !== i))}
        />
      ))}
      {picking ? (
        <ParentPicker picked={parents.map((p) => p.id)} onPick={add} onCancel={() => setPicking(false)} />
      ) : (
        parents.length < MAX_PARENTS && (
          <Button size="sm" variant="ghost" className="self-start" onClick={() => setPicking(true)} data-testid="fork-from">
            {parents.length ? "+ Fork from another experiment…" : "+ Fork from an experiment…"}
          </Button>
        )
      )}
      {parents.length > 0 && <span className="text-[12px] text-muted">Files are copied as they are now. Runs, outputs, sessions and hidden files never come along.</span>}
    </section>
  );
}

function ParentPicker({ picked, onPick, onCancel }: { picked: string[]; onPick: (x: { id: string; title: string; status: ExperimentStatus }) => void; onCancel: () => void }) {
  const exps = useQuery({ queryKey: ["journal", "experiments"], queryFn: journal.experiments });
  const [q, setQ] = useState("");
  const list = (exps.data?.experiments ?? []).filter((x) => x.title.toLowerCase().includes(q.trim().toLowerCase())).slice(0, 30);
  return (
    <div className="flex flex-col gap-1.5 rounded-[var(--radius-control)] border border-line bg-surface p-2" data-testid="parent-picker">
      <input autoFocus aria-label="Search your experiments" placeholder="Search your experiments" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Escape" && (e.stopPropagation(), onCancel())} />
      <QueryState pending={exps.isPending} error={exps.error}>
        <ul className="m-0 flex max-h-[220px] list-none flex-col overflow-y-auto p-0" aria-label="Experiments">
          {list.map((x) => {
            const on = picked.includes(x.id);
            return (
              <li key={x.id}>
                <button
                  type="button"
                  disabled={on}
                  onClick={() => onPick({ id: x.id, title: x.title, status: x.status })}
                  className="flex w-full flex-col items-start gap-0.5 rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-surface-2 disabled:cursor-not-allowed disabled:opacity-55"
                  data-testid="parent-option"
                >
                  <span className="flex w-full items-center gap-2">
                    <b className="min-w-0 flex-1 truncate font-medium">{x.title}</b>
                    <Pill tone={STATUS_TONE[x.status]}>{x.status}</Pill>
                  </span>
                  <span className="text-[11.5px] text-muted">{on ? "already picked" : x.papers.length ? x.papers.join("; ").slice(0, 90) : "no papers"}</span>
                </button>
              </li>
            );
          })}
          {exps.data && list.length === 0 && <li className="px-2 py-1 text-[12.5px] text-muted">No experiment matches.</li>}
        </ul>
      </QueryState>
      <Button size="sm" variant="ghost" className="self-end" onClick={onCancel}>
        Cancel
      </Button>
    </div>
  );
}

function ParentBlock({ p, facts, onRules, onDrop }: { p: ForkParentState; facts?: ForkPlan["parents"][number]; onRules: (r: Rules) => void; onDrop: () => void }) {
  const [shut, setShut] = useState(false);
  const [open, setOpen] = useState<Set<string>>(new Set());
  return (
    <div className="overflow-hidden rounded-[var(--radius-control)] border border-line bg-surface" data-testid="fork-parent" data-id={p.id}>
      <div className="flex items-center gap-1.5 border-b border-line py-2 pl-2 pr-1.5">
        <Button size="sm" variant="ghost" className="!px-1" onClick={() => setShut((v) => !v)} aria-label={`${shut ? "Show" : "Hide"} files of ${p.title}`} aria-expanded={!shut}>
          {shut ? "▸" : "▾"}
        </Button>
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2.5 gap-y-0.5">
          <span className="inline-flex min-w-0 flex-wrap items-center gap-2">
            {p.removed ? (
              <b className="text-[13.5px]">
                <s className="text-muted">{p.title}</s> <span className="text-[12px] font-normal text-muted">(removed)</span>
              </b>
            ) : (
              <Link to="/journal/$expId" params={{ expId: p.id }} target="_blank" className="text-[13.5px] font-semibold text-accent hover:underline">
                {p.title}
              </Link>
            )}
            {(facts?.status ?? p.status) && <Pill tone={STATUS_TONE[(facts?.status ?? p.status)!]}>{facts?.status ?? p.status}</Pill>}
          </span>
          {facts && (
            <span className="ml-auto whitespace-nowrap text-[12px] text-muted" data-testid="parent-sum">
              {facts.files} of {facts.total} file{facts.total === 1 ? "" : "s"} · {bytes(facts.bytes)}
            </span>
          )}
        </span>
        <Button size="sm" variant="ghost" onClick={onDrop} aria-label={`Don't fork from ${p.title}`}>
          ×
        </Button>
      </div>
      {!shut && !p.removed && (
        <div className="max-h-[260px] overflow-auto py-1" role="tree" aria-label={`Files of ${p.title}`}>
          <TickTree eid={p.id} rules={p.rules} onRules={onRules} open={open} onOpen={setOpen} />
        </div>
      )}
    </div>
  );
}

/** A checkbox that can show "some". */
export function TriBox({ state, onChange, disabled, label }: { state: Tick; onChange?: () => void; disabled?: boolean; label: string }) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = state === "some";
  }, [state]);
  return <input ref={ref} type="checkbox" checked={state === "on"} onChange={onChange} disabled={disabled} aria-label={label} aria-checked={state === "some" ? "mixed" : state === "on"} className="shrink-0" />;
}

/** The parent's folder as a tick tree: the file pane's tree with checkboxes; run-written folders greyed. */
export function TickTree({ eid, rules, onRules, open, onOpen }: { eid: string; rules: Rules; onRules: (r: Rules) => void; open: Set<string>; onOpen: (s: Set<string>) => void }) {
  const flip = (x: TreeEntry) => onOpen(open.has(x.path) ? new Set([...open].filter((y) => y !== x.path)) : new Set([...open, x.path]));
  return (
    <TreeDir
      source={{ kind: "exp", eid }}
      dir=""
      depth={0}
      isOpen={(x) => open.has(x.path) && !x.read_only}
      renderRow={(x, depth) => {
        const isDir = x.kind === "dir";
        const reqs = x.path === "requirements.txt";
        const meta = x.read_only ? "made by runs, not copied" : reqs ? "merged below" : !isDir && x.size != null ? bytes(x.size) : null;
        return (
          <TreeRow
            entry={x}
            depth={depth}
            open={open.has(x.path)}
            muted={x.read_only}
            onToggle={() => !x.read_only && flip(x)}
            testId="tick-row"
            title={x.read_only ? "Written by runs and kernels: never copied" : x.path}
            lead={<TriBox state={reqs ? "on" : x.read_only ? "off" : tickState(rules, x.path, isDir)} disabled={x.read_only || reqs} onChange={() => onRules(toggle(rules, x.path, isDir))} label={`Copy ${x.path}`} />}
            trailing={meta ? <span className="ml-auto shrink-0 font-sans text-[11px] text-muted">{meta}</span> : null}
          />
        );
      }}
    />
  );
}

// ---- the plan's choices -------------------------------------------------------------------------------
const titleOf = (p: ForkPlan, eid: string) => p.parents.find((x) => x.id === eid)?.title ?? eid;
const shortOf = (p: ForkPlan, eid: string) => p.parents.find((x) => x.id === eid)?.short ?? eid;

export function Clashes({ fork, plan }: { fork: Fork; plan: ForkPlan }) {
  if (!plan.clashes.length) return null;
  const left = plan.clashes.filter((c) => !resolved(c, pickOf(c, fork.clashes), plan.clashes)).length;
  const set = (k: string, v: ClashPick) => fork.setClashes((s) => ({ ...s, [k]: v }));
  return (
    <section className="flex flex-col gap-2" aria-label="Same name" data-testid="clashes">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto">
          <Label>Same name</Label>
        </span>
        {left ? <Pill tone="warn">{left} to resolve</Pill> : <Pill tone="good">resolved</Pill>}
      </div>
      {plan.clashes.map((c) => {
        if (c.identical && !fork.clashes[c.key])
          return (
            <div key={c.key} className="flex flex-col gap-1 rounded-[var(--radius-control)] border border-line bg-surface px-3 py-2.5 text-[13px]" data-testid="clash" data-path={c.path}>
              <span className="flex flex-wrap items-center gap-1.5 font-mono text-[12.5px] font-semibold">
                {c.path} <Pill>identical in {c.options.length === 2 ? "both" : "all"}</Pill>
              </span>
              <span className="text-[12px] text-muted">The copy from {titleOf(plan, c.options[0].experiment_id)} is kept; nothing to choose.</span>
            </div>
          );
        const pick = pickOf(c, fork.clashes);
        const done = resolved(c, pick, plan.clashes);
        const name = `clash-${c.key}`;
        const renamable = c.options.filter((o) => o.renamable);
        const target = pick?.kind === "both" ? pick.eid : renamable.at(-1)?.experiment_id;
        const err = pick?.kind === "both" ? renameError(c, pick.eid, pick.to, plan.clashes) : null;
        return (
          <div key={c.key} className={cn("flex flex-col gap-1.5 rounded-[var(--radius-control)] border bg-surface px-3 py-2.5 text-[13px]", done ? "border-line" : "border-warn")} data-testid="clash" data-path={c.path}>
            <span className="font-mono text-[12.5px] font-semibold">{c.path}</span>
            {c.main && <span className="text-[12px] text-muted">Every experiment has its own main.py: pick one.</span>}
            {c.folder_from.length > 0 && <span className="text-[12px] text-muted">A folder of this name comes from {c.folder_from.map((e) => titleOf(plan, e)).join(", ")}, so this file needs another name.</span>}
            {c.folder_from.length === 0 &&
              c.options.map((o) => (
                <label key={o.experiment_id} className="flex min-h-[28px] cursor-pointer items-start gap-2">
                  <input type="radio" name={name} className="mt-[3px]" checked={pick?.kind === "take" && pick.eid === o.experiment_id} onChange={() => set(c.key, { kind: "take", eid: o.experiment_id })} />
                  <span>
                    Use the one from <b>{titleOf(plan, o.experiment_id)}</b> <span className="text-[12px] text-muted">{bytes(o.size)}</span>
                  </span>
                </label>
              ))}
            {target && (
              <div className="flex min-h-[28px] flex-wrap items-center gap-2">
                <label className="flex cursor-pointer items-start gap-2">
                  <input
                    type="radio"
                    name={name}
                    className="mt-[3px]"
                    checked={pick?.kind === "both"}
                    onChange={() => {
                      const o = c.options.find((x) => x.experiment_id === target);
                      set(c.key, { kind: "both", eid: target, to: o?.suggest ?? "" });
                    }}
                  />
                  <span>
                    {c.folder_from.length ? "Rename" : "Keep both: rename"} the one from <b>{titleOf(plan, target)}</b> to
                  </span>
                </label>
                {pick?.kind === "both" && (
                  <input
                    type="text"
                    className="!min-h-[var(--h-control-sm)] min-w-[160px] flex-1 !py-0.5 font-mono !text-[12.5px]"
                    aria-label={`New name for ${c.path} from ${titleOf(plan, pick.eid)}`}
                    value={pick.to}
                    onChange={(e) => set(c.key, { ...pick, to: e.target.value })}
                    data-testid="clash-rename"
                  />
                )}
              </div>
            )}
            {(!target || c.folder_from.length > 0 || renamable.length === 0) && (
              <label className="flex min-h-[28px] cursor-pointer items-start gap-2">
                <input type="radio" name={name} className="mt-[3px]" checked={pick?.kind === "leave"} onChange={() => set(c.key, { kind: "leave" })} />
                <span>Leave {c.options.length > 1 ? "these" : "this one"} out</span>
              </label>
            )}
            {err && (
              <span className="text-[12px] text-bad" role="alert">
                {err}
              </span>
            )}
          </div>
        );
      })}
    </section>
  );
}

export function Requirements({ fork, plan }: { fork: Fork; plan: ForkPlan }) {
  const rq = plan.requirements;
  const [editing, setEditing] = useState<string | null>(null);
  const left = rq.conflicts.filter((c) => !(fork.reqs[c.name] ?? "").trim()).length;
  const from = (eids: string[]) => eids.map((e) => shortOf(plan, e)).join(" + ");
  return (
    <section className="flex flex-col gap-2" aria-label="requirements.txt" data-testid="fork-reqs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto">
          <Label>requirements.txt</Label>
        </span>
        {rq.conflicts.length > 0 && (left ? <Pill tone="warn">{left} pin{left === 1 ? "" : "s"} to choose</Pill> : <Pill tone="good">resolved</Pill>)}
        <span className="text-[12px] text-muted">{rq.verbatim != null && plan.parents.length === 1 ? "copied as it is" : "merged by package name"}</span>
      </div>
      <div className="rounded-[var(--radius-control)] border border-line bg-code py-1.5 font-mono text-[12.5px]">
        {rq.lines.map((ln) => {
          if (ln.line !== null)
            return (
              <div key={ln.name} className="flex min-h-[26px] flex-wrap items-center gap-2 px-3 py-0.5">
                <span>{ln.line}</span>
                <span className="ml-auto font-sans text-[11px] text-muted">{from(ln.from)}</span>
              </div>
            );
          const conf = rq.conflicts.find((c) => c.name === ln.name)!;
          const chosen = (fork.reqs[ln.name] ?? "").trim();
          const set = (v: string) => fork.setReqs((s) => ({ ...s, [ln.name]: v }));
          return (
            <div key={ln.name} data-testid="req-conflict" data-name={ln.name}>
              <div className={cn("flex min-h-[26px] flex-wrap items-center gap-2 px-3 py-0.5", !chosen && "bg-warn-weak")}>
                <span>{chosen || <>{ln.name} <span className="font-sans text-[12px] text-warn">· different pins</span></>}</span>
                <span className="ml-auto font-sans text-[11px] text-muted">{chosen ? "chosen" : "choose one"}</span>
              </div>
              <div className="flex flex-col gap-0.5 py-0.5 pl-[34px] pr-3 font-sans text-[12.5px]">
                {conf.options.map((o) => (
                  <label key={o.line} className="flex min-h-[24px] cursor-pointer flex-wrap items-center gap-2">
                    <input type="radio" name={`rq-${ln.name}`} checked={editing !== ln.name && chosen === o.line} onChange={() => (setEditing(null), set(o.line))} />
                    <code>{o.line}</code>
                    <span className="text-[12px] text-muted">from {o.from.map((e) => titleOf(plan, e)).join(", ")}</span>
                  </label>
                ))}
                <label className="flex min-h-[24px] cursor-pointer flex-wrap items-center gap-2">
                  <input type="radio" name={`rq-${ln.name}`} checked={editing === ln.name} onChange={() => setEditing(ln.name)} />
                  edit…
                  {editing === ln.name && <input type="text" className="!min-h-[var(--h-control-sm)] min-w-[160px] flex-1 !py-0.5 font-mono !text-[12.5px]" aria-label={`Line for ${ln.name}`} value={fork.reqs[ln.name] ?? ""} onChange={(e) => set(e.target.value)} />}
                </label>
              </div>
            </div>
          );
        })}
        {rq.installed.map((x) => (
          <div key={x.line} className="flex min-h-[26px] flex-wrap items-center gap-2 px-3 py-0.5">
            <span>{x.line}</span>
            <span className="ml-auto font-sans text-[11px] text-muted">{from(x.from)} · installed</span>
          </div>
        ))}
        {rq.never_installed.map((x) => (
          <div key={x.line} className="flex min-h-[26px] flex-wrap items-center gap-2 px-3 py-0.5 text-muted">
            <span>{x.line}</span>
            <span className="ml-auto font-sans text-[11px]">{from(x.from)} · kept as written, never installed</span>
          </div>
        ))}
        {rq.lines.length + rq.installed.length + rq.never_installed.length === 0 && <div className="px-3 py-0.5 text-muted">{rq.verbatim?.trim() || "(empty)"}</div>}
      </div>
    </section>
  );
}

export function Volumes({ fork, plan }: { fork: Fork; plan: ForkPlan }) {
  if (!plan.volumes.items.length) return null;
  return (
    <section className="flex flex-col gap-2" aria-label="Volumes" data-testid="fork-volumes">
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-auto">
          <Label>Volumes</Label>
        </span>
        <span className="text-[12px] text-muted">attached by default to its runs</span>
      </div>
      <div className="flex flex-col rounded-[var(--radius-card)] border border-line bg-surface px-3 py-1">
        {plan.volumes.items.map((v) => {
          const mode = fork.vols[v.volume_id] ?? "ro";
          const set = (m: VolMode) => fork.setVols((s) => ({ ...s, [v.volume_id]: m }));
          return (
            <div key={v.volume_id} className="flex min-h-[32px] flex-wrap items-center gap-2 border-b border-line py-1 text-[13px] last:border-b-0" data-testid="fork-volume" data-name={v.name}>
              <label className="flex cursor-pointer items-center gap-2">
                <input type="checkbox" checked={mode !== "off"} onChange={() => set(mode === "off" ? "ro" : "off")} aria-label={`Attach ${v.name}`} />
                <span className="font-mono text-[12.5px]">{v.name}</span>
              </label>
              <span className="text-[12px] text-muted">{Object.entries(v.modes).map(([e, m]) => `${m === "ro" ? "read-only" : "read-write"} in ${shortOf(plan, e)}`).join(", ")}</span>
              {mode !== "off" && (
                <span className="ml-auto">
                  <Segmented label={`Mode for ${v.name}`} value={mode} onChange={(m) => set(m)} options={[{ value: "ro", label: "Read-only" }, { value: "rw", label: "Read-write" }]} />
                </span>
              )}
              {mode === "rw" && (
                <span className="basis-full text-[12px] text-warn" data-testid="shared-writer">
                  Both experiments write the same volume.
                </span>
              )}
            </div>
          );
        })}
      </div>
      <span className="text-[12px] text-muted">Inherited volumes start read-only; read-write is your choice.</span>
    </section>
  );
}

export function Notebooks({ fork, plan }: { fork: Fork; plan: ForkPlan }) {
  const nb = plan.notebooks;
  const big = nb.bytes > 10e6;
  return (
    <section className="flex flex-col gap-1.5" aria-label="Notebooks" data-testid="fork-notebooks">
      <Label>Notebooks</Label>
      <label className="flex min-h-[28px] cursor-pointer items-center gap-2 text-[13px]">
        <input type="checkbox" checked={fork.clear} onChange={(e) => fork.setClear(e.target.checked)} data-testid="clear-outputs" />
        Clear outputs in copied notebooks
      </label>
      <span className={cn("text-[12px]", big ? "text-warn" : "text-muted")}>
        {nb.count ? `${bytes(nb.bytes)} of notebooks picked. Outputs are kept unless you clear them; the parent's kernel history isn't carried over.` : "No notebooks picked."}
      </span>
      {fork.clear && nb.byte_cloned.length > 0 && (
        <span className="text-[12px] text-muted" data-testid="byte-cloned">
          Kept as they are: {nb.byte_cloned.map((x) => `${x.path} (${x.why})`).join(", ")}.
        </span>
      )}
      {nb.count > 0 && <span className="text-[12px] text-muted">Packages installed in a parent's kernel without saving aren't copied; add them to requirements if the notebooks need them.</span>}
    </section>
  );
}
