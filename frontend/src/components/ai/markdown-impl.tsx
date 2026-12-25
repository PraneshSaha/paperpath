import "katex/dist/katex.min.css";
import { useRouter } from "@tanstack/react-router";
import { type ComponentProps, type ReactNode, useMemo } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { parseRef, REF_TAG, remarkAnswerRefs, stripMarkers } from "../../lib/answerRefs";
import { cn } from "../../lib/utils";
import { AnswerChip, type AnswerRefs } from "./answerchip";

const remark = [remarkGfm, remarkMath];
const rehype = [rehypeKatex];

type Components = NonNullable<ComponentProps<typeof ReactMarkdown>["components"]>;

/**
 * Model-written Markdown with math ($…$, $$…$$). Raw HTML is never rendered (react-markdown escapes it),
 * and links open in a new tab without access to this page. Links into PaperPath itself (an answer's
 * "/read/12?page=3", a passage of a cited paper) open here, in the app.
 *
 * `answerRefs` (pass review threads only, M14 §14.1.8): `[[A2]]` / `[[pass]]` markers become answer chips;
 * with no numbered answers they are removed. Everything else renders exactly as without it.
 */
export function Markdown({ children, className, answerRefs }: { children: string; className?: string; answerRefs?: AnswerRefs }) {
  const chips = !!answerRefs?.items.length;
  const plugins = useMemo(() => (chips && answerRefs ? [...remark, [remarkAnswerRefs, { items: answerRefs.items }] as const] : remark), [chips, answerRefs]);
  const text = answerRefs && !chips ? stripMarkers(children) : children;
  const extra = useMemo<Components>(
    () =>
      chips && answerRefs
        ? ({
            [REF_TAG]: ({ node }: { node?: { properties?: Record<string, unknown> } }) => (
              <AnswerChip refTo={parseRef(String(node?.properties?.dataRef ?? ""))} refs={answerRefs} />
            ),
          } as Components)
        : {},
    [chips, answerRefs],
  );
  return (
    <div className={cn("md", className)}>
      <ReactMarkdown
        remarkPlugins={plugins as ComponentProps<typeof ReactMarkdown>["remarkPlugins"]}
        rehypePlugins={rehype}
        skipHtml
        components={{
          ...extra,
          // a model-written image is never fetched: its URL could carry what the model read (your journal,
          // a paper) to another site (docs/phases/M10.md §10.1, Fable 2). It shows as a link instead.
          img: ({ src, alt }) => <BlockedImage src={typeof src === "string" ? src : ""} alt={alt ?? ""} />,
          a: ({ href, children: c }) =>
            href && /^\/(?!\/)/.test(href) ? (
              <AppLink href={href}>{c}</AppLink>
            ) : (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {c}
              </a>
            ),
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}

function AppLink({ href, children }: { href: string; children: ReactNode }) {
  const router = useRouter();
  return (
    <a
      href={href}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return; // a new tab or window, as asked
        e.preventDefault();
        router.history.push(href);
      }}
    >
      {children}
    </a>
  );
}

export default Markdown;

function BlockedImage({ src, alt }: { src: string; alt: string }) {
  let host = "";
  try {
    host = new URL(src).host;
  } catch {
    host = "";
  }
  const label = `Image not loaded${alt ? `: ${alt}` : ""}`;
  return host ? (
    <a className="md-img-blocked" href={src} target="_blank" rel="noopener noreferrer" title={src} data-testid="md-img-blocked">
      [{label} · {host}]
    </a>
  ) : (
    <span className="md-img-blocked" data-testid="md-img-blocked">
      [{label}]
    </span>
  );
}
