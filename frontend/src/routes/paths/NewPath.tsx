import { useMutation, useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { Upload } from "lucide-react";
import { useRef, useState, type FormEvent } from "react";
import { useCombine } from "../../components/path/Combine";
import { DepthField } from "../../components/path/Onward";
import { StepLog } from "../../components/path/StepLog";
import { Segmented } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { Card } from "../../components/ui/card";
import { CheckboxField, ErrorText, Field } from "../../components/ui/field";
import { Page } from "../../components/ui/page";
import { Pill } from "../../components/ui/pill";
import { Toolbar } from "../../components/ui/toolbar";
import { api } from "../../lib/api";
import { lib } from "../../lib/library";
import { onward, type CombineBody } from "../../lib/onward";
import { parseFromYear, paths, usePath, usePathAvailability, type Depth, type NewPathBody, type Recency, type Shape } from "../../lib/paths";
import { SubscriptionPill } from "../prefs/terms";

type Tab = "topic" | "papers" | "folder" | "combine";

/** Pick library papers (search + checkboxes) or upload PDFs; both become anchors. */
function PaperPicker({ ids, setIds, files, setFiles }: { ids: number[]; setIds: (v: number[]) => void; files: { id: number; name: string }[]; setFiles: (v: { id: number; name: string }[]) => void }) {
  const [q, setQ] = useState("");
  const list = useQuery({ queryKey: ["library", "pick", q], queryFn: () => lib.list({ q, sort: "added" }) });
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: (fs: File[]) => lib.upload(fs),
    onSuccess: (r) => setFiles([...files, ...r.imported.map((x) => ({ id: x.file_id, name: x.title }))]),
  });
  const toggle = (id: number) => setIds(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);
  return (
    <div className="flex flex-col gap-3">
      <Toolbar>
        <input type="search" aria-label="Search your library" placeholder="Search your library…" value={q} onChange={(e) => setQ(e.target.value)} className="min-w-[220px] flex-1" />
        <Button onClick={() => input.current?.click()} disabled={upload.isPending}>
          <Upload size={14} strokeWidth={1.6} /> {upload.isPending ? "Uploading…" : "Upload PDFs"}
        </Button>
        <input ref={input} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(e) => e.target.files?.length && upload.mutate([...e.target.files])} />
      </Toolbar>
      <ul aria-label="Library papers" className="m-0 flex max-h-[260px] list-none flex-col gap-1 overflow-y-auto rounded-[var(--radius-control)] border border-line p-2">
        {list.data?.items.length === 0 && <li className="text-[13px] text-muted">No papers match. Upload PDFs, or add papers in the Library.</li>}
        {list.data?.items.map((p) => (
          <li key={p.id}>
            <label className="flex items-start gap-2 text-[13px]">
              <input type="checkbox" className="mt-[3px]" checked={ids.includes(p.id)} onChange={() => toggle(p.id)} />
              <span>
                <span className="font-paper">{p.title}</span> <span className="text-muted">{p.year ?? ""}</span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      {files.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {files.map((f) => (
            <Pill key={f.id} tone="acc">
              PDF · {f.name}
            </Pill>
          ))}
        </div>
      )}
      <span className="text-xs text-muted">
        These become fixed anchors. The builder walks back to the foundations and forward to recent work, and fills the gaps between them.
        Uploaded PDFs are identified first, so the build starts after that.
      </span>
      <ErrorText error={upload.error} />
    </div>
  );
}

export function NewPath() {
  const navigate = useNavigate();
  const av = usePathAvailability();
  const search = useSearch({ from: "/paths/new" });
  const [tab, setTab] = useState<Tab>(search.combine ? "combine" : "topic");
  const [topic, setTopic] = useState(search.topic ?? "");
  const [ids, setIds] = useState<number[]>([]);
  const [files, setFiles] = useState<{ id: number; name: string }[]>([]);
  const [folder, setFolder] = useState("");
  const [watch, setWatch] = useState(false);
  const [depth, setDepth] = useState<Depth>("standard");
  const [branches, setBranches] = useState(true);
  const [months, setMonths] = useState<12 | 24 | 36>(24);
  const [recency, setRecency] = useState<Recency>("balanced");
  const [fromYear, setFromYear] = useState("");
  const [keepFoundations, setKeepFoundations] = useState(true);
  const [shape, setShape] = useState<Shape>("auto");
  const year = parseFromYear(fromYear);
  const [pathId, setPathId] = useState<string | null>(null);

  const combine = useCombine(search.combine);
  const create = useMutation({
    mutationFn: (body: NewPathBody | CombineBody) => ("parent_ids" in body ? onward.combine(body) : paths.create(body)),
    onSuccess: (r) => setPathId(r.id),
  });
  const ready =
    av.data?.ok &&
    !create.isPending &&
    !year.error &&
    (tab === "topic" ? topic.trim() : tab === "papers" ? ids.length + files.length > 0 : tab === "folder" ? folder.trim() : combine.ready);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!ready) return;
    if (tab === "combine") {
      if (combine.body) create.mutate(combine.body);
      return;
    }
    create.mutate({
      kind: tab,
      topic: tab === "topic" ? topic.trim() : "",
      paper_ids: tab === "papers" ? ids : [],
      file_ids: tab === "papers" ? files.map((f) => f.id) : [],
      folder: tab === "folder" ? folder.trim() : "",
      watch,
      depth,
      branches,
      frontier_months: months,
      recency,
      from_year: year.year,
      keep_foundations: keepFoundations,
      shape,
    });
  };

  return (
    <Page title="New learning path" subtitle="Start from a topic, a few papers, a folder, or paths you've read." narrow>
      <Card>
        <form className="flex flex-col gap-4" onSubmit={submit} aria-label="New path">
          <Segmented
            label="Start from"
            value={tab}
            onChange={setTab}
            options={[
              { value: "topic", label: "Topic" },
              { value: "papers", label: "Papers" },
              { value: "folder", label: "Folder" },
              { value: "combine", label: "Combine paths" },
            ]}
          />
          {tab === "combine" && combine.fields}
          {tab === "topic" && (
            <Field label="Topic or question" htmlFor="topic-in" hint="The builder turns this into a topic spec (search query, subtopics, landmark papers) and shows it in the build log.">
              <input id="topic-in" value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="e.g. R-CNN, diffusion models, how do LLMs do in-context learning?" maxLength={500} />
            </Field>
          )}
          {tab === "papers" && <PaperPicker ids={ids} setIds={setIds} files={files} setFiles={setFiles} />}
          {tab === "folder" && (
            <Field label="Folder" htmlFor="folder-in" hint="Its PDFs are copied into your library, identified, and become the anchors (up to 50). Your files are only read.">
              <input id="folder-in" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="~/Papers/detection" />
              <CheckboxField label="Watch this folder for new papers" checked={watch} onChange={setWatch} />
            </Field>
          )}
          {tab !== "combine" && (
          <>
          <DepthField value={depth} onChange={setDepth} />
          <Field label="Shape" hint="Auto reads the topic: one method gets its story (why it came, its flaws, what fixed them); a field gets a map of its families of approaches.">
            <Segmented
              label="Shape"
              value={shape}
              onChange={setShape}
              options={[
                { value: "auto", label: "Auto" },
                { value: "story", label: "Story of a method" },
                { value: "map", label: "Map of a field" },
              ]}
            />
          </Field>
          <Field label="Recency" hint="Which papers to favour. Recent keeps only the older papers you need to follow the new ones.">
            <Segmented
              label="Recency"
              value={recency}
              onChange={setRecency}
              options={[
                { value: "classics", label: "Classics" },
                { value: "balanced", label: "Balanced" },
                { value: "recent", label: "Recent" },
              ]}
            />
          </Field>
          <Toolbar>
            <label className="inline-flex items-center gap-2 text-[13px]" htmlFor="from-year">
              <span className="text-muted">From year</span>
              <input
                id="from-year"
                inputMode="numeric"
                className="w-[5.5rem]"
                value={fromYear}
                onChange={(e) => setFromYear(e.target.value)}
                placeholder="any"
                aria-invalid={!!year.error}
                aria-describedby={year.error ? "from-year-error" : undefined}
              />
            </label>
            <CheckboxField
              label="Keep 1–2 foundations from before"
              checked={keepFoundations}
              onChange={setKeepFoundations}
              disabled={year.year === null}
            />
            {year.error && (
              <span id="from-year-error" role="alert" className="text-[12.5px] text-bad">
                {year.error}
              </span>
            )}
          </Toolbar>
          <Toolbar>
            <CheckboxField label="Include side branches" checked={branches} onChange={setBranches} />
            <span className="text-[12.5px] text-muted">Every path ends with an open-problems stage.</span>
            <label className="inline-flex items-center gap-2 text-[13px]">
              <span className="text-muted">Frontier window</span>
              <select value={months} onChange={(e) => setMonths(Number(e.target.value) as 12 | 24 | 36)} aria-label="Frontier window">
                <option value={12}>last 12 months</option>
                <option value={24}>last 24 months</option>
                <option value={36}>last 36 months</option>
              </select>
            </label>
          </Toolbar>
          </>
          )}
          {av.data && !av.data.ok && (
            <Callout tone="warn" title="The path builder needs an AI model">
              {av.data.reason}{" "}
              <Link to="/preferences/providers" className="text-accent underline">
                Set one up in Preferences
              </Link>
              .
            </Callout>
          )}
          <Toolbar className="justify-between">
            <span className="flex flex-wrap items-center gap-2 text-xs text-muted">
              {av.data?.ok && (
                <>
                  <span>
                    Path builder runs on <b className="text-fg">{av.data.provider}{av.data.model ? ` (${av.data.model})` : ""}</b> ·{" "}
                    <Link to="/preferences/roles" className="text-accent hover:underline">
                      change
                    </Link>
                  </span>
                  {av.data.subscription && <SubscriptionPill />}
                </>
              )}
            </span>
            <Button type="submit" variant="primary" disabled={!ready || Boolean(pathId && create.isSuccess)}>
              {create.isPending ? "Starting…" : "Build path"}
            </Button>
          </Toolbar>
          <ErrorText error={create.error} />
        </form>
      </Card>
      {pathId && <BuildProgress id={pathId} onOpen={() => void navigate({ to: "/paths/$pathId", params: { pathId } })} onAgain={() => (setPathId(null), create.reset())} />}
    </Page>
  );
}

/** The build log under the form while the job runs, then "Review draft path". */
export function BuildProgress({ id, onOpen, onAgain }: { id: string; onOpen: () => void; onAgain?: () => void }) {
  const q = usePath(id);
  const p = q.data;
  if (!p) return null;
  const building = p.status === "queued" || p.status === "building";
  return (
    <StepLog
      steps={p.steps}
      building={building}
      meta={`${building ? "building" : p.status === "failed" ? "failed" : "done"}${p.model ? ` · ${p.model}` : ""}${p.source ? ` · ${p.source === "openalex" ? "OpenAlex" : "Semantic Scholar"}` : ""}`}
      footer={
        p.status === "draft" ? (
          <Toolbar>
            <Button variant="primary" onClick={onOpen}>
              Review draft path
            </Button>
            <RebuildButton id={id} />
            <span className="text-xs text-muted">Nothing is downloaded until you finalise.</span>
          </Toolbar>
        ) : p.status === "failed" ? (
          <RetryRow id={id} error={p.steps.some((x) => x.status === "error") ? null : p.error} onAgain={onAgain} />
        ) : building && p.job_id ? (
          <StopRow jobId={p.job_id} />
        ) : null
      }
    />
  );
}

function StopRow({ jobId }: { jobId: string }) {
  const stop = useMutation({ mutationFn: () => api(`/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" }) });
  return (
    <Toolbar>
      <Button variant="ghost" size="sm" onClick={() => stop.mutate()} disabled={stop.isPending || stop.isSuccess}>
        {stop.isSuccess ? "Stopping…" : "Stop"}
      </Button>
      <span className="text-xs text-muted">Finished steps are kept, so you can pick up later with Retry.</span>
      <ErrorText error={stop.error} />
    </Toolbar>
  );
}

/** Run every step again with the model, the topic analysis included (the same request and options). */
function RebuildButton({ id }: { id: string }) {
  const rebuild = useMutation({ mutationFn: () => paths.retry(id, true) });
  return (
    <>
      <Button onClick={() => rebuild.mutate()} disabled={rebuild.isPending}>
        Rebuild from scratch
      </Button>
      <ErrorText error={rebuild.error} />
    </>
  );
}

export function RetryRow({ id, error, onAgain }: { id: string; error: string | null; onAgain?: () => void }) {
  const retry = useMutation({ mutationFn: () => paths.retry(id) });
  return (
    <div className="flex flex-col gap-2">
      {error && <Callout tone="bad">{error}</Callout>}
      <Toolbar>
        <Button variant="primary" onClick={() => retry.mutate()} disabled={retry.isPending}>
          Retry
        </Button>
        <RebuildButton id={id} />
        <span className="text-xs text-muted">Retry reuses the steps that finished with the model; Rebuild runs every step again.</span>
        {onAgain && (
          <Button variant="ghost" onClick={onAgain}>
            Change the request
          </Button>
        )}
      </Toolbar>
      <ErrorText error={retry.error} />
    </div>
  );
}
