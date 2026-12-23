import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useToast } from "../../components/toast";
import { Segmented, TagSwatch } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { ErrorText, Field } from "../../components/ui/field";
import { QuestionMarksToggle } from "../reader/questions";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { reader, type HighlightTag, type ReaderSettings, type ReaderTheme } from "../../lib/library";

export function slugTag(name: string, taken: Set<string>): string {
  const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 20) || "tag";
  const start = /^[a-z]/.test(base) ? base : `t-${base}`;
  let id = start;
  for (let i = 2; taken.has(id); i++) id = `${start}-${i}`;
  return id;
}

export function ReaderPrefs() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useQuery({ queryKey: ["reader-settings"], queryFn: reader.settings });
  const [draft, setDraft] = useState<ReaderSettings | null>(null);
  useEffect(() => {
    if (q.data && !draft) setDraft(q.data);
  }, [q.data, draft]);
  const save = useMutation({
    mutationFn: reader.saveSettings,
    onSuccess: (d, sent) => {
      qc.setQueryData(["reader-settings"], d);
      setDraft(d);
      toast(q.data && sent.embedding_backend !== q.data.embedding_backend && sent.embedding_backend !== "off" ? "Saved: re-indexing your papers" : "Saved");
    },
  });
  if (!draft) return <QueryState pending={q.isPending} error={q.error}>{null}</QueryState>;
  const dirty = JSON.stringify(draft) !== JSON.stringify(q.data);
  const setTag = (i: number, t: Partial<HighlightTag>) => setDraft({ ...draft, tags: draft.tags.map((x, k) => (k === i ? { ...x, ...t } : x)) });
  const addTag = () => {
    const ids = new Set(draft.tags.map((t) => t.id));
    setDraft({ ...draft, tags: [...draft.tags, { id: slugTag("tag", ids), name: "New tag", color: "#f5a65b" }] });
  };
  return (
    <div className="flex flex-col gap-3">
      <Card role="region" aria-labelledby="theme-h">
        <CardHeader title={<h2 id="theme-h">Page theme</h2>} />
        <p className="text-[13px] text-muted">How PDF pages look in the reader. Sepia and dark recolour the page; exports keep the original.</p>
        <Segmented<ReaderTheme>
          label="Reader theme"
          value={draft.theme}
          onChange={(theme) => setDraft({ ...draft, theme })}
          options={[
            { value: "light", label: "Light" },
            { value: "sepia", label: "Sepia" },
            { value: "dark", label: "Dark" },
          ]}
        />
      </Card>
      <Card role="region" aria-labelledby="qmarks-h">
        <CardHeader title={<h2 id="qmarks-h">Question marks</h2>} />
        <p className="text-[13px] text-muted">A passage you noted a question from gets a faint dotted violet mark and a ? chip in the margin. Saved as soon as you change it.</p>
        <QuestionMarksToggle />
      </Card>
      <Card role="region" aria-labelledby="tags-h">
        <CardHeader
          title={<h2 id="tags-h">Highlight tags</h2>}
          badges={<Pill>{draft.tags.length} of 8</Pill>}
          actions={
            <Button size="sm" onClick={addTag} disabled={draft.tags.length >= 8}>
              <Plus size={14} strokeWidth={1.6} /> Add tag
            </Button>
          }
        />
        <p className="text-[13px] text-muted">Keys 1–{draft.tags.length} pick a tag while text is selected. Renaming a tag keeps its highlights.</p>
        <ul className="flex flex-col gap-2" aria-label="Tags">
          {draft.tags.map((t, i) => (
            <li key={t.id}>
              <Toolbar>
                <span className="w-4 text-center text-xs text-muted">{i + 1}</span>
                <TagSwatch color={t.color} size={16} />
                <input aria-label={`Tag ${i + 1} name`} value={t.name} maxLength={24} onChange={(e) => setTag(i, { name: e.target.value })} className="min-w-0 flex-1" />
                <input aria-label={`Tag ${i + 1} colour`} type="color" value={t.color} onChange={(e) => setTag(i, { color: e.target.value })} className="w-12 p-1" />
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Delete tag ${t.name}`}
                  disabled={draft.tags.length <= 1}
                  onClick={() => setDraft({ ...draft, tags: draft.tags.filter((_, k) => k !== i) })}
                >
                  <Trash2 size={14} strokeWidth={1.6} />
                </Button>
              </Toolbar>
            </li>
          ))}
        </ul>
      </Card>
      <Card role="region" aria-labelledby="embed-h">
        <CardHeader title={<h2 id="embed-h">Search index (embeddings)</h2>} />
        <p className="text-[13px] text-muted">
          Paper text is turned into vectors on this machine so later features (Ask, related passages) can find the right paragraphs.
          FastEmbed downloads a ~130 MB model the first time; Ollama uses its <code>all-minilm</code> model. Changing this re-indexes your
          papers in the background.
        </p>
        <Field label="Embedding backend" htmlFor="embed-backend">
          <select id="embed-backend" value={draft.embedding_backend} onChange={(e) => setDraft({ ...draft, embedding_backend: e.target.value as ReaderSettings["embedding_backend"] })} className="self-start">
            <option value="fastembed">FastEmbed (built in, recommended)</option>
            <option value="ollama">Ollama (all-minilm)</option>
            <option value="off">Off</option>
          </select>
        </Field>
      </Card>
      <Toolbar end>
        <Button variant="ghost" disabled={!dirty} onClick={() => setDraft(q.data ?? null)}>
          Discard
        </Button>
        <Button variant="primary" disabled={!dirty || save.isPending || draft.tags.some((t) => !t.name.trim())} onClick={() => save.mutate(draft)}>
          Save
        </Button>
      </Toolbar>
      <ErrorText error={save.error} />
    </div>
  );
}
