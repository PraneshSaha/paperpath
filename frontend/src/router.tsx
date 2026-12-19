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
// The path page (dagre + d3-force) is its own chunk.
const pathPage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId",
  component: lazyRouteComponent(() => import("./routes/paths/Path"), "PathPage"),
});
const library = createRoute({ getParentRoute: () => root, path: "/library", component: Library });
// The reader (pdf.js) is its own chunk: the shell stays small.
const read = createRoute({
  getParentRoute: () => root,
  path: "/read/$paperId",
  component: lazyRouteComponent(() => import("./routes/reader/Reader"), "Reader"),
  // node: the path node the paper is read for (stepper + quiz); page: open at this 1-based page
  validateSearch: (s: Record<string, unknown>): { node?: string; page?: number } => ({
    ...(typeof s.node === "string" && s.node ? { node: s.node } : {}),
    ...(Number.isInteger(Number(s.page)) && Number(s.page) > 0 ? { page: Number(s.page) } : {}),
  }),
});
// A primary paper's five passes, wide (M7): pass 2's dimensions and the critique. path: whose dimensions.
const passesPage = createRoute({
  getParentRoute: () => root,
  path: "/read/$paperId/passes",
  component: lazyRouteComponent(() => import("./routes/passes/PassesPage"), "PassesPage"),
  validateSearch: (s: Record<string, unknown>): { path?: string } => (typeof s.path === "string" && s.path ? { path: s.path.slice(0, 40) } : {}),
});
// The question bank (M7): questions and experiment ideas across paths.
const questionsPage = createRoute({
  getParentRoute: () => root,
  path: "/questions",
  component: lazyRouteComponent(() => import("./routes/questions/Questions"), "QuestionsPage"),
});
// The quiz is a step of a paper on a path (PLAN §12): Read → Quiz → Implement.
// The research journal (M9a): experiments and notes across papers.
const journalPage = createRoute({
  getParentRoute: () => root,
  path: "/journal",
  validateSearch: (s: Record<string, unknown>): { tab?: "discussions" } => (s.tab === "discussions" ? { tab: "discussions" } : {}),
  component: lazyRouteComponent(() => import("./routes/journal/Journal"), "JournalPage"),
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

const notebookPage = createRoute({
  getParentRoute: () => root,
  path: "/journal/$expId/nb",
  validateSearch: (s: Record<string, unknown>): { path?: string } => (typeof s.path === "string" && s.path ? { path: s.path.slice(0, 200) } : {}),
  component: lazyRouteComponent(() => import("./routes/journal/Notebook"), "NotebookPage"),
});

const quizPage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId/papers/$nodeId/quiz",
  component: lazyRouteComponent(() => import("./routes/quiz/Quiz"), "QuizPage"),
});
// Implement (Monaco) is its own chunk, and the editor inside it another.
const implementPage = createRoute({
  getParentRoute: () => root,
  path: "/paths/$pathId/papers/$nodeId/implement",
  component: lazyRouteComponent(() => import("./routes/impl/Implement"), "ImplementPage"),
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
  questionsPage,
  journalPage,
  discussionPage,
  experimentPage,
  notebookPage,
  quizPage,
  implementPage,
  openProblemsPage,
  runsPage,
  review,
  prefs.addChildren([prefsIndex, providers, roles, dataSources, agents, libraryPrefs, readerPrefs, compute, habit]),
]);

export const router = createRouter({ routeTree, defaultPreload: "intent" });

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
