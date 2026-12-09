import { useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "../../lib/utils";

/**
 * Drop PDFs anywhere on the page. Shows an outline while files are dragged over the window; ignores
 * drags that carry no files (text, links). `onFiles` gets only PDFs.
 */
export function Dropzone({ onFiles, children, label = "Drop PDFs to add them to your library" }: { onFiles: (f: File[]) => void; children: ReactNode; label?: string }) {
  const [over, setOver] = useState(false);
  const depth = useRef(0);
  const cb = useRef(onFiles);
  cb.current = onFiles;
  useEffect(() => {
    const hasFiles = (e: DragEvent) => Boolean(e.dataTransfer?.types.includes("Files"));
    const enter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth.current++;
      setOver(true);
    };
    const leave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (!depth.current) setOver(false);
    };
    const overFn = (e: DragEvent) => {
      if (hasFiles(e)) e.preventDefault();
    };
    const drop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth.current = 0;
      setOver(false);
      const files = [...(e.dataTransfer?.files ?? [])].filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
      if (files.length) cb.current(files);
    };
    window.addEventListener("dragenter", enter);
    window.addEventListener("dragleave", leave);
    window.addEventListener("dragover", overFn);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragenter", enter);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("dragover", overFn);
      window.removeEventListener("drop", drop);
    };
  }, []);
  return (
    <div className="relative">
      {children}
      <div
        aria-hidden={!over}
        className={cn(
          "pointer-events-none fixed inset-3 z-[70] flex items-center justify-center rounded-[var(--radius-card)] border-2 border-dashed border-accent bg-accent-weak/70 text-[15px] font-semibold text-accent transition-opacity",
          over ? "opacity-100" : "opacity-0",
        )}
      >
        {label}
      </div>
    </div>
  );
}
