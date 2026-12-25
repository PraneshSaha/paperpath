/** The wide passes view's URL (M7 §7.8, §7.9): path = whose dimensions; pass = which one (1–5); thread + about =
 * a pass review open beside it and the pass it reviews; answer_n = the review's answer chip to show (M14 §14.1.8):
 * that answer's box is scrolled to and flashed. Anything else is dropped. */
export interface PassesSearch {
  path?: string;
  pass?: number;
  thread?: string;
  about?: number;
  answer_n?: number;
}

const PASS = [1, 2, 3, 4, 5];

export function passesSearch(s: Record<string, unknown>): PassesSearch {
  return {
    ...(typeof s.path === "string" && s.path ? { path: s.path.slice(0, 40) } : {}),
    ...(PASS.includes(Number(s.pass)) ? { pass: Number(s.pass) } : {}),
    ...(typeof s.thread === "string" && s.thread ? { thread: s.thread.slice(0, 64) } : {}),
    ...(PASS.includes(Number(s.about)) ? { about: Number(s.about) } : {}),
    ...(Number.isInteger(Number(s.answer_n)) && Number(s.answer_n) > 0 && Number(s.answer_n) < 1000 ? { answer_n: Number(s.answer_n) } : {}),
  };
}
