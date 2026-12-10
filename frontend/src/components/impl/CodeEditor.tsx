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
import EditorWorker from "monaco-editor/editor/editor.worker.start?worker";
import { useEffect, useState } from "react";

(self as unknown as { MonacoEnvironment: { getWorker: () => Worker } }).MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

function useDark(): boolean {
  const q = () => {
    const t = document.documentElement.dataset.theme;
    return t === "dark" || (t !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  };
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

export default function CodeEditor({
  path,
  value,
  readOnly,
  onChange,
  label,
}: {
  path: string;
  value: string;
  readOnly?: boolean;
  onChange?: (v: string) => void;
  label: string;
}) {
  const dark = useDark();
  const mount: OnMount = (ed) => {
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
      language={path.endsWith(".py") ? "python" : "plaintext"}
      value={value}
      theme={dark ? "vs-dark" : "vs"}
      onChange={(v) => onChange?.(v ?? "")}
      onMount={mount}
      loading={<div className="p-3 text-[13px] text-muted">Loading the editor…</div>}
      options={{
        readOnly,
        readOnlyMessage: { value: "The tests come with the exercise and can't be edited." },
        minimap: { enabled: false },
        fontSize: 13,
        lineHeight: 21,
        fontFamily: "var(--f-mono), ui-monospace, monospace",
        tabSize: 4,
        insertSpaces: true,
        scrollBeyondLastLine: false,
        automaticLayout: true,
        renderLineHighlight: "line",
        padding: { top: 10 },
        wordWrap: "off",
      }}
    />
  );
}
