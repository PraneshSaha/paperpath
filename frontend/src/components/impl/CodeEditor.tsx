/**
 * Monaco, bundled locally (no CDN): the core API, the editing features we use, Python highlighting and
 * the editor worker. Only the Implement page imports this file (React.lazy), so the shell never loads it.
 */
import Editor, { loader, type OnMount } from "@monaco-editor/react";
import * as monaco from "monaco-editor/editor/editor.api";
import "monaco-editor/features/find/register";
import "monaco-editor/editor/contrib/bracketMatching/browser/bracketMatching";
import "monaco-editor/editor/contrib/clipboard/browser/clipboard";
import "monaco-editor/editor/contrib/comment/browser/comment";
import "monaco-editor/editor/contrib/contextmenu/browser/contextmenu";
import "monaco-editor/editor/contrib/cursorUndo/browser/cursorUndo";
import "monaco-editor/editor/contrib/folding/browser/folding";
import "monaco-editor/editor/contrib/hover/browser/hoverContribution";
import "monaco-editor/editor/contrib/indentation/browser/indentation";
import "monaco-editor/editor/contrib/linesOperations/browser/linesOperations";
import "monaco-editor/editor/contrib/multicursor/browser/multicursor";
import "monaco-editor/editor/contrib/readOnlyMessage/browser/contribution";
import "monaco-editor/editor/contrib/smartSelect/browser/smartSelect";
import "monaco-editor/editor/contrib/suggest/browser/suggestController";
import "monaco-editor/editor/contrib/wordHighlighter/browser/wordHighlighter";
import "monaco-editor/editor/contrib/wordOperations/browser/wordOperations";
import "monaco-editor/languages/definitions/python/register";
import "monaco-editor/languages/definitions/markdown/register";
import EditorWorker from "monaco-editor/editor/editor.worker.start?worker";
import { useEffect, useRef, useState } from "react";

(self as unknown as { MonacoEnvironment: { getWorker: () => Worker } }).MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

const isDark = () => {
  const t = document.documentElement.dataset.theme;
  return t === "dark" || (t !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
};

function useDark(): boolean {
  const q = isDark;
  const [dark, setDark] = useState(q);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => setDark(q());
    mq.addEventListener("change", on);
    const mo = new MutationObserver(on);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => {
      mq.removeEventListener("change", on);
      mo.disconnect();
    };
  }, []);
  return dark;
}

/** Python highlighted as HTML (Monaco's own colouring), for code shown without an editor: a notebook's
 * cells other than the one being edited (docs/phases/M9b.md §9b.5). The text is escaped by Monaco. */
export function colorize(text: string): Promise<string> {
  // the token colours come from Monaco's global theme: match the page's, even before any editor mounts
  monaco.editor.setTheme(isDark() ? "vs-dark" : "vs");
  return monaco.editor.colorize(text, "python", { tabSize: 4 });
}

export default function CodeEditor({
  path,
  value,
  readOnly,
  readOnlyMessage = "The tests come with the exercise and can't be edited.",
  onChange,
  label,
  autoHeight,
  language,
  onShiftEnter,
  autoFocus,
}: {
  path: string;
  value: string;
  readOnly?: boolean;
  /** what Monaco says when you type into a read-only file */
  readOnlyMessage?: string;
  onChange?: (v: string) => void;
  label: string;
  /** grow with the text instead of filling the parent (a notebook cell); capped at 640 px */
  autoHeight?: boolean;
  language?: "python" | "markdown" | "plaintext";
  /** Shift+Enter: a notebook's "run this cell and move on" */
  onShiftEnter?: () => void;
  autoFocus?: boolean;
}) {
  const dark = useDark();
  const [height, setHeight] = useState<number | undefined>(undefined);
  const shiftEnter = useRef(onShiftEnter);
  shiftEnter.current = onShiftEnter;
  const mount: OnMount = (ed) => {
    if (autoHeight) {
      const fit = () => setHeight(Math.min(ed.getContentHeight(), 640));
      ed.onDidContentSizeChange(fit);
      fit();
    }
    ed.addCommand(monaco.KeyMod.Shift | monaco.KeyCode.Enter, () => shiftEnter.current?.());
    if (autoFocus) ed.focus();
    // scenario runs drive the editor the way a paste would (scripts/scenarios/m5.sh)
    (window as unknown as { __ppEditor?: unknown }).__ppEditor = ed;
    ed.getDomNode()?.setAttribute("data-testid", "code-editor");
    const ta = ed.getDomNode()?.querySelector("textarea");
    ta?.setAttribute("aria-label", label);
  };
  return (
    <Editor
      // one model per file path: switching tabs keeps each file's undo history
      path={path}
      defaultLanguage="python"
      language={language ?? (path.endsWith(".py") ? "python" : "plaintext")}
      height={autoHeight ? (height ?? 42) : "100%"}
      value={value}
      theme={dark ? "vs-dark" : "vs"}
      onChange={(v) => onChange?.(v ?? "")}
      onMount={mount}
      loading={<div className="p-3 text-[13px] text-muted">Loading the editor…</div>}
      options={{
        readOnly,
        readOnlyMessage: { value: readOnlyMessage },
        minimap: { enabled: false },
        fontSize: 13,
        lineHeight: 21,
        fontFamily: "var(--f-mono), ui-monospace, monospace",
        tabSize: 4,
        insertSpaces: true,
        scrollBeyondLastLine: false,
        automaticLayout: true,
        renderLineHighlight: "line",
        padding: { top: autoHeight ? 8 : 10, bottom: autoHeight ? 8 : 0 },
        wordWrap: language === "markdown" ? "on" : "off",
        ...(autoHeight ? { scrollbar: { alwaysConsumeMouseWheel: false, vertical: "hidden" as const }, overviewRulerLanes: 0, lineNumbers: "off" as const, glyphMargin: false, folding: false, lineDecorationsWidth: 6 } : {}),
      }}
    />
  );
}
