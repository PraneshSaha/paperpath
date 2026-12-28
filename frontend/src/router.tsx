import { createRootRoute, createRoute, createRouter, Link, redirect } from "@tanstack/react-router";
import { Shell } from "./app/Shell";
import { lazyRouteComponent } from "@tanstack/react-router";
import { Today } from "./routes/today/Today";
import { NewPath } from "./routes/paths/NewPath";
import { Paths } from "./routes/paths/Paths";
import { Library } from "./routes/library/Library";
import { LibraryPrefs } from "./routes/prefs/LibraryPrefs";
import { ReaderPrefs } from "./routes/prefs/ReaderPrefs";
import { Agents } from "./routes/prefs/Agents";
import { DataSources } from "./routes/prefs/DataSources";
import { Preferences } from "./routes/prefs/Preferences";
import { HabitPrefs } from "./routes/prefs/HabitPrefs";
import { Providers } from "./routes/prefs/Providers";
import { Roles } from "./routes/prefs/Roles";
import { SpikeB } from "./routes/SpikeB";
import { researchSearch } from "./lib/researchSearch";
import { passesSearch } from "./lib/passesSearch";

// Routes are spelled out (not built by a helper) so TanStack Router keeps literal paths and <Link to> is type-checked.
function NotFound() {
  return (
    <div className="wrap">
      <h1>Page not found</h1>
      <div className="card flex flex-col items-start gap-2">
        <p className="text-muted">There's nothing at this address. It may belong to a feature that hasn't landed yet.</p>
        <Link to="/" className="text-accent underline">
          Go to Today
        </Link>
      </div>
    </div>
  );
}

const root = createRootRoute({ component: Shell, notFoundComponent: NotFound });
const today = createRoute({ getParentRoute: () => root, path: "/", component: Today });
const paths = createRoute({ getParentRoute: () => root, path: "/paths", component: Paths });
const newPath = createRoute({
  getParentRoute: () => root,
  path: "/paths/new",
  component: NewPath,
  validateSearch: (s: Record<string, unknown>): { topic?: string; combine?: string } => ({
    ...(typeof s.topic === "string" && s.topic ? { topic: s.topic.slice(0, 500) } : {}),
    ...(typeof s.combine === "string" && s.combine ? { combine: s.combine.slice(0, 40) } : {}),
  }),
});
const spike = createRoute({ getParentRoute: () => root, path: "/paths/spike", component: SpikeB });
// The path page (dagre + d3-force) is its own chunk. node: a node to select on arrival (an expansion's lineage
// line links to its seed's node on the parent; an unknown id is ignored).
const pathPage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId",
  component: lazyRouteComponent(() => import("./routes/paths/Path"), "PathPage"),
  validateSearch: (s: Record<string, unknown>): { node?: string } => (typeof s.node === "string" && s.node ? { node: s.node.slice(0, 40) } : {}),
});
const library = createRoute({ getParentRoute: () => root, path: "/library", component: Library });
// The reader (pdf.js) is its own chunk: the shell stays small.
const read = createRoute({
  getParentRoute: () => root,
  path: "/read/$paperId",
  component: lazyRouteComponent(() => import("./routes/reader/Reader"), "Reader"),
  // node: the path node the paper is read for (stepper + quiz); page: open at this 1-based page
  // item: the question it's read for (Find answers' Read now, M12): the Questions tab opens with it pinned
  validateSearch: (s: Record<string, unknown>): { node?: string; page?: number; item?: string } => ({
    ...(typeof s.node === "string" && s.node ? { node: s.node } : {}),
    ...(Number.isInteger(Number(s.page)) && Number(s.page) > 0 ? { page: Number(s.page) } : {}),
    ...(typeof s.item === "string" && s.item ? { item: s.item.slice(0, 40) } : {}),
  }),
});
// A primary paper's five passes, wide (M7 §7.8): one pass at a time. path: whose dimensions; pass: which one (1–5);
// thread + about: a pass review open beside it (§7.9) and the pass it reviews.
const passesPage = createRoute({
  getParentRoute: () => root,
  path: "/read/$paperId/passes",
  component: lazyRouteComponent(() => import("./routes/passes/PassesPage"), "PassesPage"),
  validateSearch: passesSearch,
});
// The quiz is a step of a paper on a path (PLAN §12): Read → Quiz; Reproduce is optional, beside the steps (M16).
// Research (M11): the Board of questions, the journal and discussions, in one place.
const researchPage = createRoute({
  getParentRoute: () => root,
  path: "/research",
  // item: the question open in its drawer; answers=1: its Possible answers instead (M12)
  // graph: the experiment graph narrowed to that experiment's family; scope=line: its line (M17)
  validateSearch: researchSearch,
  component: lazyRouteComponent(() => import("./routes/research/Research"), "ResearchPage"),
});
// A discussion with your research agents (M10)
const discussionPage = createRoute({
  getParentRoute: () => root,
  path: "/discussions/$id",
  component: lazyRouteComponent(() => import("./routes/discussions/Discussion"), "DiscussionPage"),
});
const experimentPage = createRoute({
  getParentRoute: () => root,
  path: "/journal/$expId",
  component: lazyRouteComponent(() => import("./routes/journal/Experiment"), "ExperimentPage"),
});

// The experiment workspace (M9a §9.11): any file full screen; `vol` = a volume's id when the file is in one
const workspacePage = createRoute({
  getParentRoute: () => root,
  path: "/journal/$expId/files",
  validateSearch: (s: Record<string, unknown>): { path?: string; vol?: string } => ({
    ...(typeof s.path === "string" && s.path ? { path: s.path.slice(0, 1000) } : {}),
    ...(typeof s.vol === "string" && /^vol-[0-9a-f]{12}$/.test(s.vol) ? { vol: s.vol } : {}),
  }),
  component: lazyRouteComponent(() => import("./routes/journal/Workspace"), "WorkspacePage"),
});

const quizPage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId/papers/$nodeId/quiz",
  component: lazyRouteComponent(() => import("./routes/quiz/Quiz"), "QuizPage"),
});
// Guided reproduction (M16, M5's levels; Monaco) is its own chunk, and the editor inside it another.
const reproducePage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId/papers/$nodeId/reproduce",
  component: lazyRouteComponent(() => import("./routes/reproduce/Reproduce"), "ReproducePage"),
  validateSearch: (s: Record<string, unknown>): { level?: number } => ([1, 2, 3].includes(Number(s.level)) ? { level: Number(s.level) } : {}),
});
// The last stage of a path (M6): the Socratic open-problems session.
const openProblemsPage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId/open-problems",
  component: lazyRouteComponent(() => import("./routes/paths/OpenProblems"), "OpenProblemsPage"),
});
const runsPage = createRoute({
  getParentRoute: () => root,
  path: "/runs",
  component: lazyRouteComponent(() => import("./routes/runs/Runs"), "RunsPage"),
});
const volumesPage = createRoute({
  getParentRoute: () => root,
  path: "/runs/volumes",
  component: lazyRouteComponent(() => import("./routes/runs/Volumes"), "VolumesPage"),
});
const review = createRoute({
  getParentRoute: () => root,
  path: "/review",
  component: lazyRouteComponent(() => import("./routes/review/Review"), "ReviewPage"),
});

const prefs = createRoute({ getParentRoute: () => root, path: "/preferences", component: Preferences });
const prefsIndex = createRoute({
  getParentRoute: () => prefs,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: "/preferences/providers" });
  },
});
const providers = createRoute({ getParentRoute: () => prefs, path: "/providers", component: Providers });
const roles = createRoute({ getParentRoute: () => prefs, path: "/roles", component: Roles });
const dataSources = createRoute({ getParentRoute: () => prefs, path: "/data-sources", component: DataSources });
const agents = createRoute({ getParentRoute: () => prefs, path: "/agents", component: Agents });
const libraryPrefs = createRoute({ getParentRoute: () => prefs, path: "/library", component: LibraryPrefs });
const readerPrefs = createRoute({ getParentRoute: () => prefs, path: "/reader", component: ReaderPrefs });
const compute = createRoute({
  getParentRoute: () => prefs,
  path: "/compute",
  component: lazyRouteComponent(() => import("./routes/prefs/Compute"), "ComputePrefs"),
});
const habit = createRoute({
  getParentRoute: () => prefs,
  path: "/habit",
  component: HabitPrefs,
});

export const routeTree = root.addChildren([
  today,
  paths,
  newPath,
  spike,
  pathPage,
  library,
  read,
  passesPage,
  researchPage,
  discussionPage,
  experimentPage,
  workspacePage,
  quizPage,
  reproducePage,
  openProblemsPage,
  runsPage,
  volumesPage,
  review,
  prefs.addChildren([prefsIndex, providers, roles, dataSources, agents, libraryPrefs, readerPrefs, compute, habit]),
]);

export const router = createRouter({ routeTree, defaultPreload: "intent" });

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
