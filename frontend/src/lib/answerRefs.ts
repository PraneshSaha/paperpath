/**
 * Answer chips in a pass review (docs/phases/M14.md §14.1.8). The reviewer starts every paragraph about one
 * of the learner's answers with a marker, `[[A2]]`, `[[A1,A3]]` or `[[pass]]`; the thread renders each as a
 * chip naming the question. This file holds the marker regex, the snapshot lookup, the streaming hold-back
 * and the remark plugin (used by `markdown-impl.tsx` when `answerRefs` is given).
 */

/** One numbered answer of a pass thread (the server's get_thread `review_items`). */
export interface ReviewItem {
  n: number;
  key: string;
  question: string;
  /** the learner's current answer ("" when empty) */
  answer: string;
  /** the question was removed (a dimension) or its path was deleted */
  removed: "question" | "path" | null;
}

/** A marker's target: answer numbers, or the whole pass. */
export type AnswerRef = { kind: "answers"; ns: number[] } | { kind: "pass" };

const BODY = String.raw`\s*(A\s*\d+(?:\s*,\s*A\s*\d+)*|pass)\s*`;
/** Every marker in a text (global, any case). */
export const MARKER = new RegExp(String.raw`\[\[${BODY}\]\]`, "gi");
/** A link label that is a marker: `[[A2]](…)` parses as a link whose text is `[A2]`. */
const LINK_LABEL = new RegExp(String.raw`^\[${BODY}\]$`, "i");
/** What can still become a marker at the very end of a streaming text: `[`, `[[`, `[[A1`, `[[A1,`, `[[pa`… */
const PARTIAL = /\[(?:\[\s*(?:(?:A\s*\d*(?:\s*,\s*(?:A\s*\d*)?)*)|p(?:a(?:s(?:s)?)?)?)?\s*\]?)?$/i;

export function parseRef(body: string): AnswerRef {
  if (/^\s*pass\s*$/i.test(body)) return { kind: "pass" };
  return { kind: "answers", ns: [...body.matchAll(/\d+/g)].map((m) => Number(m[0])) };
}

/** Text while it streams: a trailing partial marker is held back until it closes or can't be one. */
export function holdBack(text: string): string {
  const m = PARTIAL.exec(text);
  return m ? text.slice(0, m.index) : text;
}

/** Markers removed (the renderer's loading fallback, and pass threads with no numbering). */
export function stripMarkers(text: string): string {
  return text.replace(new RegExp(String.raw`\[\[${BODY}\]\](?:\([^)\s]*\))?[ \t]?`, "gi"), "");
}

/** Only the numbers this thread knows; null when nothing is left (the marker is dropped, never shown raw). */
export function knownRef(ref: AnswerRef, items: ReviewItem[]): AnswerRef | null {
  if (ref.kind === "pass") return ref;
  const have = new Set(items.map((i) => i.n));
  const ns = [...new Set(ref.ns)].filter((n) => have.has(n));
  return ns.length ? { kind: "answers", ns } : null;
}

/** A linked reply's answer as a chip target: the server's n ("2") or "pass" (M14b). */
export function aboutRef(about: string): AnswerRef {
  return about === "pass" ? { kind: "pass" } : { kind: "answers", ns: [Number(about)] };
}

/** "Replying about" a question key (or "pass"): its item in the thread's numbering, null when it isn't there
 * or was removed (a removed question is never offered, and a link to one is dropped). */
export function aboutItem(key: string, items: ReviewItem[]): { ref: AnswerRef; n: string } | null {
  if (key === "pass") return { ref: { kind: "pass" }, n: "pass" };
  const it = items.find((i) => i.key === key && !i.removed);
  return it ? { ref: { kind: "answers", ns: [it.n] }, n: String(it.n) } : null;
}

export function refKey(ref: AnswerRef): string {
  return ref.kind === "pass" ? "pass" : ref.ns.join(",");
}

/** The chip's words: "On your answer to: <question>" (or several), "On the whole pass". */
export function refLabel(ref: AnswerRef, items: ReviewItem[]): string {
  if (ref.kind === "pass") return "On the whole pass";
  const qs = ref.ns.map((n) => {
    const it = items.find((i) => i.n === n);
    if (!it) return `answer ${n}`;
    return it.removed === "path" ? `${it.question} (path deleted)` : it.removed ? `${it.question} (removed)` : it.question;
  });
  return `On your ${qs.length > 1 ? "answers" : "answer"} to: ${qs.join(" · ")}`;
}

/** A short excerpt of an answer, for the chip's hover. */
export function excerpt(text: string, max = 220): string {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

// ---- the remark plugin --------------------------------------------------------------------------------
interface MdNode {
  type: string;
  value?: string;
  children?: MdNode[];
  data?: { hName?: string; hProperties?: Record<string, string> };
}

/** The element the plugin emits; markdown-impl maps it to the chip. */
export const REF_TAG = "answer-ref";

function chip(ref: AnswerRef): MdNode {
  return { type: "answerRef", data: { hName: REF_TAG, hProperties: { dataRef: refKey(ref) } }, children: [] };
}

function splitText(value: string, items: ReviewItem[]): MdNode[] {
  const out: MdNode[] = [];
  let last = 0;
  let afterChip = false;
  const push = (t: string) => {
    const v = afterChip ? t.replace(/^[ \t]+/, "") : t;
    if (v) out.push({ type: "text", value: v });
  };
  for (const m of value.matchAll(MARKER)) {
    push(value.slice(last, m.index));
    const ref = knownRef(parseRef(m[1]), items);
    if (ref) out.push(chip(ref));
    afterChip = true;
    last = (m.index ?? 0) + m[0].length;
  }
  push(value.slice(last));
  return out;
}

const SKIP = new Set(["code", "inlineCode", "math", "inlineMath", "html"]);

function walk(node: MdNode, items: ReviewItem[]): void {
  if (!node.children) return;
  const next: MdNode[] = [];
  for (const child of node.children) {
    if (SKIP.has(child.type)) {
      next.push(child);
    } else if (child.type === "text" && child.value && /\[\[/.test(child.value)) {
      next.push(...splitText(child.value, items));
    } else if (child.type === "link" && child.children?.length === 1 && child.children[0].type === "text" && LINK_LABEL.test(child.children[0].value ?? "")) {
      const ref = knownRef(parseRef(LINK_LABEL.exec(child.children[0].value ?? "")?.[1] ?? ""), items);
      if (ref) next.push(chip(ref));
    } else {
      walk(child, items);
      next.push(child);
    }
  }
  node.children = next;
}

/** Consecutive identical chips (no other chip between) collapse into the first. */
function collapse(root: MdNode): void {
  let prev: string | null = null;
  const visit = (node: MdNode) => {
    if (!node.children) return;
    node.children = node.children.filter((c) => {
      if (c.type !== "answerRef") return true;
      const k = c.data?.hProperties?.dataRef ?? "";
      if (k === prev) return false;
      prev = k;
      return true;
    });
    node.children.forEach(visit);
  };
  visit(root);
}

/** remark plugin: markers in text become `answer-ref` elements; unknown numbers are dropped. */
export function remarkAnswerRefs(options: { items: ReviewItem[] }) {
  return (tree: MdNode) => {
    walk(tree, options.items);
    collapse(tree);
  };
}
