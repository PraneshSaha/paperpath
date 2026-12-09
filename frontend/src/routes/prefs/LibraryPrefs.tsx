import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { CheckboxField, ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { get, put } from "../../lib/api";
import { lib } from "../../lib/library";

interface LibSettings {
  grobid_enabled: boolean;
  grobid_url: string;
}

export function LibraryPrefs() {
  return (
    <div className="flex flex-col gap-3">
      <WatchedFolders />
      <Grobid />
    </div>
  );
}

function WatchedFolders() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const list = useQuery({ queryKey: ["watched"], queryFn: lib.watched });
  const [path, setPath] = useState("");
  const [recursive, setRecursive] = useState(true);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["watched"] });
    void qc.invalidateQueries({ queryKey: ["library"] });
  };
  const add = useMutation({
    mutationFn: () => lib.watch(path.trim(), recursive),
    onSuccess: () => {
      setPath("");
      toast("Watching that folder");
      refresh();
    },
  });
  const remove = useMutation({ mutationFn: (id: string) => lib.unwatch(id), onSuccess: () => (toast("Stopped watching"), refresh()) });
  const scan = useMutation({
    mutationFn: (id: string) => lib.scan(id),
    onSuccess: (r) => (toast(r.added ? `Found ${r.added} new PDF${r.added === 1 ? "" : "s"}` : "Nothing new"), refresh()),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (path.trim()) add.mutate();
  };
  return (
    <Card role="region" aria-labelledby="watch-h">
      <CardHeader title={<h2 id="watch-h">Watched folders</h2>} badges={list.data && <Pill>{list.data.length} watched</Pill>} />
      <p className="text-[13px] text-muted">
        PaperPath reads PDFs in these folders where they are and never moves, renames or edits them. New files are picked up while the app
        runs; deleted ones are marked missing (your notes stay).
      </p>
      <QueryState pending={list.isPending} error={list.error}>
        {list.data && list.data.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Folder</th>
                <th>Papers</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {list.data.map((w) => (
                <tr key={w.id}>
                  <td>
                    <div className="cell-line flex-wrap gap-2 break-all">
                      <span className="font-mono text-[12.5px]">{w.path}</span>
                      {!w.exists && <Pill tone="bad">folder not found</Pill>}
                      {w.recursive && <Pill>subfolders</Pill>}
                    </div>
                  </td>
                  <td>
                    <div className="cell-line">{w.files}</div>
                  </td>
                  <td>
                    <Toolbar end>
                      <Button size="sm" onClick={() => scan.mutate(w.id)} disabled={scan.isPending}>
                        Scan now
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => remove.mutate(w.id)} disabled={remove.isPending}>
                        Stop watching
                      </Button>
                    </Toolbar>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </QueryState>
      <form onSubmit={submit} className="flex flex-col gap-2">
        <Field label="Folder path" htmlFor="watch-path" hint="An absolute path on this machine, e.g. ~/Papers or /Users/you/Documents/papers">
          <Toolbar>
            <input id="watch-path" value={path} onChange={(e) => setPath(e.target.value)} className="min-w-0 flex-1 font-mono text-[13px]" placeholder="~/Papers" />
            <Button type="submit" variant="primary" disabled={!path.trim() || add.isPending}>
              Watch folder
            </Button>
          </Toolbar>
        </Field>
        <CheckboxField label="Include subfolders" checked={recursive} onChange={setRecursive} />
      </form>
      <ErrorText error={add.error || remove.error || scan.error} />
    </Card>
  );
}

function Grobid() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useQuery({ queryKey: ["settings-library"], queryFn: () => get<LibSettings>("/settings/library") });
  const [url, setUrl] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (s: LibSettings) => put<LibSettings>("/settings/library", s),
    onSuccess: (d) => {
      qc.setQueryData(["settings-library"], d);
      setUrl(null);
      toast("Saved");
    },
  });
  if (!q.data) return <QueryState pending={q.isPending} error={q.error}>{null}</QueryState>;
  const s = q.data;
  return (
    <Card role="region" aria-labelledby="grobid-h">
      <CardHeader title={<h2 id="grobid-h">GROBID (optional)</h2>} badges={<Pill tone={s.grobid_enabled ? "acc" : "neutral"}>{s.grobid_enabled ? "on" : "off"}</Pill>} />
      <p className="text-[13px] text-muted">
        If you run a GROBID server (for example with Docker), PaperPath can use it to read reference lists more accurately. Off by default;
        papers parse fine without it. The PDF is sent only to the URL below.
      </p>
      <CheckboxField label="Use GROBID for references" checked={s.grobid_enabled} onChange={(v) => save.mutate({ ...s, grobid_enabled: v })} />
      <Field label="GROBID URL" htmlFor="grobid-url">
        <Toolbar>
          <input id="grobid-url" value={url ?? s.grobid_url} onChange={(e) => setUrl(e.target.value)} className="min-w-0 flex-1 font-mono text-[13px]" />
          <Button onClick={() => url && save.mutate({ ...s, grobid_url: url })} disabled={!url || url === s.grobid_url || save.isPending}>
            Save
          </Button>
        </Toolbar>
      </Field>
      <ErrorText error={save.error} />
    </Card>
  );
}
