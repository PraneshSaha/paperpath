import { useEffect, useRef, useState, type RefObject } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import type { EventBus, PDFFindController, PDFViewer } from "pdfjs-dist/web/pdf_viewer.mjs";
import type { ViewportLike } from "./geometry";
import { loadPdfjs } from "./pdf";

/** One rendered page and the two layers we mount into it (below and above pdf.js's text layer). */
export interface PageInfo {
  n: number; // 1-based, like pdf.js
  div: HTMLDivElement;
  below: HTMLDivElement;
  above: HTMLDivElement;
  vp: ViewportLike & { width: number; height: number };
  v: number; // bumps when the layers are recreated
}

export interface PdfState {
  viewer: PDFViewer;
  bus: EventBus;
  find: PDFFindController;
  doc: PDFDocumentProxy;
}

interface PageViewLike {
  id: number;
  div: HTMLDivElement;
  viewport: PageInfo["vp"];
}

/**
 * Mount pdf.js's PDFViewer into `container` and keep a map of rendered pages with our overlay layers.
 * pdf.js clears a page's children when it re-renders (zoom), so the layers are recreated on each
 * `pagerendered` / `textlayerrendered`.
 */
export function usePdfViewer(container: RefObject<HTMLDivElement | null>, url: string | null, initialPage: number) {
  const [pdf, setPdf] = useState<PdfState | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [pages, setPages] = useState<Record<number, PageInfo>>({});
  const [page, setPage] = useState(initialPage);
  const [scale, setScale] = useState(1);
  const initial = useRef(initialPage);
  const version = useRef(0);

  useEffect(() => {
    if (!url || !container.current) return;
    const el = container.current;
    let dead = false;
    let destroy: (() => void) | null = null;
    (async () => {
      const { pdfjs, viewer: V } = await loadPdfjs();
      if (dead) return;
      const bus = new V.EventBus();
      const link = new V.PDFLinkService({ eventBus: bus });
      const find = new V.PDFFindController({ eventBus: bus, linkService: link });
      const viewer = new V.PDFViewer({
        container: el,
        eventBus: bus,
        linkService: link,
        findController: find,
        removePageBorders: true,
        textLayerMode: 1,
      });
      link.setViewer(viewer);

      const mount = (e: { pageNumber: number }) => {
        const pv = viewer.getPageView(e.pageNumber - 1) as PageViewLike | undefined;
        if (!pv?.div) return;
        const div = pv.div;
        let below = div.querySelector<HTMLDivElement>(":scope > .pp-below");
        let above = div.querySelector<HTMLDivElement>(":scope > .pp-above");
        let fresh = false;
        if (!below) {
          below = document.createElement("div");
          below.className = "pp-below";
          fresh = true;
        }
        if (!above) {
          above = document.createElement("div");
          above.className = "pp-above";
          fresh = true;
        }
        // highlights paint under the text layer so text stays selectable; markers and tools sit on top
        // move a layer only when it's missing or misplaced: moving nodes under the pointer drops clicks
        const text = div.querySelector(":scope > .textLayer");
        if (below.parentNode !== div || (text && below.nextElementSibling !== text)) div.insertBefore(below, text);
        if (above.parentNode !== div) div.appendChild(above);
        const n = e.pageNumber;
        const b = below;
        const a = above;
        setPages((p) => {
          const old = p[n];
          if (old && !fresh && old.below === b && old.vp === pv.viewport) return p;
          return { ...p, [n]: { n, div, below: b, above: a, vp: pv.viewport, v: fresh ? ++version.current : (old?.v ?? ++version.current) } };
        });
      };
      bus.on("pagerendered", mount);
      bus.on("textlayerrendered", mount);
      bus.on("pagesinit", () => {
        viewer.currentScaleValue = "page-width";
        if (initial.current > 1) viewer.currentPageNumber = Math.min(initial.current, viewer.pagesCount);
      });
      bus.on("pagechanging", (e: { pageNumber: number }) => setPage(e.pageNumber));
      bus.on("scalechanging", (e: { scale: number }) => setScale(e.scale));

      const task = pdfjs.getDocument({ url });
      destroy = () => {
        void task.destroy();
        viewer.setDocument(null as unknown as PDFDocumentProxy);
      };
      const doc = await task.promise;
      if (dead) return;
      viewer.setDocument(doc);
      link.setDocument(doc);
      setPdf({ viewer, bus, find, doc });
    })().catch((e: unknown) => {
      if (!dead) setError(e);
    });
    return () => {
      dead = true;
      destroy?.();
      setPdf(null);
      setPages({});
    };
  }, [url, container]);

  return { pdf, error, pages, page, scale };
}

/** Scroll so a PDF-space point (top of a rect) on a 0-based page is near the top of the view. */
export function scrollToPdf(viewer: PDFViewer, page0: number, rect?: readonly number[]): void {
  if (rect) {
    viewer.scrollPageIntoView({
      pageNumber: page0 + 1,
      destArray: [null, { name: "XYZ" }, Math.max(0, rect[0] - 20), rect[3] + 60, null],
      allowNegativeOffset: true,
      ignoreDestinationZoom: true,
    });
  } else viewer.currentPageNumber = page0 + 1;
}
