/**
 * Load pdf.js and its viewer only on /read/*. pdf_viewer.mjs reads `globalThis.pdfjsLib`, so the core
 * library must be loaded and published first.
 */
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import "pdfjs-dist/web/pdf_viewer.css";

type Core = typeof import("pdfjs-dist");
type ViewerMod = typeof import("pdfjs-dist/web/pdf_viewer.mjs");

let loading: Promise<{ pdfjs: Core; viewer: ViewerMod }> | null = null;

export function loadPdfjs(): Promise<{ pdfjs: Core; viewer: ViewerMod }> {
  loading ??= (async () => {
    const pdfjs = await import("pdfjs-dist");
    pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
    (globalThis as unknown as { pdfjsLib: Core }).pdfjsLib = pdfjs;
    const viewer = await import("pdfjs-dist/web/pdf_viewer.mjs");
    return { pdfjs, viewer };
  })();
  return loading;
}
