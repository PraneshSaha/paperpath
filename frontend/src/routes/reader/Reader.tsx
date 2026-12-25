import { Link, useParams, useSearch } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BoxSelect, CheckCircle2, ChevronDown, ChevronUp, Download, ListTree, Maximize2, MessagesSquare, Minimize2, Minus, NotebookPen, Plus, TextCursor } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { Dots, PaperSteps, PrimarySteps, type StepId } from "../../components/path/PaperSteps";
import { BeforeFinish } from "./steps";
import { nextWords, useSteps } from "../../lib/steps";
import { useToast } from "../../components/toast";
import { EmptyState, Kbd } from "../../components/ui/bits";
import { Button } from "../../components/ui/button";
import { Callout } from "../../components/ui/callout";
import { ErrorText } from "../../components/ui/field";
import { anchorOf, type Anchor } from "../../components/ui/popover";
import { QueryState } from "../../components/ui/state";
import { lib, reader, type Annotation, type BibEntry, type CitationHit, type HighlightTag, type Rect, type ReaderBoot, type ReaderTheme } from "../../lib/library";
import { review, useNodeQuiz } from "../../lib/learn";
import { blobToBase64, qa, type AskAnchor } from "../../lib/qa";
import { useFocusMode } from "../../lib/focusMode";
import { useSSE } from "../../lib/sse";
import { cn } from "../../lib/utils";
import { blockReason, ExplainPopover, startAsk, useAvailability } from "./ask";
import { AnnotationCard, CitationCard, SelectionMenu } from "./cards";
import { PassageCard, QuestionForm, useQuestionSaved } from "./questions";
import { ReadingFor } from "./ReadingFor";
import { contains, mergeRects, rectsOverlap, shouldBeat, toCssBox, toPdfRect, union, type Box } from "./geometry";
import { AboveLayer, BelowLayer } from "./overlays";
import { Panel } from "./Panel";
import { useReader, type PanelTab } from "./store";
import { Menu, MenuItem } from "../../components/ui/menu";
import { PrimaryControl } from "../../components/path/Primary";
import { bank, passes, usePaperPasses, type QuestionGroup } from "../../lib/passes";
import { scrollToPdf, usePdfViewer, type PageInfo } from "./usePdfViewer";

const ICON = { size: 15, strokeWidth: 1.6 } as const;

export function Reader() {
  const { paperId } = useParams({ from: "/read/$paperId" });
  const id = Number(paperId);
  const qc = useQueryClient();
  const boot = useQuery({ queryKey: ["reader", id], queryFn: () => reader.boot(id) });
  // a pass review left open in the Passes tab belongs to its paper: opening another paper drops it (before paint)
  useLayoutEffect(() => useReader.getState().enterPaper(id), [id]);
  // re-check while the paper is still being processed
  useSSE(() => void qc.invalidateQueries({ queryKey: ["reader", id] }), ["library.changed"]);
  return (
    <QueryState pending={boot.isPending} error={boot.error}>
      {boot.data && <ReaderBody key={boot.data.file?.id ?? "none"} boot={boot.data} />}
    </QueryState>
  );
}

function ReaderBody({ boot }: { boot: ReaderBoot }) {
  const f = boot.file;
  const { node: nodeParam, item: readFor } = useSearch({ from: "/read/$paperId" });
  const qc = useQueryClient();
  const upl = useRef<HTMLInputElement>(null);
  const uploadPdf = useMutation({ mutationFn: (file: File) => lib.uploadFor(boot.paper.id, file), onSuccess: () => void qc.invalidateQueries() });
  // read for a question (Find answers' Read now, M12): the Questions tab opens with it pinned
  useEffect(() => {
    if (readFor) useReader.getState().setPanel("questions");
  }, [readFor]);
  const fetchPdf = useMutation({ mutationFn: () => lib.fetch({ paper_id: boot.paper.id }), onSuccess: () => void qc.invalidateQueries() });
  if (!f || !f.exists)
    return (
      <div className="wrap">
        <BackLink node={boot.nodes.find((n) => n.id === nodeParam) ?? boot.nodes[0]} />
        <h1 className="font-paper">{boot.paper.title}</h1>
        {readFor && <ReadingFor itemId={readFor} paperId={boot.paper.id} paperTitle={boot.paper.title} />}
        <EmptyState
          title={f ? "The PDF file is missing" : readFor ? "No PDF found for this paper" : "No PDF for this paper yet"}
          actions={
            !f && (
              <>
                <Button variant={readFor ? "default" : "primary"} onClick={() => fetchPdf.mutate()} disabled={fetchPdf.isPending} data-testid="get-pdf">
                  {readFor ? "Try downloading" : "Get the PDF"}
                </Button>
                <Button variant={readFor ? "primary" : "default"} onClick={() => upl.current?.click()} disabled={uploadPdf.isPending} data-testid="upload-pdf">
                  Upload PDF
                </Button>
                <input ref={upl} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => e.target.files?.[0] && uploadPdf.mutate(e.target.files[0])} />
                {boot.paper.doi && (
                  <Button variant="ghost" asChild>
                    <a href={`https://doi.org/${boot.paper.doi}`} target="_blank" rel="noreferrer">
                      Open the DOI page
                    </a>
                  </Button>
                )}
              </>
            )
          }
        >
          {f
            ? "The file was moved or deleted. Put it back (or add it again from the Library) and your highlights will return."
            : readFor
              ? "No open-access copy is known. If you have the PDF (from your library or the publisher), upload it; you can still record an answer from the abstract."
              : "PaperPath only has this paper's details. Download an open-access copy, or upload one."}
        </EmptyState>
        <ErrorText error={fetchPdf.error ?? uploadPdf.error} />
      </div>
    );
  return <Viewer boot={boot} fileId={f.id} />;
}

function BackLink({ node }: { node?: ReaderBoot["nodes"][number] }) {
  return (
    <Button variant="ghost" size="sm" asChild className="self-start">
      {node ? (
        <Link to="/paths/$pathId" params={{ pathId: node.path_id }} title={node.path_title}>
          <ArrowLeft {...ICON} /> Path
        </Link>
      ) : (
        <Link to="/library">
          <ArrowLeft {...ICON} /> Library
        </Link>
      )}
    </Button>
  );
}

/** The primary control for the path the paper is read for (M7 §7.1). */
function ReaderPrimary({ pathId, paperId }: { pathId: string; paperId: number }) {
  const q = usePaperPasses(paperId, pathId);
  if (!q.data?.path) return null;
  return <PrimaryControl pathId={pathId} paperId={paperId} state={q.data.path.state} />;
}

/** The reader's quiz button for a paper on a path: its label follows the quiz's state. */
function QuizButton({ node }: { node: ReaderBoot["nodes"][number] }) {
  const q = useNodeQuiz(node.id);
  const st = q.data?.status;
  if (node.status === "locked") return null;
  const label = st === "ready" ? "Take the quiz" : st === "generating" ? "Quiz being written…" : st === "submitted" ? `Quiz · ${Math.round((q.data?.score ?? 0) * 100)}%` : st === "failed" ? "Quiz (retry)" : "Quiz";
  return (
    <Button size="sm" variant={st === "ready" ? "primary" : "default"} asChild>
      <Link to="/paths/$pathId/papers/$nodeId/quiz" params={{ pathId: node.path_id, nodeId: node.id }} data-testid="reader-quiz">
        {label}
      </Link>
    </Button>
  );
}

interface Pending {
  page0: number;
  rects: Rect[];
  anchor: Anchor;
  text: string;
}

function Viewer({ boot, fileId }: { boot: ReaderBoot; fileId: number }) {
  const paperId = boot.paper.id;
  const search = useSearch({ from: "/read/$paperId" });
  const node = boot.nodes.find((n) => n.id === search.node) ?? boot.nodes[0];
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const container = useRef<HTMLDivElement>(null);
  const { tool, tag, theme, setTool, setTag, setTheme, togglePanel, openThread } = useReader();
  const focus = useFocusMode();
  // focus starts with the side panel closed (N and T still open it) and gives it back afterwards
  const panelBefore = useRef<PanelTab | null>(null);
  useEffect(() => {
    if (focus.on) {
      panelBefore.current = useReader.getState().panel;
      useReader.getState().setPanel(null);
    } else if (panelBefore.current) {
      useReader.getState().setPanel(panelBefore.current);
      panelBefore.current = null;
    }
  }, [focus.on]);
  const url = useMemo(() => reader.pdfUrl(fileId), [fileId]);
  const { pdf, error, pages, page, scale } = usePdfViewer(container, url, search.page ?? (boot.progress?.last_page ?? 0) + 1);
  // a link to a page of the paper that's already open (quiz feedback, review cards) jumps there
  useEffect(() => {
    if (pdf && search.page && search.page <= pdf.doc.numPages) pdf.viewer.currentPageNumber = search.page;
  }, [pdf, search.page]);
  const pageCount = pdf?.doc.numPages ?? boot.file?.page_count ?? 0;
  const parsing = boot.file?.parse_status === "queued" || boot.file?.parse_status === "parsing";
  const noText = boot.file?.parse_status === "no_text";

  // settings from the server: tags and theme
  const settings = useQuery({ queryKey: ["reader-settings"], queryFn: reader.settings, initialData: undefined });
  const tags: HighlightTag[] = settings.data?.tags ?? boot.tags;
  useEffect(() => {
    setTheme(settings.data?.theme ?? boot.theme);
    if (!tags.some((t) => t.id === useReader.getState().tag)) setTag(tags[0]?.id ?? "key");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settings.data, boot.theme]);

  // the toolbar's theme is the same preference as Preferences → Reader, so it sticks
  const saveTheme = (t: ReaderTheme) => {
    setTheme(t);
    if (settings.data) {
      const next = { ...settings.data, theme: t };
      qc.setQueryData(["reader-settings"], next);
      void reader.saveSettings(next).catch(() => toast("Couldn't save the theme"));
    }
  };

  const annsQ = useQuery({ queryKey: ["annotations", paperId], queryFn: () => reader.annotations(paperId) });
  const anns = useMemo(() => annsQ.data ?? [], [annsQ.data]);
  const refreshAnns = useCallback(() => void qc.invalidateQueries({ queryKey: ["annotations", paperId] }), [qc, paperId]);
  useSSE((e) => e.paper_id === paperId && refreshAnns(), ["annotations.changed"]);
  const sections = useQuery({ queryKey: ["sections", paperId, boot.file?.parse_status], queryFn: () => reader.sections(paperId) });
  const cites = useQuery({ queryKey: ["citations", fileId, boot.file?.parse_status], queryFn: () => reader.citations(fileId), enabled: !parsing });
  const entryById = useMemo(() => new Map((cites.data?.entries ?? []).map((e) => [e.id, e])), [cites.data]);

  // ---- Ask (M2) ----
  const av = useAvailability();
  const aiReason = blockReason(av.data);
  const visionReason = aiReason ?? (av.data && !av.data.vision ? `${av.data.model ?? "This model"} can't read images. Pick a model with vision in Preferences to ask about figures.` : undefined);
  const threadsQ = useQuery({ queryKey: ["threads", paperId], queryFn: () => qa.threads(paperId) });
  const threadByAnn = useMemo(() => new Map((threadsQ.data ?? []).filter((t) => t.annotation_id).map((t) => [t.annotation_id!, t.id])), [threadsQ.data]);
  const threadTitles = useMemo(() => new Map((threadsQ.data ?? []).filter((t) => t.annotation_id).map((t) => [t.annotation_id!, t.title])), [threadsQ.data]);
  const [explain, setExplain] = useState<{ runId: string; anchor: Anchor } | null>(null);

  // ---- question marks (M13) ----
  const marksOn = settings.data?.question_marks ?? true;
  const pinsQ = useQuery({ queryKey: ["bank", "pins", paperId], queryFn: () => bank.pins(paperId) });
  const pinGroups = useMemo(() => pinsQ.data ?? [], [pinsQ.data]);
  const refreshPins = useCallback(() => void qc.invalidateQueries({ queryKey: ["bank", "pins", paperId] }), [qc, paperId]);
  useSSE((e) => (e.paper_id === undefined || e.paper_id === paperId) && refreshPins(), ["annotations.changed", "journal.changed"]);
  const groupsByPage = useMemo(() => {
    const m = new Map<number, QuestionGroup[]>();
    for (const g of pinGroups) m.set(g.page0, [...(m.get(g.page0) ?? []), g]);
    return m;
  }, [pinGroups]);
  // older reader questions get a mark where their quote is found once (each file version is searched once)
  const placed = useRef<string | null>(null);
  useEffect(() => {
    const key = `${paperId}:${boot.file?.sha256}`;
    if (boot.file?.parse_status !== "parsed" || placed.current === key) return;
    placed.current = key;
    void bank
      .placePins(paperId)
      .then((r) => r.placed > 0 && void qc.invalidateQueries({ queryKey: ["bank"] }))
      .catch(() => undefined);
  }, [paperId, boot.file?.parse_status, boot.file?.sha256, qc]);
  const [passage, setPassage] = useState<{ groupId: string; anchor: Anchor; adding?: boolean } | null>(null);
  const passageGroup = passage ? pinGroups.find((g) => g.group_id === passage.groupId) : undefined;
  const [qflash, setQflash] = useState<{ page0: number; rects: number[][]; n: number } | null>(null);
  const showPin = useReader((s) => s.showPin);
  useEffect(() => {
    if (!showPin || !pdf) return;
    const g = pinGroups.find((x) => x.items.some((i) => i.id === showPin.itemId));
    if (!g) return;
    scrollToPdf(pdf.viewer, g.page0, g.rects[0]);
    setQflash({ page0: g.page0, rects: g.rects, n: showPin.n });
    // on a phone the panel covers the page: get it out of the way
    if (window.innerWidth <= 900) useReader.getState().setPanel(null);
    const t = setTimeout(() => setQflash((f) => (f?.n === showPin.n ? null : f)), 1700);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showPin]);

  const byPage = useMemo(() => {
    const m = new Map<number, Annotation[]>();
    for (const a of anns) if (!a.is_orphaned) m.set(a.page, [...(m.get(a.page) ?? []), a]);
    return m;
  }, [anns]);

  // ---- popovers ----
  const [pending, setPending] = useState<Pending | null>(null);
  const [composing, setComposing] = useState(false); // Ask in thread: your question first (optional)
  const [questioning, setQuestioning] = useState(false); // Note a question about the selection
  useEffect(() => (setComposing(false), setQuestioning(false)), [pending]);
  const questionSaved = useQuestionSaved();
  const [openAnn, setOpenAnn] = useState<{ id: string; anchor: Anchor; edit?: boolean } | null>(null);
  const [cite, setCite] = useState<{ hit: CitationHit; anchor: Anchor; keyboard: boolean } | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const citeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const insideCard = useRef(false);

  const create = useMutation({
    mutationFn: (body: Parameters<typeof reader.create>[1]) => reader.create(fileId, body),
    onSuccess: (a) => {
      qc.setQueryData<Annotation[]>(["annotations", paperId], (old) => [...(old ?? []), a]);
      refreshAnns();
    },
  });

  const highlight = (t: HighlightTag, note = false, toReview = false) => {
    if (!pending) return;
    const p = pending;
    setTag(t.id);
    create.mutate(
      { kind: note ? "note" : "highlight", page: p.page0, rects: p.rects, tag: t.id, color: t.color },
      {
        onSuccess: (a) => {
          window.getSelection()?.removeAllRanges();
          setPending(null);
          if (note) setOpenAnn({ id: a.id, anchor: p.anchor, edit: true });
          if (toReview)
            void review
              .add(a.id)
              .then(() => toast("Highlighted and added to review"))
              .catch((e: unknown) => toast(e instanceof Error ? e.message : "Couldn't add it to review"));
        },
      },
    );
  };

  const ask = async (mode: "popover" | "thread", anchor: AskAnchor, at: Anchor, opts: { question?: string; quote?: string } = {}) => {
    try {
      const r = await startAsk({ paper_id: paperId, mode, anchor, question: opts.question });
      if (mode === "popover") setExplain({ runId: r.run_id, anchor: at });
      else if (r.thread_id) {
        openThread(r.thread_id, { runId: r.run_id, question: opts.question, quote: opts.quote });
        refreshAnns();
        void qc.invalidateQueries({ queryKey: ["threads", paperId] });
      }
      return true;
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't ask that");
      return false;
    }
  };
  const askSelection = async (mode: "popover" | "thread", question?: string) => {
    if (!pending || aiReason) return;
    const p = pending;
    setPending(null);
    window.getSelection()?.removeAllRanges();
    await ask(mode, { page: p.page0, rects: p.rects }, p.anchor, { quote: p.text, question: question || undefined });
  };
  const askArea = async (a: Annotation, mode: "popover" | "thread", at: Anchor, question?: string) => {
    try {
      const res = await fetch(reader.imageUrl(fileId, a.id, a.updated_at));
      if (!res.ok) throw new Error("Couldn't load the area's image");
      const b64 = await blobToBase64(await res.blob());
      setOpenAnn(null);
      await ask(mode, { page: a.page, rects: a.rects, image_png_b64: b64 }, at, { quote: "the selected area", question: question || undefined });
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't ask about that area");
    }
  };
  const askRelates = (e: BibEntry) => {
    if (!cite) return;
    const h = cite.hit;
    const page = Number(Object.entries(cites.data?.hits ?? {}).find(([, hs]) => hs.includes(h))?.[0] ?? e.page);
    const ref = e.title_guess || e.raw.slice(0, 200);
    const question = `How does this paper relate to the reference ${e.marker ? `[${e.marker}] ` : ""}“${ref}”?`;
    setCite(null);
    void ask("thread", { page, rects: [h.rect] }, cite.anchor, { question });
  };

  // ---- selection → pending ----
  const readSelection = useCallback(() => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    const startEl = (range.startContainer instanceof Element ? range.startContainer : range.startContainer.parentElement)?.closest<HTMLElement>(".page");
    if (!startEl || !container.current?.contains(startEl)) return null;
    const n = Number(startEl.dataset.pageNumber);
    const info = pages[n];
    if (!info) return null;
    const pr = startEl.getBoundingClientRect();
    const client = [...range.getClientRects()].filter((r) => contains({ left: pr.left, top: pr.top, right: pr.right, bottom: pr.bottom }, r.left + r.width / 2, r.top + r.height / 2));
    const rel = client.map((r) => ({ left: r.left - pr.left, top: r.top - pr.top, right: r.right - pr.left, bottom: r.bottom - pr.top }));
    const lines = mergeRects(rel, Math.min(pr.width, pr.height) * 0.08).slice(0, 200);
    if (!lines.length) return null;
    const u = union(client.map((r) => ({ left: r.left, top: r.top, right: r.right, bottom: r.bottom })))!;
    return { page0: n - 1, rects: lines.map((b) => toPdfRect(info.vp, b)) as Rect[], anchor: u, text: sel.toString() };
  }, [pages]);

  const onPointerUp = (e: React.PointerEvent) => {
    if (tool !== "select" || (e.target as HTMLElement).closest(".pp-cite,.pp-margin,.pp-thread,.pp-qchip,.annotationLayer a")) return;
    const x = e.clientX;
    const y = e.clientY;
    setTimeout(() => {
      const p = readSelection();
      if (p) {
        if (parsing) {
          toast("Highlights work once this paper has been processed");
          return;
        }
        setPending(p);
        setOpenAnn(null);
        setPassage(null);
        return;
      }
      // a plain click: did it land on a highlight?
      const pageEl = document.elementsFromPoint(x, y).find((el) => el.classList.contains("page")) as HTMLElement | undefined;
      if (!pageEl) return;
      const info = pages[Number(pageEl.dataset.pageNumber)];
      if (!info) return;
      const pr = pageEl.getBoundingClientRect();
      const hit = (byPage.get(info.n - 1) ?? []).find((a) => a.kind !== "thread" && a.rects.some((r) => contains(toCssBox(info.vp, r), x - pr.left, y - pr.top, 1)));
      if (hit) {
        const b = toCssBox(info.vp, hit.rects[0]);
        setOpenAnn({ id: hit.id, anchor: { left: pr.left + b.left, top: pr.top + b.top, right: pr.left + b.right, bottom: pr.top + b.bottom } });
      }
    }, 0);
  };

  // ---- area tool ----
  const onArea = async (info: PageInfo, box: Box) => {
    if (!pdf) return;
    const rect = toPdfRect(info.vp, box);
    const t = tags.find((x) => x.id === tag) ?? tags[0];
    try {
      const a = await create.mutateAsync({ kind: "area", page: info.n - 1, rects: [rect], tag: t.id, color: t.color });
      const blob = await cropArea(pdf.doc, info.n, rect);
      if (blob) await reader.putImage(fileId, a.id, blob);
      refreshAnns();
      setTool("select");
      const pr = info.div.getBoundingClientRect();
      setOpenAnn({ id: a.id, anchor: { left: pr.left + box.left, top: pr.top + box.top, right: pr.left + box.right, bottom: pr.top + box.bottom } });
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't save that area");
    }
  };

  // ---- citations ----
  const showCite = (h: CitationHit, el: HTMLElement, keyboard: boolean) => {
    if (citeTimer.current) clearTimeout(citeTimer.current);
    const go = () => setCite({ hit: h, anchor: anchorOf(el), keyboard });
    if (keyboard) go();
    else citeTimer.current = setTimeout(go, 250);
  };
  const leaveCite = () => {
    if (citeTimer.current) clearTimeout(citeTimer.current);
    citeTimer.current = setTimeout(() => !insideCard.current && setCite((c) => (c?.keyboard ? c : null)), 300);
  };
  const goToEntry = (eid: string) => {
    const e = entryById.get(eid);
    if (e && pdf) scrollToPdf(pdf.viewer, e.page, e.rects[0]);
    setCite(null);
  };

  const jump = (a: Annotation) => {
    if (!pdf) return;
    scrollToPdf(pdf.viewer, a.page, a.rects[0]);
    setFlash(a.id);
    setTimeout(() => setFlash((f) => (f === a.id ? null : f)), 1600);
  };

  // ---- find ----
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<{ current: number; total: number } | null>(null);
  const findInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!pdf) return;
    const on = (e: { matchesCount: { current: number; total: number } }) => setMatches(e.matchesCount);
    pdf.bus.on("updatefindmatchescount", on);
    pdf.bus.on("updatefindcontrolstate", on);
    return () => {
      pdf.bus.off("updatefindmatchescount", on);
      pdf.bus.off("updatefindcontrolstate", on);
    };
  }, [pdf]);
  const find = (type: "" | "again", previous = false) => {
    if (!pdf || !query.trim()) return;
    pdf.bus.dispatch("find", { source: null, type, query, caseSensitive: false, entireWord: false, highlightAll: true, findPrevious: previous, matchDiacritics: false });
  };

  // ---- keyboard ----
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      // in focus, Esc closes the side panel first, even from its composer (a popover's own Esc stops here)
      if (e.key === "Escape" && focus.on && useReader.getState().panel && tool !== "area") {
        e.preventDefault();
        useReader.getState().setPanel(null);
        if (t.closest("aside")) t.blur(); // the cursor was in the closed panel; keys go back to the reader
        return;
      }
      if (t.closest("input, textarea, select, [contenteditable]")) return;
      if (e.metaKey || e.ctrlKey || e.altKey) {
        if ((e.key === "f" || e.key === "F") && (e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          findInput.current?.focus();
        }
        return;
      }
      const v = pdf?.viewer;
      const digit = Number(e.key);
      if (pending && digit >= 1 && digit <= tags.length) return highlight(tags[digit - 1]);
      switch (e.key) {
        case "h":
          if (pending) highlight(tags.find((x) => x.id === tag) ?? tags[0]);
          break;
        case "n":
          if (pending) highlight(tags.find((x) => x.id === tag) ?? tags[0], true);
          else togglePanel("notes");
          break;
        case "e":
          if (pending) void askSelection("popover");
          break;
        case "t":
          if (pending && !aiReason) setComposing(true);
          else togglePanel("threads");
          break;
        case "q":
          if (pending) setQuestioning(true);
          break;
        case "Q":
          togglePanel("questions");
          break;
        case "/":
          e.preventDefault();
          findInput.current?.focus();
          break;
        case "j":
          if (v) v.nextPage();
          break;
        case "k":
          if (v) v.previousPage();
          break;
        case "a":
          setTool(tool === "area" ? "select" : "area");
          break;
        case "+":
        case "=":
          if (v) v.increaseScale();
          break;
        case "-":
          if (v) v.decreaseScale();
          break;
        case "f":
          focus.toggle();
          break;
        case "Escape":
          if (tool === "area") setTool("select");
          else if (focus.on) focus.exit();
          break;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // ---- a primary paper's steps (M10a): passes → quiz → implementation → finish ----
  const stepsQ = useSteps(paperId, node?.path_id);
  const st = stepsQ.data;
  const primary = Boolean(st?.primary);
  const [beforeFinish, setBeforeFinish] = useState<Anchor | null>(null);
  const toldEnd = useRef(false);
  // reading to the end of a primary paper doesn't finish it: say what's next, once per visit
  const atEnd = (r: { next_step?: string | null }) => {
    if (!r.next_step || toldEnd.current) return;
    toldEnd.current = true;
    const s = stepsQ.data;
    toast(`You've read to the end · next: ${s ? nextWords(s) : r.next_step}`);
  };
  // a primary paper opens with its passes in view (once per visit; not in focus)
  const openedPasses = useRef<number | null>(null);
  useEffect(() => {
    if (!primary || openedPasses.current === paperId || useFocusMode.getState().on) return;
    openedPasses.current = paperId;
    useReader.getState().setPanel("passes");
  }, [primary, paperId]);
  const showCard = (card: string) => {
    useReader.getState().setPanel("passes");
    setTimeout(() => document.querySelector(`[data-card="${card}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" }), 80);
  };
  const onStep = (step: StepId, el: HTMLElement) => {
    if (!st) return;
    if (step === "finish") {
      if (st.finished) showCard("finish");
      else if (st.can_finish) markFinished.mutate(true);
      else setBeforeFinish(anchorOf(el));
      return;
    }
    showCard(step === "passes" ? "passes" : step);
  };

  // ---- reading progress: heartbeat every 15 s while visible, focused and recently active ----
  const lastInput = useRef(Date.now());
  const pageRef = useRef(page);
  pageRef.current = page;
  useEffect(() => {
    const mark = () => (lastInput.current = Date.now());
    const el = container.current;
    window.addEventListener("pointerdown", mark);
    window.addEventListener("keydown", mark);
    window.addEventListener("wheel", mark, { passive: true });
    el?.addEventListener("scroll", mark, { passive: true });
    const beat = setInterval(() => {
      const ok = shouldBeat({ visible: document.visibilityState === "visible", focused: document.hasFocus(), lastInput: lastInput.current, now: Date.now() });
      if (ok) void reader.progress(paperId, { page: pageRef.current - 1, active_s: 15 }).then(atEnd, () => undefined);
    }, 15_000);
    return () => {
      clearInterval(beat);
      window.removeEventListener("pointerdown", mark);
      window.removeEventListener("keydown", mark);
      window.removeEventListener("wheel", mark);
      el?.removeEventListener("scroll", mark);
    };
  }, [paperId]);
  // record the page soon after it changes (no active time), so pages you flip through count as seen
  useEffect(() => {
    if (!pdf) return;
    const t = setTimeout(() => {
      if (document.visibilityState === "visible") void reader.progress(paperId, { page: page - 1 }).then(atEnd, () => undefined);
    }, 1500);
    return () => clearTimeout(t);
  }, [page, pdf, paperId]);

  const [finished, setFinished] = useState(Boolean(boot.progress?.finished));
  const markFinished = useMutation({
    mutationFn: (v: boolean) => reader.progress(paperId, { page: page - 1, finished: v }),
    onSuccess: (r) => {
      setFinished(r.finished);
      toast(r.finished ? "Marked as finished" : "Marked as not finished");
      void qc.invalidateQueries({ queryKey: ["library"] });
      void qc.invalidateQueries({ queryKey: ["steps", paperId] });
    },
    onError: (e) => toast(e instanceof Error ? e.message : "Couldn't mark it finished"),
  });

  const [exported, setExported] = useState<string | null>(null);
  const notes = useMutation({ mutationFn: () => passes.saveNotes(paperId), onSuccess: (name) => toast(`Saved ${name}`), onError: (e) => toast(e.message) });
  const exportPdf = useMutation({
    mutationFn: () => reader.exportPdf(fileId),
    onSuccess: (r) => {
      setExported(r.name);
      toast(`Exported ${r.count} annotation${r.count === 1 ? "" : "s"}`);
    },
  });

  const openAnnotation = openAnn && anns.find((a) => a.id === openAnn.id);
  // the selection overlaps a passage that already has questions (same-line rule as the server's grouping)
  const hereGroup = pending && marksOn ? (groupsByPage.get(pending.page0) ?? []).find((g) => rectsOverlap(g.rects, pending.rects)) : undefined;
  const noteCount = anns.filter((a) => a.kind !== "thread").length;
  // leaving the reader ends focus (the rest of the app needs its sidebar back)
  useEffect(() => () => useFocusMode.getState().exit(), []);
  const citeEntries = cite ? cite.hit.entries.map((e) => entryById.get(e)).filter((x): x is NonNullable<typeof x> => Boolean(x)) : [];

  return (
    <div className="absolute inset-0 flex flex-col" data-focus={focus.on || undefined}>
      <header className={cn("flex flex-col gap-1.5 border-b border-line bg-surface px-3 py-2", focus.on && "!hidden")}>
        <div className="flex flex-wrap items-center gap-2">
          <BackLink node={node} />
        <h1 className="min-w-[12rem] flex-1 truncate font-paper text-[16px]" title={boot.paper.title}>
          {boot.paper.title}
        </h1>
        {st?.primary ? (
          <PrimarySteps s={st} at="read" onStep={onStep} />
        ) : (
          <>
            {node && <QuizButton node={node} />}
            <Button size="sm" variant="ghost" onClick={() => markFinished.mutate(!finished)} aria-pressed={finished} title="Mark finished">
              <CheckCircle2 {...ICON} className={finished ? "text-good" : undefined} /> {finished ? "Finished" : "Mark finished"}
            </Button>
          </>
        )}
        {node && <ReaderPrimary pathId={node.path_id} paperId={paperId} />}
        {exported ? (
          <Button size="sm" asChild>
            <a href={reader.exportedUrl(fileId)} download={exported}>
              <Download {...ICON} /> Download
            </a>
          </Button>
        ) : (
          <Menu label="Export" trigger={<><Download {...ICON} /> Export</>} width={260} buttonProps={{ size: "sm", "data-testid": "export-menu" } as never}>
            {(close) => (
              <>
                <MenuItem disabled={exportPdf.isPending || !anns.length} onSelect={() => (close(), exportPdf.mutate())}>
                  Annotated PDF
                </MenuItem>
                <MenuItem onSelect={() => (close(), notes.mutate())}>Notes &amp; passes (Markdown)</MenuItem>
              </>
            )}
          </Menu>
        )}
        <Button size="sm" variant="ghost" aria-label="Outline" onClick={() => togglePanel("outline")}>
          <ListTree {...ICON} />
        </Button>
        <Button size="sm" variant="ghost" aria-label="Threads" onClick={() => togglePanel("threads")}>
          <MessagesSquare {...ICON} /> {(threadsQ.data?.length ?? 0) > 0 && <span className="text-xs">{threadsQ.data?.length}</span>}
        </Button>
        <Button size="sm" variant="ghost" aria-label="Notes" onClick={() => togglePanel("notes")}>
          <NotebookPen {...ICON} /> {noteCount > 0 && <span className="text-xs">{noteCount}</span>}
        </Button>
        <Button size="sm" variant="ghost" aria-label="Passes" title="The five passes" onClick={() => togglePanel("passes")} data-testid="passes-button">
          <Dots strip={st?.passes.strip ?? ["open", "open", "open", "open", "open"]} /> Passes
        </Button>
        <Button size="sm" variant="ghost" onClick={focus.enter} title="Focus: full screen, only the paper (F; Esc to leave)">
          <Maximize2 {...ICON} /> Focus
        </Button>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
        <div className="flex items-center gap-1" role="group" aria-label="Pages">
          <Button size="sm" variant="ghost" aria-label="Previous page" onClick={() => pdf?.viewer.previousPage()} disabled={page <= 1}>
            <ChevronUp {...ICON} />
          </Button>
          <PageInput page={page} count={pageCount} onGo={(n) => pdf && (pdf.viewer.currentPageNumber = n)} />
          <Button size="sm" variant="ghost" aria-label="Next page" onClick={() => pdf?.viewer.nextPage()} disabled={page >= pageCount}>
            <ChevronDown {...ICON} />
          </Button>
        </div>
        <div className="flex items-center gap-1" role="group" aria-label="Zoom">
          <Button size="sm" variant="ghost" aria-label="Zoom out" onClick={() => pdf?.viewer.decreaseScale()}>
            <Minus {...ICON} />
          </Button>
          <span className="w-11 text-center text-xs text-muted tabular-nums">{Math.round(scale * 100)}%</span>
          <Button size="sm" variant="ghost" aria-label="Zoom in" onClick={() => pdf?.viewer.increaseScale()}>
            <Plus {...ICON} />
          </Button>
          <Button size="sm" variant="ghost" onClick={() => pdf && (pdf.viewer.currentScaleValue = "page-width")}>
            Fit width
          </Button>
        </div>
        <div className="flex items-center gap-1">
          <input
            ref={findInput}
            aria-label="Find in paper"
            placeholder="Find  /"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setMatches(null);
            }}
            onKeyDown={(e: ReactKeyboardEvent<HTMLInputElement>) => {
              if (e.key === "Enter") find(matches && query ? "again" : "", e.shiftKey);
              if (e.key === "Escape") (e.target as HTMLInputElement).blur();
            }}
            className="!h-[var(--h-control-sm)] w-40 text-[13px]"
          />
          {matches && query && <span className="text-xs text-muted tabular-nums">{matches.total ? `${matches.current}/${matches.total}` : "no matches"}</span>}
        </div>
        <div className="flex items-center gap-1" role="group" aria-label="Tool">
          <Button size="sm" variant={tool === "select" ? "default" : "ghost"} aria-pressed={tool === "select"} onClick={() => setTool("select")} title="Select text">
            <TextCursor {...ICON} />
          </Button>
          <Button size="sm" variant={tool === "area" ? "primary" : "ghost"} aria-pressed={tool === "area"} onClick={() => setTool(tool === "area" ? "select" : "area")} title="Area tool (A)">
            <BoxSelect {...ICON} /> Area
          </Button>
        </div>
        <select aria-label="Page theme" value={theme} onChange={(e) => saveTheme(e.target.value as ReaderTheme)} className="!h-[var(--h-control-sm)] text-[13px]">
          <option value="light">Light</option>
          <option value="sepia">Sepia</option>
          <option value="dark">Dark</option>
        </select>
        {node && !primary && (
          <div className="ml-auto max-[760px]:ml-0">
            <PaperSteps pathId={node.path_id} nodeId={node.id} paperId={paperId} at="read" readDone={finished} quizDone={["done", "needs_review"].includes(node.status)} />
          </div>
        )}
        </div>
      </header>
      {!focus.on && (parsing || noText || error || exportPdf.error) && (
        <div className="flex flex-col gap-2 border-b border-line bg-bg px-3 py-2">
          {parsing && <Callout>Still reading this paper. You can read now; highlights and citation cards turn on when processing finishes.</Callout>}
          {noText && <Callout tone="warn">This PDF has no text layer (probably a scan), so text highlights aren't possible. The area tool still works.</Callout>}
          {error ? <ErrorText error={new Error("Couldn't open the PDF. Try reloading; if it persists, re-add the paper from the Library.")} /> : null}
          <ErrorText error={exportPdf.error} />
        </div>
      )}
      <div className="relative flex min-h-0 flex-1">
        <div className="relative min-w-0 flex-1">
          {/* in the paper's own corner: never over the side panel and its close button */}
          {focus.on && <FocusBar page={page} count={pageCount} onExit={focus.exit} />}
          <div
            ref={container}
            data-reader-theme={theme}
            data-tool={tool}
            className="reader-pages absolute inset-0 overflow-auto"
            onPointerUp={onPointerUp}
            aria-label="Paper pages"
          >
            <div className="pdfViewer" />
          </div>
        </div>
        <Panel
          paperId={paperId}
          anns={anns}
          tags={tags}
          sections={sections.data ?? []}
          fileId={fileId}
          page={page}
          pathId={node?.path_id ?? null}
          onJump={jump}
          onJumpPage={(p) => pdf && scrollToPdf(pdf.viewer, p)}
          onChanged={refreshAnns}
        />
      </div>
      {Object.values(pages).map((info) => (
        <PageLayers
          key={`${info.n}-${info.v}`}
          info={info}
          anns={byPage.get(info.n - 1) ?? []}
          hits={cites.data?.hits[String(info.n - 1)] ?? []}
          tags={tags}
          flash={flash}
          areaMode={tool === "area"}
          onCiteEnter={showCite}
          onCiteLeave={leaveCite}
          onCiteClick={(h) => h.entries[0] && goToEntry(h.entries[0])}
          onNoteClick={(a, el) => setOpenAnn({ id: a.id, anchor: anchorOf(el) })}
          onThreadClick={(a) => {
            const tid = threadByAnn.get(a.id);
            if (tid) openThread(tid);
          }}
          onArea={(i, b) => void onArea(i, b)}
          threadTitles={threadTitles}
          qgroups={marksOn ? (groupsByPage.get(info.n - 1) ?? []) : []}
          onQuestionClick={(g, el) => {
            setPending(null);
            window.getSelection()?.removeAllRanges();
            setPassage({ groupId: g.group_id, anchor: anchorOf(el) });
          }}
          qflash={qflash && qflash.page0 === info.n - 1 ? qflash : null}
        />
      ))}
      {pending && (
        <SelectionMenu
          anchor={pending.anchor}
          tags={tags}
          tag={tag}
          text={pending.text}
          busy={create.isPending}
          error={create.error}
          onHighlight={(t) => highlight(t)}
          onNote={() => highlight(tags.find((x) => x.id === tag) ?? tags[0], true)}
          onExplain={() => void askSelection("popover")}
          onAsk={(q) => void askSelection("thread", q)}
          composing={composing}
          onCompose={setComposing}
          questionForm={
            questioning ? (
              <QuestionForm
                paperId={paperId}
                pathId={node?.path_id ?? null}
                page={pending.page0 + 1}
                quote={pending.text}
                anchor={{ page: pending.page0, rects: pending.rects }}
                onBack={() => setQuestioning(false)}
                onSaved={(k) => {
                  setPending(null);
                  questionSaved(k);
                }}
              />
            ) : null
          }
          onQuestion={() => setQuestioning(true)}
          onReview={() => highlight(tags.find((x) => x.id === tag) ?? tags[0], false, true)}
          aiReason={aiReason}
          questionsHere={hereGroup?.items.length ?? 0}
          onQuestionsHere={() => {
            if (!hereGroup) return;
            const at = pending.anchor;
            setPending(null);
            window.getSelection()?.removeAllRanges();
            const chip = document.querySelector<HTMLElement>(`.pp-qchip[data-group="${hereGroup.group_id}"]`);
            setPassage({ groupId: hereGroup.group_id, anchor: chip ? anchorOf(chip) : at });
          }}
          onClose={() => setPending(null)}
        />
      )}
      {passage && passageGroup && (
        <PassageCard
          key={passage.groupId}
          anchor={passage.anchor}
          group={passageGroup}
          paperId={paperId}
          pathId={node?.path_id ?? null}
          startAdding={passage.adding}
          onClose={() => setPassage(null)}
        />
      )}
      {openAnn && openAnnotation && (
        <AnnotationCard
          key={openAnnotation.id}
          anchor={openAnn.anchor}
          ann={openAnnotation}
          fileId={fileId}
          tags={tags}
          startEditing={openAnn.edit}
          onClose={() => setOpenAnn(null)}
          onChanged={refreshAnns}
          onAskArea={(mode, q) => void askArea(openAnnotation, mode, openAnn.anchor, q)}
          areaAskReason={visionReason}
        />
      )}
      {cite && citeEntries.length > 0 && (
        <CitationCard
          anchor={cite.anchor}
          entries={citeEntries}
          fileId={fileId}
          autoFocus={cite.keyboard}
          onClose={() => setCite(null)}
          onHover={(inside) => {
            insideCard.current = inside;
            if (!inside) leaveCite();
            else if (citeTimer.current) clearTimeout(citeTimer.current);
          }}
          onGoTo={(e) => goToEntry(e.id)}
          onResolved={() => void qc.invalidateQueries({ queryKey: ["citations", fileId] })}
          onAskRelates={askRelates}
          aiReason={aiReason}
        />
      )}
      {beforeFinish && st && <BeforeFinish anchor={beforeFinish} s={st} onClose={() => setBeforeFinish(null)} onGo={(card) => (setBeforeFinish(null), showCard(card))} />}
      {explain && <ExplainPopover key={explain.runId} anchor={explain.anchor} runId={explain.runId} onClose={() => setExplain(null)} onJumpPage={(p) => pdf && scrollToPdf(pdf.viewer, p)} />}
      <span className="sr-only" aria-live="polite">
        Page {page} of {pageCount}
      </span>
      {!focus.on && <ShortcutHint />}
    </div>
  );
}

function PageLayers(props: Parameters<typeof AboveLayer>[0] & { flash: string | null }) {
  const { info, anns, tags, flash, qgroups } = props;
  return (
    <>
      {createPortal(<BelowLayer info={info} anns={anns} tags={tags} flash={flash} qgroups={qgroups} />, info.below)}
      {createPortal(<AboveLayer {...props} />, info.above)}
    </>
  );
}

function PageInput({ page, count, onGo }: { page: number; count: number; onGo: (n: number) => void }) {
  const [v, setV] = useState(String(page));
  useEffect(() => setV(String(page)), [page]);
  return (
    <span className="flex items-center gap-1 text-xs text-muted">
      <input
        aria-label="Page number"
        value={v}
        inputMode="numeric"
        onChange={(e) => setV(e.target.value.replace(/\D/g, ""))}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            const n = Math.max(1, Math.min(count, Number(v) || 1));
            onGo(n);
            (e.target as HTMLInputElement).blur();
          }
        }}
        onBlur={() => setV(String(page))}
        className="!h-[var(--h-control-sm)] w-11 !px-1 text-center text-[13px] tabular-nums"
      />
      / {count || "…"}
    </span>
  );
}

function ShortcutHint() {
  return (
    <div className="pointer-events-none absolute bottom-3 left-3 hidden gap-2 rounded-md bg-surface/90 px-2 py-1 text-[11px] text-muted shadow-[var(--shadow)] lg:flex">
      <span>
        <Kbd>j</Kbd>/<Kbd>k</Kbd> page
      </span>
      <span>
        <Kbd>h</Kbd> highlight
      </span>
      <span>
        <Kbd>n</Kbd> note
      </span>
      <span>
        <Kbd>e</Kbd> explain
      </span>
      <span>
        <Kbd>/</Kbd> find
      </span>
      <span>
        <Kbd>a</Kbd> area
      </span>
      <span>
        <Kbd>f</Kbd> focus
      </span>
    </div>
  );
}

/** Render a page at 2× and cut out a PDF-space rect as a PNG. */
async function cropArea(doc: import("pdfjs-dist").PDFDocumentProxy, pageNumber: number, rect: Rect): Promise<Blob | null> {
  const pg = await doc.getPage(pageNumber);
  const vp = pg.getViewport({ scale: 2 });
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(vp.width);
  canvas.height = Math.ceil(vp.height);
  await pg.render({ canvas, viewport: vp }).promise;
  const b = toCssBox(vp, rect);
  const w = Math.max(1, Math.round(b.right - b.left));
  const h = Math.max(1, Math.round(b.bottom - b.top));
  const out = document.createElement("canvas");
  out.width = w;
  out.height = h;
  out.getContext("2d")?.drawImage(canvas, Math.round(b.left), Math.round(b.top), w, h, 0, 0, w, h);
  return new Promise((res) => out.toBlob((bl) => res(bl), "image/png"));
}


/** Focus mode's only chrome: where you are, and the way out. Faint until hovered, so it doesn't distract. */
function FocusBar({ page, count, onExit }: { page: number; count: number; onExit: () => void }) {
  return (
    <div data-testid="focus-bar" className="absolute right-5 top-3 z-[15] flex items-center gap-2 rounded-lg border border-line bg-surface/90 px-2 py-1 text-xs text-muted opacity-40 shadow-[var(--shadow)] transition-opacity hover:opacity-100 focus-within:opacity-100">
      <span className="tabular-nums">
        {page} / {count}
      </span>
      <Button size="sm" variant="ghost" onClick={onExit} title="Leave focus (Esc or F)">
        <Minimize2 {...ICON} /> Exit focus
      </Button>
    </div>
  );
}
