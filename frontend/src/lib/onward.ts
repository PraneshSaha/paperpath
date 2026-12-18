/** Paths built onward from what you've read (docs/phases/M8.md): toward a question, or combining paths. */
import { get, post } from "./api";
import type { Depth, PathStatus } from "./paths";

const enc = encodeURIComponent;

/** A paper you've read, and why it counts ("finished · quiz 86%", "linked to the question", …). */
export interface ReadPaper {
  paper_id: number;
  title: string;
  year: number | null;
  why: string;
}
export interface PathLink {
  id: string;
  title: string;
  status?: PathStatus;
}
export interface QuestionPreview {
  item: { id: string; kind: "question" | "experiment"; text: string; status: string };
  /** Paths you can build onward from: the question's own path first. */
  parents: PathLink[];
  parent_id: string | null;
  known: ReadPaper[];
  /** The path already built toward this question, if any. */
  child: PathLink | null;
}
export interface CombinePreview {
  parents: PathLink[];
  /** Primary papers you haven't finished: kept on the new path, still primary. */
  anchors: ReadPaper[];
  known: ReadPaper[];
}

export interface CombineBody {
  parent_ids: string[];
  goal: string;
  anchor_ids: number[];
  known_ids: number[];
  depth?: Depth;
}

export const onward = {
  /** parentId: undefined = the default parent; "" = none (start from the question). */
  questionPreview: (itemId: string, parentId?: string) =>
    get<QuestionPreview>(`/research-items/${enc(itemId)}/extend${parentId === undefined ? "" : `?path_id=${enc(parentId)}`}`),
  extend: (itemId: string, body: { path_id: string | null; known_ids: number[]; depth?: Depth }) =>
    post<{ id: string; job_id: string }>(`/research-items/${enc(itemId)}/extend`, body),
  combinePreview: (ids: string[]) => get<CombinePreview>(`/paths-combine/preview?ids=${ids.map(enc).join(",")}`),
  combine: (body: CombineBody) =>
    post<{ id: string; job_id: string }>(`/paths-combine`, body),
};

/** Shorten a paper title to its name before the colon ("RT-2: Vision-…" → "RT-2"). */
export const shortTitle = (t: string) => t.split(":")[0];
