# PaperPath design system

**This is the source of truth for every frontend build.**
- Read it before adding UI.
- Build screens only from the components below.
- When the user asks for a visual or UX change, update this doc in the same change and add an entry
  under "Change log".

Goal: a light, fast, consistent UI. That means one stylesheet, a dozen small components, no web fonts
and no UI kit. The shell bundle should stay around 150 KB gzipped (152 KB at M1, including the Library).
Heavy features are lazy route chunks: the Reader (pdf.js, ~200 KB gzipped plus its worker) loads only on
`/read/*`.

## 1. Tokens (`frontend/src/styles.css`)
Colors are CSS variables on `:root`, redefined for dark mode under `prefers-color-scheme: dark`
(unless `data-theme="light"`) and under `[data-theme="dark"]`. Tailwind reads them through
`@theme inline`, so you write `bg-surface text-muted border-line` and never raw hex.

| token | use |
|---|---|
| `--bg` / `--surface` / `--surface-2` | page / cards / hover, selected and subtle fills |
| `--line` | borders and dividers |
| `--fg` / `--muted` | body text / secondary text |
| `--accent` (+ `-fg`, `-weak`) | primary action, links, active nav, "default" |
| `--good`, `--warn`, `--bad` (+ `-weak`) | status only (✓ / limited or risky / ✗). Never decoration |
| `--flame` | the streak mark (logo dot; M4 streak) |
| `--code-bg` / `--code-fg` | prompts, logs, code |
| `--h-control` 34px / `--h-control-sm` 28px | the height of **every** button, input and select |
| `--radius-control` 7px / `--radius-card` 10px | control and card corners |
| `--hl-key` `--hl-confusing` `--hl-method` `--hl-result` `--hl-question` | default highlight tag colours (the user's tags live in prefs and may differ) |
| `--reader-bg` / `--reader-bg-sepia` / `--reader-bg-dark` | the backdrop behind PDF pages, per reader theme |

**Type.**
- UI font: IBM Plex Sans if installed, else the system stack. Paper titles: Source Serif 4, else
  Georgia. Mono: IBM Plex Mono, else ui-monospace. Nothing is fetched.
- Sizes: body 14, h1 22/600, h2 16/600, h3 14/600, meta 13 and 12, `.label` 11 uppercase, pills 11.5.

**Spacing.**
- Page sections are 20px apart (`.wrap`).
- Inside a card: 12px (`gap-3`); in list rows: 4–6px.
- Between controls in a row: 8px (`gap-2`); between small action buttons: 6px.
- Page padding is 24px, or 16px under 760px.

## 2. Alignment rules (the misalignment fixes)
1. **One control height.** Buttons, inputs and selects all use `--h-control` (sm buttons use
   `--h-control-sm`). Never set vertical padding on a control: set height.
2. **Rows of controls are a `Toolbar`.** It is always `items-center` and wraps. Never use
   `items-end`/`items-start` to fake alignment.
3. **A label goes above its control, in `Field`.** Never put a label inline with a row of buttons.
   Put the label on the `Field` and the row in a `Toolbar` inside it, as in the Spike B topic picker.
4. **Card title rows are a `CardHeader`.** The title and badges sit on the left, actions on the right,
   centred on one line, and they wrap on narrow screens. Status that can be long (test results) goes
   on its own line below, never squeezed into the title row.
5. **Tables top-align cells.** In rows that contain controls, wrap text cells in `.cell-line`, so the
   text centres on the first control's line rather than on the whole cell.
6. **Grid sidebars don't stretch.** A side list next to taller content gets `self-start`.
7. **Long pills wrap** (`Pill wrap`). Short ones stay on one line.
8. Narrow screens (<640px): drop the "notes" columns (`hidden sm:table-cell`), stack the card
   header actions under the title, and keep the page from scrolling sideways (checked at 390px).

## 3. Components (`frontend/src/components`)
| component | file | use for |
|---|---|---|
| `Page` | `ui/page.tsx` | every page: h1, optional badges and subtitle, `narrow` for 960px forms |
| `TabNav` | `ui/tabs.tsx` | route-backed tabs (typed routes) |
| `Card`, `CardHeader`, `Label` | `ui/card.tsx` | the one surface; `dashed` = placeholder, `tight` = list row |
| `Callout` | `ui/callout.tsx` | a sentence-long notice: `info` (empty states), `good` (something finished: a live install), `warn` (keyless S2, subscription terms, no default), `bad` |
| `PipResult` | `journal/PipResult.tsx` | a live install's output in a notebook cell: a `.nb-pip-run` spinner line while the cell runs, then one `.nb-pip` row per package (`data-tone` good / warn / bad, ✓ ⚠ ✗); a restart row carries the one Restart button |
| `Toolbar` | `ui/toolbar.tsx` | any row of buttons, selects or pills; `end` for form footers |
| `Button` | `ui/button.tsx` | `default` / `primary` (one per area) / `ghost` (secondary row actions) / `danger` (remove); `md` / `sm` |
| `Field`, `CheckboxField`, `ErrorText` | `ui/field.tsx` | every form control; inline and server errors (`role=alert`) |
| `Pill`, `BusyPill` | `ui/pill.tsx` | short status. Tones: `neutral`, `good`, `warn`, `bad`, `acc` (default/selected). `outline` (M18): the tone's colour on the surface with a 1px ring (`.pill-outline`): a suggested primary, "→ n paths" |
| `CodeBlock` | `ui/code.tsx` | prompts, logs (`scroll muted`) |
| `QueryState` | `ui/state.tsx` | Loading… / error gate around a query |
| `ComingSoon`, `SoonPanel` | `coming-soon.tsx` | a later-milestone placeholder, as a page or inside a tab. The milestone must match `docs/PLAN.md` §16 |
| `Toaster`, `useToast` | `toast.tsx` | one-line confirmations ("Provider saved") |
| `TermsWarning`, `SubscriptionPill` | `routes/prefs/terms.tsx` | subscription-login providers (see §5) |
| `NameInput`, `RenameButton` | `ui/inline-name.tsx` | naming in place: renaming a file or notebook (the workspace pane, the workspace title) and naming a new file or notebook. Enter saves, Esc cancels, leaving the box saves (empty or unchanged cancels); the name before its suffix starts selected; a refusal shows under the box (`role=alert`), which stays open. `RenameButton` is the 14px pencil: shown while its `group` row is pointed at or focused, always on touch screens (`hover:none`), `always` for a title; disabled with the reason as its title |
| `Popover`, `anchorOf` | `ui/popover.tsx` | a floating panel anchored to a rect (selection, citation, button). Flips above when there's no room, Esc and outside click close it, focus returns. Focus goes to a `data-autofocus` child if present (a note editor), else the first control |
| `Menu`, `MenuList`, `MenuItem` | `ui/menu.tsx` | a button that opens a list of actions; arrow keys move. `MenuItem soon="M2"` is disabled and names its milestone, so layouts stay stable as features land |
| `Drawer` | `ui/drawer.tsx` | a right-side panel over the page (paper details, arXiv search). Full width on phones |
| `Modal` | `ui/modal.tsx` | a centred question that needs an answer before going on (M16: "Replace your answers?", "Reopen pass 4?", unlinking a paper whose link has a purpose). Radix Dialog: focus trapped, Esc cancels, focus returns; `initialFocus` = the safe choice (Keep mine, Cancel, Keep linked). min(620px, 100% − 32px), footer buttons at the end |
| `Dropzone` | `ui/dropzone.tsx` | drop PDFs anywhere on a page; shows a dashed outline only while files are dragged |
| `TagSwatch` | `ui/bits.tsx` | a highlight tag's colour dot (+ name); `on` marks the current one |
| `Kbd` | `ui/bits.tsx` | a keyboard key in shortcut hints |
| `ProgressPill` | `ui/bits.tsx` | a running job: stage · percent with a thin bar (parse, download) |
| `EmptyState` | `ui/bits.tsx` | first-run state: what this is, plus the one or two ways to start |
| `Segmented` | `ui/bits.tsx` | a one-of-N filter or setting (library status, reader theme); buttons with `aria-pressed` |
| `PickList` | `ui/bits.tsx` | a column of choices (M18), one bordered control-radius button each: label left, a muted note right ("primary", a year, "38 citing papers", a mastery %); `picked` marks one (`aria-pressed`, accent border on `accent-weak`). The Extend pickers (stage, concept, paper) and expand's suggested topics |
| `SkeletonRows` | `ui/bits.tsx` | placeholder rows while a list loads (M18, lifted from pass 4's `.mech-skel`): `count` `.skel-row`s of `lines` pulsing bars, still under reduced motion; `card` gives the card radius (pass 4's mechanism cards) |
| `Markdown` | `ai/markdown.tsx` | model-written text: GFM + KaTeX math (`.md` styles). `answerRefs` (pass reviews only) turns `[[A2]]` / `[[pass]]` markers into `AnswerChip`s (never in code or math; unknown numbers dropped; consecutive identical chips collapse) or strips them when the thread has no numbering; `StreamingText` then holds back a marker still arriving. Never renders raw HTML or loads an image (a model-written image shows as `[Image not loaded · host]`, a link); links open in a new tab with `noopener`. The renderer is a lazy chunk (plain text shows for the moment it loads); `preloadMarkdown()` warms it once asking is possible |
| `StreamingText` | `ai/markdown.tsx` | an answer while it arrives: Markdown so far + an accent caret, "Thinking…" before the first word; `aria-busy` while streaming, announced once complete |
| `RefChip` | `ai/refchip.tsx` | a "read this" chip under an answer (`section` / `paper` / `concept`). A button when it does something (a concept chip opens the concept card); otherwise an inert chip whose tooltip says why |
| `StepLog` | `path/StepLog.tsx` | a background build's steps (`.steps`/`.step`): spinner, ok or error icon, bold numbered label, mono detail line; steps not reached yet are hidden; a `footer` for the next action (Review draft, Retry, Stop) |
| `MiniSpine` | `path/bits.tsx` | one square per spine paper on a path card: done (green), reading/available (accent), locked (grey) |
| `ScoreRows` | `path/bits.tsx` | a selection-score breakdown: label ×weight, bar, value; a weight the source can't supply shows `n/a` and says why in its tooltip |
| `ConceptDrawer`, `useConceptCard` | `path/ConceptDrawer.tsx` | the concept card, mounted once in the shell; anything (path chips, concept map, Ask chips) opens it with `useConceptCard.open({id} \| {name})` |
| `SpineGraph`, `CitationGraph`, `ConceptMap` | `routes/paths/graphs/` | the path views: our own SVG over pure layout helpers (`layout.ts`: dagre, a year axis that compresses empty years, a deterministic d3-force run). Nodes are `role=button`, Tab-focusable, Enter selects; the box scrolls sideways, the page never does |
| `PaperSteps` | `path/PaperSteps.tsx` | a path paper's stepper Read › Quiz (`.psteps`); for a primary paper `PrimarySteps` Passes n/5 › Quiz › Finish. Done steps get a check, the current one `aria-current="step"`. Inside a `.stepsrow` with `ReproduceChip` after it, never inside the › sequence. In the reader header, the wide passes header, the quiz page and Guided reproduction |
| `ReproduceChip`, `ReproduceCard` | `path/Reproduce.tsx` | the optional Reproduce goal (M16): a dashed chip "Reproduce · optional" (solid accent "· active", good "✓ Reproduced", `.repchip[data-s]`) that opens the card; the card "Going further: Reproduce" (Set a goal; the goal's experiments with status and code pills; Guided reproduction k/K · Open; Start a reproduction experiment; Mark reproduced… with a one-line note; Remove goal; Reopen). In the reader's Then cards and under the wide view's rail (after the pass card at ≤760px) |
| `ChooseMechanism`, `MechCard`, `ReplaceDialog`, `Pass4Code`, `CodePill`, `ReopenConfirm`, `codeGate` | `path/Pass4.tsx` | pass 4 (M16), in the accordion and the wide view. Choose a mechanism (`.choose`; `.soft` when the learner's answers came first): empty, running (three `SkeletonRows card` + Stop), 2–3 `.mech` cards (name, what, why, "↳ question" `.mech-chip`s that flash that answer, Smallest experiment · ~h, Done when, a `.page-chip` with the quote as its title or a dashed "no page", Use this), chosen (Change), failed (Try again), no model (disabled + Preferences link). Use this over different words opens `ReplaceDialog`; Replace toasts "Answers replaced · Undo". `Pass4Code`: experiments linked as pass 4's (`.exp-row`: title, status `Pill`, `CodePill`, Open, Not pass 4's), Start an experiment (the journal drawer, prefilled), the collapsed "Experiments on this paper (n)" with Use for pass 4 / Count toward Reproduce. `codeGate` disables Mark done with the reason until code ran (primary papers); a pass 4 done before M16 asks before Reopen |
| `Ring`, `Heatmap`, `Sparkline`, `FlameMark` | `routes/today/Today.tsx` | Today's focus-points ring (`ringDash`), 26-week heatmap (`heatColumns`; `data-l` 0–4, `f` = freeze day, outlined), the goal-trend line (`sparkPath`) and the streak flame (grey at 0). Pure helpers in `lib/learn.ts`, unit-tested |
| `Flashcard` | `routes/review/Review.tsx` | one review card: source line with an "open p.N" link, serif front (`.flash`), answer box → Check → the back (`.fb`), the agent's grade and suggestion, four `.rate` buttons with their intervals; the suggestion is outlined (`.sugg`) |
| `Composer` | `ai/composer.tsx` | the message box for a conversation: Enter sends, Shift+Enter is a newline, grows to 160px; turns into Stop while an answer runs; disabled with the reason as placeholder. `header` sits above the box (`.composer-header`; the box is `aria-describedby` it: a pass review's "Replying about", `.composer-about`), `footer` under it. `prefill` `{text, nonce}` appends text on a new line to the draft (never replaces it), focuses, caret at the end; empty text only focuses |
| `CodeEditor` | `impl/CodeEditor.tsx` | Monaco, bundled locally (lazy chunk, no CDN): Python highlighting, one model per file path (undo survives tab switches), follows the app theme, `readOnly` with a message for locked files. Only the Implement page loads it |
| `EnvConfirm` | `impl/EnvConfirm.tsx` | the one confirmation before code runs: pinned packages (off-list ones flagged), download estimate, the env folder, the "isn't a security sandbox" sentence, Install → live uv log → Stop |
| `DatasetPicker` | `impl/DatasetPicker.tsx` | inline (a level waiting for data) or in a `Drawer`: dataset, split, samples, seed, classes; the estimate says download size, subset size and that a subset is an index, not a copy; gated sets show their terms and Attach folder |
| `RunnerPicker`, `PaidConfirmDrawer`, `RemoteStatus`, `usableRunners` | `impl/RunnerPicker.tsx` | where an exercise runs: a ghost `Menu` in the run bar (Local, SSH hosts, RunPod, Modal; Modal disabled for level 3 with the reason; "Manage runners" link); a first-use `Drawer` listing exactly what is uploaded; **the one paid-run confirmation** for RunPod and Modal, levels and experiments (rate per second and hour, longest run, at most, per-run limit, this month, what closing PaperPath does, the rates' date; refusal reason disables Start); a one-line status for a remote run (host, or provider · GPU · cost so far · stops by) |
| `AddFilesButton`, `AddFilesDrawer` | `volumes/AddFiles.tsx` | adding files to a volume (M9c §c.12), the one panel for Runs → Volumes and an experiment's Volumes card: Choose files… / Choose a folder… (the Mac's own picker, only when `desktop`) or drop files and folders; the picked list with ✕; "Put them in"; Unzip only when a zip is picked; the summary (vN+1 = vN plus k files, size against the space set aside, name clashes replace, names left out, versions pruned); Save as vN+1 → progress (Close keeps it going, Stop) → the outcome. The button is disabled with the reason while a run or notebook writes the volume |
| `ExperimentVolumes`, `RunVolumes` | `volumes/ExperimentVolumes.tsx` | volumes (M9c-1): an experiment's attached volumes (mono name, `Segmented` Read-only / Read-write, detach ×, size · what that mode does · the env var), "+ Attach…" as a ghost `Menu` with "Manage volumes"; on each run a sync line per attachment (a dot: pulsing accent while a read-write one syncs, good, warn = partial, bad = failed; text from `syncText`), and on an ended run Continue from &lt;volume&gt; v&lt;n&gt; (shown as a callout on the Run card until the next run) and Keep outputs as a volume (an inline name form) |
| `FilePane` | `journal/FilePane.tsx` | the experiment workspace's file pane (M9a §9.11), Colab-style: "Files" with + File / + Notebook (`NameInput`) and « (hide, also ⌘B); Experiment (a `cwd` pill) and Volumes (each attached volume: rw/ro · vN, newest version, the "a running kernel keeps the version it started with" line) sections; folders collapsed, opened one level at a time, 200 per page with "Show more"; rows 28px mono, run-written ones muted, the open one `accent-weak`. Each row's ⋯ (shown on hover/focus, always on touch) and right-click open one `Popover` + `MenuList`: Copy path for code (the code path under it; "this Mac only" when runs and remote kernels don't get the file), Copy full path on this Mac, Open, Rename (off with "Stop its kernel first"), Show in Finder; a volume row: Copy path for code (`os.environ[...]`), Add files… (`AddFilesDrawer`), Show in Finder. "+ Attach a volume…" is `AttachVolumeMenu`. At ≤760px it is a left drawer over a scrim that closes on pick |
| `TextFile`, `ImageView`, `OtherCard`, `ReadOnlyBanner` | `journal/FileView.tsx` | what the workspace shows for one file: text in `CodeEditor` (saved 600 ms after typing, one save at a time, sent on leaving the file or before a rename or Run), read-only with a `warn-weak` banner saying why (written by runs / a saved version of a volume) and the same words as Monaco's read-only message; an image from a blob URL (fetched with the token), captioned path · size; anything else (or over the cap) a `Card` with In code / On this Mac paths, Copy path for code and Show in Finder |
| `AttachVolumeMenu`, `useExperimentVolumes` | `volumes/ExperimentVolumes.tsx` | the one "+ Attach…" control (the Volumes card and the workspace pane): a ghost `Menu` of unattached volumes (attached read-only), "Manage volumes" |
| `MachinePicker`, `useMachineQuote` | `impl/MachinePicker.tsx` | **the one machine picker** (M9a-4) for a paid run, in the Start experiment drawer ("Where it runs"), the Run card's Change drawer, the paid-run confirmation and Compute's default machine. Modal: GPU (each with its own rate), CPU cores and memory as limits, and the price split "GPU + CPU and memory up to = up to" with what the reservation costs; RunPod: a `Segmented` GPU pod / CPU pod, then cloud `Segmented`, "hide none free", GPU count and a scrolling `radiogroup` of live GPUs (memory, availability, price), or CPU type, vCPUs and the memory that follows. Every number comes from the server (`/runners/{provider}/quote`, or the estimate passed in) |
| `SshRunners`, `RunpodRunner` | `routes/prefs/RemoteRunners.tsx` | Compute's SSH hosts (add/edit form, Test with what was found, Make default, Remove with an inline confirm) and RunPod (write-only key with a hint, prices, budget, monthly cap, leftover-pod check and notice) |
| debate (`.debate`, `.turn`, `.turn.me`) | `routes/paths/OpenProblems.tsx` | a two-party exchange: the learner right-aligned on `--surface-2` (plain text), the other party left on `--surface` (Markdown), each under a small uppercase "You" / "Opponent" |
| rubric (`.rubric`) | `routes/paths/OpenProblems.tsx` | an assessment row per criterion: label, `ScoreDots` out of 5, one-line reason; reasons wrap under the dots on phones |
| `ScoreDots` | `ui/bits.tsx` | a score as dots (`.dots`, accent = earned): `n` of `of`, spoken "n of of". The open-problem rubric (of 5) and the pass scorecard (of 4) |
| `Scorecard`, `useScoreAgain` | `path/Scorecard.tsx` | a pass's score (M14) at the top of its review thread, inside the thread's scroll area (`.score`): "7.5 / 10", "Pass 1 · 3 of 4 answered", Score again (off with "Answers haven't changed since this score" until the answers change or the score failed), Show/Hide details (expanded the first time a score is shown). Per question (`.score-q`): `ScoreDots` of 4 or "not scored", the question, the anchor word; ✓ right / ✗ wrong / ○ missing points (`.score-pt`, plain text) with page chips (`.score-page`, the paper's words as the ✓ chip's title; "no page" dashed when a quote wasn't found); "What you might be missing" (`.score-miss`). Banners (`.score-banner`): stale, rescored since the review started, an earlier PDF; failed (`.bad`) with Retry. Running, no-grader and no-score states. Score again waits for answer saves (`answerSavesLanded`). M14b: `Trend` in the done header (the pass's last five done scores, "4.4 → 5.0", `.score-trend`; a change in the questions breaks the line and reads "· questions changed ·"; the SVG is `aria-hidden`, sr-only "Scores: 4.4, then 5.0"); `onDisagree` (only when a thread hosts the card) puts a ghost "I disagree" on each point (`.score-disagree`, shown on hover/focus, always on touch). `ScoreBadge` / `scoreWords`: a pass's latest done score beside its name (`.score-badge`, `data-stale` muted and dotted with "Answers changed since this score"), in the wide view's rail (the words in the button's name) and the reader's pass rows (sr-only words) |
| `AnswerChip` | `ai/answerchip.tsx` | in a pass review, before a reviewer's paragraph about one answer (`.answer-chip`): "On your answer to: **question**" (ellipsised; the accessible name is the whole question), "On the whole pass". Hover/focus shows an excerpt of the learner's current answer; a tap opens it with "Show my answer"; a click calls the thread's `onOpen` (wide view: the box scrolls into view and flashes, `.answer-flash`; reader: the answer read-only with Open in the wide view). Made by `Markdown`'s `answerRefs` from `[[A2]]` markers (`lib/answerRefs.ts`). M14b: the excerpt offers "Reply about this" (`refs.onReply`); `variant="static"` is the same chip as words, not a button (`.answer-chip.static`): the composer's "Replying about" and a linked reply's turn |
| `BackBar` | `ui/bits.tsx` | the way back after stepping aside from a conversation (`.backbar`, sticky, `accent-weak`, a ghost "← …" button): "Back to the discussion" (the wide view's drawer making way for an answer box), "Back to Pass N review" (the reader's Edit answer) |
| `PrimaryControl`, `PassDots` | `path/Primary.tsx` | the one primary control, on one line, everywhere a paper sits on a path (list row, detail card, reader header, wide view): suggested → an `acc` `Pill outline` "Suggested" (the reason as its title) + Mark primary + Dismiss; otherwise a star toggle (`.primary-on` when pressed, `aria-pressed`). `full` adds "Clear my choice" after a dismissal. `PassDots`: five `.pdots` (done green, started accent, open ring) with a spoken label |
| `AnswerBox`, `PassAccordion`, `PassActions`, `DimensionsEditor` | `path/Passes.tsx` | the five passes, shared by the reader's Passes tab and the wide view: an answer saves after a pause and on blur; selecting text in it pops → Question / → Experiment idea; each pass is a `.pass-box` `<details>` with a `.pnum` circle and a status pill, then Discuss this pass / Mark done. Dimensions are `.dim-row`s (name and question, answer, Edit / Remove); suggestions are `.dim-row.sugg` with Keep / Skip. `showAnswerBox(paperId, key, focus)`: the one scroll + flash (+ focus, not on phones) of an answer box, for the wide view's answer chips and the reader's Edit answer |
| `WeekBars` | `ui/weekbars.tsx` | done per week (M15), oldest first: `lg` (44px, an axis "12 weeks ago" … "this week", the current week outlined dashed because it isn't over) on a path's Experiments card, `sm` (16px, no axis) in Today's per-path table. A zero week is a baseline tick (`data-zero`); one `role=img` with every value in its label |
| `ExperimentChip`, `EXPERIMENT_TONE` | `journal/ExperimentChip.tsx` | an experiment as a `Pill` linking to it: stored status as tone (done good, running accent, planned neutral, dropped neutral and struck through), "title · status" or a `note` ("done (time not recorded)"); `asStatic` drops the link |
| `useFocusBeat`, `useFocusOn`, `shouldBeat` | `lib/focusBeat.ts` | **the one idle rule** for timed surfaces (M15): a beat every 15 s while the tab is visible, focused and had input in the last minute (document listeners, capture + passive, so nested scrollers count). The reader sends its progress PUT on it; the wide view, an experiment, its workspace and a discussion `useFocusOn({paper_id \| experiment_id \| discussion_id})` → `POST /focus` |
| `LearningSpeedCard`, `TrendTable` | `speed/LearningSpeedCard.tsx`, `speed/TrendTable.tsx` | Today's Learning speed (M15): the top line (the most recent pass in progress, "+N more"), per-pass bars per paper, the pass trend table (values under 3, a median at 3, first 3 → latest 3 from 4, green when faster; a partial pass is "reading only" and struck out of the numbers; "no time recorded" for a pass with no slots), an Active hours / Elapsed days `Segmented` that switches every number, then the Experiments section (segments Started coding → First run → Done) and the per-path table (`WeekBars sm`, a "No path" row last). Every span goes through `formatSpan` (lib/speed.ts) |
| `PassTimeline`, `paperTimeLine` | `speed/PassTimeline.tsx` | a paper's five passes on the wide view above the pass card: done passes as bars with their active time, the current one dashed to now with "so far", open ones "not started", a partial one "reading only", "no time recorded"; `paperTimeLine` is the one-line summary under the title ("Done in …" / "… so far") |
| `MilestoneStrip` | `speed/MilestoneStrip.tsx` | an experiment's three milestones under its header: Started coding · First run · Done, each on / off / unknown (`data-state`), "edited outside the app" for an approximate start, "notebook cell" / "command run", the segment times between them ("so far" while open, "active from …" when recording began mid-segment), dropped marked `data-dropped` |
| `PathExperiments` | `path/PathExperiments.tsx` | a path's Experiments card (M15, M18): counts by stored status (done, running; planned and dropped minor), "k of n papers have one", `WeekBars lg`, the comparison sentence, and "See them by paper in the List view →" (`onShowList`: the view switches to List and the table scrolls into view). No per-paper rows: those are the paper table's Experiments column |
| `PaperTable`, `ExperimentsCell` | `path/PaperTable.tsx` | the path's one paper table, the List view (M18): #, Paper (serif, ≥220px), Stage, Score (from `sm`), Primary, Status, and Experiments when not a draft; rows `path-row-<paper_id>`, a click selects. `ExperimentsCell` (`xp-paper-<paper_id>`): `ExperimentChip`s, a finished paper with none gets the warn "no experiment" + New experiment (the one `StartExperimentDrawer`, the paper and path attached), `ExpandedChip`, and muted "none yet" only when the cell is otherwise empty (nothing while loading). Clicks inside never select the row. Same `usePathExperiments` query as the card (`enabled: false` on a draft). The table scrolls inside its card |
| `ExpandDrawer`, `ExpandedChip`, `ExpandBadge`, `expandedLabel` | `path/Expand.tsx` | expanding a path from one paper (M18). `ExpandDrawer`, mounted once on the path page: "Toward what?" `Field` (3–200 chars, autofocus), "Topics of the papers citing it" (`PickList`; loading `SkeletonRows` + a sentence; unreachable / none / unknown sentences; hidden on a Semantic Scholar path), a `surface-2` "What gets built" block (title, the lineage rule, the totals at once from the database, then "Found so far…" from the preview), warn `Callout`s for few and nothing, `ErrorText` `expand-error`, Build path (never waits for suggestions or the preview) and Cancel. `ExpandedChip`: an `acc` `Pill outline` "→ n paths" with `data-count` (a label). `ExpandBadge`: the same as an SVG pill (`.xbadge`) on a graph node's top border. `expandedLabel(n)` is the one wording |
| `ExperimentGraph`, `ExperimentGraphCard`, `outlineRows` | `journal/ExperimentGraph.tsx` | the experiment graph (M17), the one drawing for every view: an SVG laid out by `dagLayout` (`routes/paths/graphs/layout.ts`; generations left → right), 196×32 `.enode` pills with a status circle (done good, running accent, planned and dropped muted), `.eedge` curves. The current experiment is `.here` (accent border, bold, a "this" tag, `aria-current="page"`, not a link); a removed one is `.del` (dashed, struck through, "(removed)", not a link) and so are the edges out of it. Other nodes are `role=link`, Tab-focusable, Enter opens. At most 60 per family, then "and N more". At ≤640px an outline instead: each experiment under its first parent (↳), "also from …" for its other parents, status `Pill`s, the current row bold with an `acc` "this" `Pill`. `ExperimentGraphCard`: a `Card` with the heading, a `Segmented` "What to show" (Whole family · n / Its line only · n), an action slot and a line saying which set is drawn |
| `TreeDir`, `TreeRow` | `journal/FileTree.tsx` | **the one file tree** (M17): a folder paged 200 at a time through `workspace.tree` / `volTree` ("Show more", "Empty"), open folders listing theirs below, and the 28px mono row (indent, chevron, optional lead, icon, name, marks, trailing slot). `FilePane` draws its rows with ⋯ menus; the fork drawer draws them with tri-state checkboxes |
| `StartFrom`, `TickTree`, `Clashes`, `Requirements`, `Volumes`, `Notebooks`, `useFork` | `journal/ForkFrom.tsx` | forking in the Start experiment drawer (M17): "Start from" (up to four parents from a search, already-picked ones greyed), a bordered block per parent (link, status `Pill`, "N files · size", collapse, ×) over its `TickTree` (run-written folders greyed "made by runs, not copied"; `requirements.txt` fixed "merged below"); "Same name" cards (warn border until resolved; radios Use the one from X / Keep both: rename … with a prefilled mono box checked as you type / Leave out; main.py defaults to the first parent; "identical in both" needs nothing); `requirements.txt` as a `bg-code` list with conflicts as `warn-weak` rows and pin radios + edit…; inherited volumes with a checkbox and `Segmented` Read-only / Read-write (read-only by default; read-write warns "Both experiments write the same volume."); Notebooks with Clear outputs and the notebooks kept as bytes. Ticks are rules (`lib/forkTicks.ts`), the plan comes from the server, debounced |
| `SourceMarks`, `sourceLine` | `journal/FilePane.tsx` | a copied file's provenance (M17): a 12px `GitFork` glyph after the name (its label "From X · path"), a 6px warn dot when it changed since the fork; the same words in the pane row's tooltip and ⋯ menu (with Open the source, disabled with the reason when the source is removed or gone), the workspace header and the experiment page's Files card |

Rules:
- New patterns become a component here first, then get used. No `className="card …"` in a screen
  (`<ul className="card">` for a semantic list is the one allowed exception).
- No hand-rolled `<pre>`, no `.label` spans outside `Label`, no raw warning `div`s.
- Icons come from lucide-react at 16px, stroke 1.6, and only in nav and buttons.
- Copy is short and plain. Errors say what happened and what to do, and never show a raw exception
  class when we can say it better.

## 4. Screen patterns
- **List of things you configure** (providers): one `Card` per item, with a `CardHeader` (name, `default`
  and risk pills, then actions), a muted description line, and a status line.
- **Settings group** (data sources): a `Card` with role `region`, a `CardHeader` (title + set/not-set
  pill), an explanation paragraph, a `Field`, then a `Toolbar` of actions and the result pill.
- **Routing table** (roles): a `Card` with a table; label · select + status pills · notes.
- **Long job** (Spike B, M3 path builds): a controls `Card` → a `StepLog` card (live, `aria-live`; a
  failed step carries its one-sentence reason, and Retry says finished model steps are reused; Stop
  while running) → the result's next action.
- **Graph workspace** (path page): header (breadcrumb + built-from line, h1 + status pill, a counts
  line; Extend / Rebuild / the one primary action on the right) → a warn `Callout` banner while it's a
  draft (what you can do, plus its actions) → a `Segmented` view switch → a two-column layout: the graph
  box (stage bands, solid spine, dashed branches, legend) with "Why weren't these included?" below it,
  and a 340px sticky detail `Card` (stage · role label, status pill, serif title, meta, why / focus /
  skip, `ScoreRows`, concept chips, implementability with Change, then Read / Quiz / Reproduce with
  later milestones disabled and named). Stacks to one column under 1100px.
- **Path page, one table and expanding** (M18): the List view is the one paper table (`PaperTable`, with the
  Experiments column); the Experiments card links to it. On an active path the detail card's toolbar ends
  with "Expand from this paper…" (`node-expand`), and Extend… has "From one paper…" (hint "toward a topic")
  after "Go deeper on a stage…", which opens a `PickList` drawer (primary papers first) and then the same
  `ExpandDrawer`. `useBuilderGate` disables the whole Extend trigger and Expand with the reason as their
  title; the detail card says it as a muted line linking to Preferences. A paper with expansions shows
  `ExpandedChip` in its row, `ExpandBadge` on its graph node (and ", expanded into n paths" in the node's
  label), and an "Expanded" `surface-2` list in its detail card (each child linked, its status or "k of n
  done"; failed ones listed in bad, out of the count). On the child, the lineage line reads "Expanded from
  <seed> in <parent> · toward **<direction>**", the seed linking to `/paths/<parent>?node=<node>` (the
  path route's validated `node` search param selects it); a removed seed or a deleted parent is said so.
  The breadcrumb's built-from phrase is the server's whole phrase ("expanded from a paper").
- **Collection** (Library): `Page` → a `Toolbar` (search grows, sort `select`, one primary `Menu` for
  "Add") → a `Segmented` status filter with counts → a list of `Card tight` rows. Each row: a `CardHeader`
  (serif title as a button that opens the details `Drawer`; actions on the right: the one action the row
  needs now, then a ghost Remove that asks inline), a muted meta line, then a status line of pills
  (`ProgressPill` while a job runs). Empty → `EmptyState`. The whole page is a `Dropzone`.
- **Destructive action in a row**: the ghost button turns into `danger` Remove + ghost Keep, with one
  muted sentence saying exactly what is and isn't deleted. No browser `confirm()`.
- **Full-screen tool** (Reader): no `Page` padding. A two-row header: back link, serif title (truncates),
  document actions on the right; then a wrapping row of tool groups (pages, zoom, find, tool, theme).
  The work area fills the rest, with a 340px right panel using `.tabs` (later-milestone tabs shown
  disabled with their milestone in the tooltip). Popovers for selection, annotation and citation.
- **AI answer** (Explain popover, thread turns): `StreamingText` → `RefChip`s → a `Toolbar` with the
  one next step (Stop while running, then **Continue in thread**) and a muted "Answered by provider ·
  model" on the right. Failures are one `ErrorText` sentence; a stopped answer says "Stopped." (in a
  thread: "This answer wasn't saved"). The question side of a thread is an accent-weak bubble on the
  right, quoting the passage in the paper serif.
- **Quiz page**: breadcrumb + `PaperSteps` → label, h1 (the paper's title), "N questions · required to
  unlock … · pass mark 70%" → after submit a score `Pill` and a result `Card` (what happened to this
  paper and the next one, points, cards added; Retake / Back to path / the one primary Next) → one
  `Card` per question (`.qnum` mono label, concept · page on the right, `.opt` radio rows; after
  submit right/wrong rows and an `.fb` feedback block with a page link and the model answer).
  States: none (Write the quiz now / Keep reading), generating (`BusyPill`, updates by itself), failed
  (bad `Callout` with the sentence and Retry).
- **Review queue**: a 680px column: label + "N cards due" h1, session pill → one `Flashcard` → a muted
  line on where cards come from. Empty → `EmptyState` saying when the next card is due.
- **Home dashboard** (Today): date h1, one sentence on points to go and the one primary Continue → a
  three-column row (streak, points ring + legend + "Why is today's goal N?" `details`, heatmap) → a
  two-column row (current path, due today with a quick build box). Rows stack under 1100px / 760px.
- **Conversation panel** (Threads tab): list of threads (title, page, answer count, date) with a
  `Composer` at the bottom for whole-paper questions; a thread view with a back button, title, ghost
  rename and inline delete (Delete + Keep, one sentence on what goes), "Go to the passage", the turns,
  and a `Composer`.

- **Guided reproduction** (`routes/reproduce/Reproduce.tsx`, `/paths/:p/papers/:n/reproduce`, M16; M5's
  engine): a full-width shell under the paper header. Top bar: "← Reproduce goal" (the wide view's card),
  "Guided reproduction · optional", title, `PaperSteps` at reproduce, level pills (`.lvl`: done green, assisted labelled, locked off).
  Below, a three-column grid (`.impl`, 300 / 1fr / 380): spec, checklist, the paper's passage and the
  environment line on the left; file tabs (`.ftabs`; tests locked with a padlock, earlier levels' files
  labelled) over `CodeEditor` with Autosave · Reset file in the middle; Tests / Console / TensorBoard /
  Hints on the right. The run bar (Dataset, Runner, save state, Train, Run tests ↔ Stop) sits above. A
  level that isn't ready shows one card in place of the grid (writing, confirm env, pick data, failed +
  Retry). Under 1180px the right column moves below; under 760px it all stacks.
- **Preferences → Compute**: Local (device, environments, disk use, Test, Clean, Make default when
  another runner is the default), then SSH hosts (one bordered row per host with its last Test), then
  RunPod (settings form; the month's spend against the cap as a pill).
- **Open problems** (`/paths/:id/open-problems`, 960px): breadcrumb to the path, h1, one sentence on
  the stage. Locked → an info `Callout` naming how many spine papers are left and the next one. Then
  the answer card (the question in 15px, a textarea, Start off until a few sentences are written), the
  debate with a reply card (Reply, I'm done, "Turn n of at most 8"; Reply becomes Stop while the opponent writes, and Ask again shows when the last message is unanswered), the assessment card, and the
  sourced list ("What the papers say is open", one card per problem: statement, why it's hard, named
  in / attacked by, "you didn't raise this", Build a path for this problem).
- **Runs** (`/runs`): `Page` with one spend badge per paid provider; one table (when, what: an exercise
  link or an "experiment" pill and link, tests/train/command, runner, result pill, time, cost; Stop on
  live rows), scrolling sideways inside its card on phones.
- **Path lineage**: under the path header, "Extended from <parent> · <kind>" and "Extensions: …" as
  muted text with accent links. Extend… is a `Menu` (fresh papers, a deeper stage…, a weak concept…,
  from an open problem); the two "…" items pick in a `Drawer`. The last stage is a card after the
  graph: "Stage n: Open problems", spine papers to go or "open".

- **Passes** (M7): the reader's panel tabs are Notes, Outline, Threads, Passes (no disabled tabs). The
  Passes tab opens with a `Callout` (primary, or why not with the control), the accordion, then "Open
  the wide view". "Discuss this pass" shows its thread inside the tab with ← back to the passes. The wide
  view (`/read/:id/passes?path=&pass=`, M7 §7.8) is a header (back, serif title, dots, control), then a
  **pass rail** (230px card: `.pnum` or ✓, title, "After pass N" on a locked one; the chosen one
  `bg-accent-weak text-accent`, `aria-current`; locked ones `aria-disabled`, still focusable) beside one
  pass card (title and state pill in its header). At ≤760px the rail is a row of numbered chips above the
  card (titles hidden, kept in each chip's `aria-label`). Locks come from `passOrder.ts`, shared with the
  accordion. Pass 2 edits the dimensions (`DimensionsEditor`; `answers={false}` while it's still locked),
  pass 4 has `StartFromPass4` (the journal's Start drawer, prefilled), pass 5 has Export Markdown.
  Discuss in the wide view (§7.9) opens the pass review **beside the pass**: a third column (rail | pass |
  thread, `minmax(320px,400px)`, sticky card with "Discussing pass N · title", Open in the reader, ✕) at
  ≥1200px (`useMediaQuery`), the shared `Drawer` below that. The thread is the reader's `ThreadView` with
  `hideBack` and `onRun` (tracked via the store's `trackRun`, leaving the reader's panel alone); `?thread=&about=`
  in the URL (replace).
- **Path page, primary** (M7): "Accept all suggestions (n)" leads the header toolbar while there are
  suggestions; the meta line counts primary and suggested; the List view has a Primary column; the
  view switch gains Dimensions (primary papers × dimensions; "not yet" in muted italics for gaps).
- **Research** (`/research`, nav after Library, `FlaskConical`; M11): `Page`, then the view `.tabs`
  (Board, Journal, Discussions; `?view=`) with the shared Paper select at the right. Experiment and notebook
  pages (`/journal/$expId…`) and discussions light up Research in the nav.
  - **Board** (`components/research/Board`): kind `Segmented` and a path select (≤220px); four columns
    (Open, which holds exploring items, Testing, Answered, Dropped) on `surface-2` with a count chip, 1 / 2 / 4
    across. A card: checkbox (not on Dropped), the text as a button that opens the item (`?item=`), the quote,
    kind pill and source, the path link when exploring, the latest finding (`VerdictPill` + 3 lines), "Tested
    in …". Ticking shows a sticky selection bar (surface, border, shadow; primary "Test in an experiment").
  - **Item drawer** (`ItemCard`): kind pill and source; the derived stage beside the learner's mark select
    (open/answered/dropped); papers; Extend path / Test in an experiment / Record finding / Discuss / Notes /
    delete; "Tested in"; `FindingList`; discussions.
  - **Journal view**: the M9a layout below, with a Findings filter.
- **Findings** (`FindingDrawer`, `FindingList`, `VerdictPill`): verdict tones from `VERDICT_TONE`
  (supported good, refuted bad, mixed warn, inconclusive neutral); "· answers it" in the pill. The form: About
  (checkboxes when an experiment tests several; one finding per ticked question), Verdict `Segmented`,
  Evidence (run select, only on an experiment), Your words, "This answers the question"; the Save toolbar
  says what's missing.
- **Metrics** (`MetricList`, M11-3): name and value in 12px mono, wrapping; the one display for metrics.
  The finding form's `MetricPicker` ticks which a finding cites (all to start). "Draft from this run" sits
  under Evidence; an unedited draft says so under Your words. "New question from this" is a ghost button
  under each finding; a raised question shows "Raised by a finding (verdict) on “…”".
- **Questions under test** (`QuestionsUnderTest`, top of the experiment's left column): rows with the
  question (opens it on the Board), stage, Record finding, Stop testing, and its findings from this
  experiment; "Record finding…" for several and "+ Add question" in the header. Finished runs offer
  "Record finding…" (run preselected).
- **Test in an experiment** (`StartExperimentDrawer` with `itemIds`): the questions as `.quote-line`s, "Also
  tested in…", then New experiment (the M9a form) or Add to an existing one (`Segmented`, shown only when
  experiments exist).
- **Notebook** (`/journal/$expId/nb?path=`, M9b): breadcrumb, mono h1 with the save status, then the sticky
  `.nbbar` toolbar: the kernel pill (`.kpill` none / starting / idle / busy / lost / unreachable / failed: idle
  good, busy and starting accent, lost and unreachable warn, failed bad), the `.costline` (machine · free, and
  a starting host's step; a paid kernel: "RunPod · RTX A4000 · **$0.29** so far · 3h 20m left · stops after
  30 min idle", the cost counted on the page from the rate), the actions (Run all, Interrupt, Restart, Restart and run all, Push files and Pull
  outputs for a host's kernel, Stop). Below it at most one state `Callout`: the idle countdown with Keep alive,
  "Can't reach <host>" (warn; the kernel may be fine), "didn't start on <host>" with the reason, or lost.
  Under it, the **requirements notice** (`ReqsChanged`, `data-testid=nb-reqs-changed`, `data-state`): new
  packages → info "requirements.txt has N new packages: …" with Install into this kernel (primary) and Stop
  and start; a removed, changed or non-installable line → warn, Stop and start (primary unless the new lines can
  go in, then Install too); installing → info with an inline spinner, uv's last line in mono, and only the
  disabled Install button; waiting behind a running cell → Cancel install; done (only if this page pressed
  Install) → good with a ✕ ghost Dismiss; failed → bad with the reason, Try again and Stop and start. A cell's
  `%pip install` result is a `PipResult` in its outputs; after Restart its restart row turns good ("Kernel
  restarted · X v is in use").
  **Start kernel** is a `Drawer` whose "Where it runs" is a `.runnerseg` (a grid of `aria-pressed` buttons:
  name over a muted one-line note), then an info `Callout` saying where the files live and when it stops.
  Picking a paid machine opens `PaidConfirmDrawer` in **session mode** instead, with the same "Where it runs"
  on top (`lead`): the machine picker, "Stop when idle for" and "Stop at the latest after" selects (deadlines
  the per-run limit can't buy are left out, and the hint says the longest it allows), "It bills while it's on",
  at most = deadline × rate, this month with live sessions, and Start reads "Start for at most $X". Modal's
  machine note reads "paid · output every few seconds", and its drawer opens with an info `Callout` saying
  output arrives in steps of several seconds there and that RunPod, an SSH host or This Mac suit quick cells.
- **Journal entry** (`EntryItem`, `.journal-entry`): a 2px left rule (accent for a run); meta line (time,
  experiment link, paper link, run pill, runner · time · cost); a run's log tail in `.console` with no
  minimum height; the note; Edit / "+ Add what this shows" / Delete (notes only).
- **Experiment** (`/journal/$expId`): breadcrumb, h1 with a status select, Open folder / Export Markdown /
  Remove… (inline confirm); hypothesis; paper pills with × and + Link paper (`PaperSearch`). The
  breadcrumb leads to Research → Journal. Left: Files (file list + lazy `CodeEditor`, autosave, + New file, dropped requirement lines
  in a warn `Callout`), then its journal. Right (360px): Run (command, runner select limited to Local and
  SSH, time limit, `EnvConfirm` with `noun="experiment"` until the env is ready, Run/Stop, live console)
  and Runs. M17: Fork… beside Discuss… opens the drawer as "Fork an experiment" with this experiment as the
  first parent and everything ticked. Under the hypothesis a muted lineage line in the Path lineage style
  ("Forked from A · 4 files, ~~B~~ (removed) · 1 file", "Forks: … / none yet", "see the graph ↓" focusing the
  card's heading); only when it has relatives. Then the `ExperimentGraphCard` (only when it is in the graph)
  with "Open in Research ↗" keeping the scope.
- **Research → Journal graph (M17)**: when any experiment has a parent or a fork, a full-width "Experiment
  graph" card above the timeline: one section per family (newest first, a `Label` "root title · n", "Show
  only this family"), each an `ExperimentGraph`. `/research?view=journal&graph=<exp id>` (`&scope=line`) is
  the focused view: `ExperimentGraphCard` "Graph of <title>" with "Show all families"; Back returns. An id
  not in the graph says "That experiment isn't in the graph." and is replaced away. Experiment cards say
  "fork of <first parent> (+ N)". The graph lives here, not on the Board.
- **Find answers (M12)** (`components/research/Answers.tsx`, `routes/reader/ReadingFor.tsx`): one line on a
  question's card (Board, and each question in the reader's Questions tab), `AnswersLine`: **Find answers**
  (`Button sm` with the search icon; "Find more" once answered; its title says what leaves the computer), a
  `.spin` and the search's step with Show while it runs, then "N possible answers" (a link) with a good `Pill`
  "k may answer" and "· looked …". **Possible answers** is a `Drawer` (`/research?item=<id>&answers=1`): the
  question in a `surface-2` box; while running, the step and a line saying it keeps going if closed; then at
  most one warn `Callout` (similarity only, with the Preferences link; AI ranking failed or some unranked, with
  Retry ranking), groups under `.label` headings (May answer it, Related, Not ranked yet; unlikely behind
  "Show N unlikely"; dismissed behind "Show N dismissed") and a footer line with Search more widely / Search
  again. A candidate (`CandidateCard`) is a bordered `surface` box: serif title, a muted meta line (authors ·
  year · venue · citations), pills (cites X (acc) or wider search; In your library (good) / PDF may be available
  / No PDF found (warn); the likelihood (good/warn/neutral) or "similarity 0.42"; No abstract available), an
  `AI` pill before the reason, the quote as an italic serif line with a 3px accent rule and "— from the
  abstract", then Read now (primary; Open once read) and Not relevant (ghost; a toast with Undo).
  **Reading for your question** is an accent-bordered `accent-weak` box pinned at the top of the reader's
  Questions tab (opened by `?item=`) and beside the no-PDF empty state: the question, where it came from, any
  answer recorded from this paper (`VerdictPill` + words with a good rule), Record answer (the one
  `FindingForm`, with the paper cited and "answers it" ticked), Not relevant and "← Back to possible answers".
  `FindingForm` has a **Paper** field (a removable `Pill`, or "+ Cite a paper" → `PaperSearch`).

- **Learning speed** (M15): Today shows `LearningSpeedCard` after the home grid; the wide view puts the
  paper-time line under the title, `PassTimeline` above the pass card and each pass's time in the rail
  (`.sp-rail-time`); an experiment shows `MilestoneStrip` after its header; a built path (archived ones too)
  shows `PathExperiments` after the `RequirePass` line (after `BuiltOn` when archived). Active time is
  counted in 15 s slots by `useFocusBeat`, never by a component's own timer; numbers are the server's.
  At ≤760px bars wrap under their row's label, trend-table rows stack (label and typical, then each paper),
  the milestone strip stacks, the rail's times hide and the per-path table drops its week bars.

## 5. Product rules expressed in UI
- **AI providers:**
  - **Recommended:** an API key, listed first and pre-selected.
  - **Local:** Ollama.
  - **Claude Code / Codex subscription logins:** listed last as "not recommended". Choosing one shows
    `TermsWarning` (Anthropic's Agent SDK note: no claude.ai login in third-party apps without
    approval). These providers carry a `SubscriptionPill` everywhere, have no "Make default" button
    or checkbox, and can only be routed per role.
- A provider whose last Test was limited, failed or never ran shows that in role routing.
- Everything stays local except calls the user configures. Say so where keys or emails are entered.
- **Reader:**
  - Highlights paint *under* pdf.js's text layer (`.pp-below`, `mix-blend-mode: multiply`) so text stays
    selectable; citation boxes, margin note icons and the area tool sit *above* it (`.pp-above`).
  - Sepia and dark themes filter only the page canvas, so highlight colours stay true.
  - Shortcuts: `j`/`k` page, `h` highlight, `n` note (or toggle Notes), `1`–`8` pick a tag while text is
    selected, `/` find, `a` area tool, `+`/`-` zoom, Esc closes. A hint strip shows the main ones.
  - Actions that arrive later (Add to path) are visible but disabled, and labelled with their milestone.
    Add to review (M4) highlights and makes a card in one step.
  - Explain (`e`) and Ask in thread (`t`) need an AI provider: without one they're disabled, their
    tooltip says why, and the menu shows a "set up an AI provider in Preferences" link. An area ask needs
    a model that reads images; otherwise its buttons are disabled with the model's name and the reason.
  - A thread's pin is an accent icon in the margin (`.pp-thread`), never a highlight, and isn't counted
    or listed in Notes.
  - A question noted from a passage (M13) gets a question mark: `.pp-q`, a faint wash of `--pp-q` (10%, 16%
    on a dark page) with a 1.5 px dotted underline and no blend mode, so highlight colours show through; and
    `.pp-qchip` in the margin ("? N", a tick when every question there is answered). One mark per passage:
    overlapping selections merge (the server groups them). The chip opens the passage card (`PassageCard`):
    every question there as its own row, with Add another question (`q`). Pins are never highlights: not in
    Notes, exports, review cards or counts. "Show question marks on the page" (`QuestionMarksToggle`, a
    `CheckboxField` saved at once) hides them; "Show on page" still flashes a passage (`.pp-qflash`).
  - Margin items go through `layoutMargin` (`reader/geometry.ts`): fixed columns from the page's right edge,
    note icon outermost, then the question chip, then the thread chip (which moves out only on a line that
    has a question chip); items of one column nudge down rather than overlap.
- **Paths:**
  - Nothing is downloaded while a path is a draft: the build log says so, and Finalise is the step that
    queues stage-1 PDFs.
  - Edits that would break reading order are refused with the reason as a sentence naming both papers
    ("… builds on “Fast R-CNN”, which is in stage 2, so it can't come earlier than that.").
  - Every paper left out has a reason sentence and an Add as branch button; a removed paper says "You
    removed it from the path."
  - The model the builder runs on is named under the form with a link to role routing; a subscription
    provider shows its `SubscriptionPill` there too.
  - Extend… shows only on an active path; each child path links back to its parent.
  - A locked paper says what unlocks it ("Unlocks when you finish the quiz on X."). Node colours: done
    green, reading/available accent, needs review / retake amber, locked grey.
  - Concepts are coloured by mastery (weak < 40% red, learning amber, mastered ≥ 70% green, unseen
    grey) with a legend; the concept card shows the bar, the percent and how many answers it rests on.
- **Quizzes and review:**
  - Questions test concepts (why, what if, trade-offs, comparisons), never recall of wording, references,
    figure numbers or exact figures; a question never says "on page N", only its feedback links there.
  - The answer key, model answers and rubrics never reach the page before submit.
  - Every feedback line links to the page it's about. Every miss becomes a review card, and the result
    card says how many.
  - A fail never takes back a completed paper; "require a pass" is a path setting (default in Habit).
  - An empty review answer counts as Again without a model call; the suggested rating is a
    suggestion, the four buttons always work.
- **Streak:** the goal is explained in numbers on request, never just stated. Freeze days are outlined,
  not filled. Notification permission is asked only when the reminder is switched on.
- **Library:** a paper that couldn't be identified is still readable: it stays in Unread/Reading with a
  quiet "Not identified" pill. "Needs attention" is only for failures, missing files and "Is this…?"
  questions.

- **Implementation:**
  - Nothing runs before an explicit Install confirmation that lists the packages and says the runner
    isn't a security sandbox; the same sentence sits under every level's spec.
  - A level is shown only after validation (its tests pass on the reference solution and fail on the
    skeleton). The solution never reaches the page until Show solution is confirmed, which halves the
    points; hints escalate conceptual → line → snippet, three at most.
  - Tests are visible and read-only; failing tests show their docstring and assertion, with Explain.
  - A paper tagged theory (or untagged) disables Reproduce on the path page with the reason, never a dead button.
- **Pass 4 and Reproduce (M16):**
  - Pass 4 is one core mechanism in code. On a primary paper Mark done is disabled, with the reason as its
    title and a one-line note, until a cell or the command ran in an experiment linked as pass 4's; finished
    passes are never reopened by this.
  - Nothing gets a purpose on its own: only Use for pass 4 / Count toward Reproduce / the drawer's prefill.
  - Use this never overwrites the learner's words unasked; an answer still equal to a suggestion says "from
    a suggestion · not scored until you make it yours", and the scorecard says the same.
  - Reproduce is never one of the steps and never gates finishing; it's marked done by hand with a note.
  - Local folders and ports are shown to the user but never in committed screenshots.
- **Runners and cost:**
  - Choosing a remote runner first lists what each run uploads (files, hidden tests, packages, the
    subset) and what never does (keys, notes, papers).
  - No RunPod pod is created without the confirmation; the button shows the most the run can cost, and
    a refusal (budget, monthly cap) says which limit and how to change it.
  - The RunPod key is write-only: an empty field with a masked hint, never the value.
  - SSH errors are sentences with the command to run (unknown host key, refused key, no route); host
    keys are never accepted for the user.
- **Open problems:**
  - The sourced problems never reach the page before the assessment; the stage is locked, with the
    count of spine papers left, until every spine paper is done.
  - The opponent asks one question per turn; the learner can end at any point after the first answer.
  - Points are paid once per path; a second session says so instead of showing +0.

- **Building onward (M8):**
  - A new path never repeats a paper you've read: read = done, needs review or retake on the parent
    paths (a failed quiz still counts), finished in the reader, or linked to the question. Each is listed
    with why it counts, ticked by default; unticking lets it be picked again.
  - Every read paper the builder left out is listed under "Built on N papers you've read" with Add back
    (drafts only); an added-back paper stays un-read on a fresh rebuild.
  - A quiz result belongs to the paper, not the path: the best score is kept, a pass carries over as
    done ("✓ Passed on <path> (78%)"), a failure as a retest ("↻ Quiz 62% on <path> · retest to pass").
    The Quiz button on such a node reads Retest; a lower retest never lowers the best.
  - One live path per question; a failed or deleted path frees it. Building toward a question moves it
    from open to exploring, never further.

- **Journal and experiments (M9a):**
  - An experiment is a folder you own (`~/.paperpath/experiments/<id>/`); removing one moves the folder
    aside and says where, and is refused while a run is live.
  - Each run keeps the code and command that produced it (`runs/<run>/code/`) and brings back
    `outputs/` (≤ 200 MB). Every run that ends adds an entry; its facts are read live, and it can't be
    deleted, only annotated.
  - Requirement lines that won't be installed are shown, never dropped silently.
  - Files are downloaded with the token in a header (`download()` in `lib/api.ts`), never a bare link.

## 6. Change log
- **2026-12-27 (M18)**: one paper table and expanding from a paper. New `PaperTable` / `ExperimentsCell`
  (the List view; the Experiments card's By paper rows and `.xp-paper` / `.xp-chips` are gone), `Expand.tsx`
  (`ExpandDrawer`, `ExpandedChip`, `ExpandBadge` / `.xbadge`, `expandedLabel`), `PickList` and
  `SkeletonRows` (`.skel-row`, replacing `.mech-skel`) in `ui/bits.tsx`, `Pill outline` (`.pill-outline`,
  replacing `.pill-sugg`), `useBuilderGate`, `Carried` moved to `path/bits.tsx`, `ErrorText` takes `testId`.
  The Extend pickers use `PickList`.
- **2026-12-27 (M17)**: forking experiments. New `ExperimentGraph` / `ExperimentGraphCard` (`.egraph`,
  `.enode` with `.here` / `.del`, `.eedge`), `FileTree.tsx` (`TreeDir`, `TreeRow`: `FilePane`'s old `Dir` and
  `Row` are gone, the pane renders through them), `ForkFrom.tsx` (the drawer's Start from and its choices),
  `SourceMarks` / `sourceLine`, `components/journal/status.ts` (`STATUS_TONE`, moved out of Research),
  `lib/lineage.ts`, `lib/forkTicks.ts`, `lib/researchSearch.ts` and `dagLayout` in `layout.ts`. House style:
  the current item is accent, bold and "this" (never a link); a removed one is dashed and struck through
  with "(removed)" (never a link).
- **2026-12-27 (M16)**: pass 4 is "Implement one core mechanism". New `Modal` (ui), `Pass4.tsx`
  (`ChooseMechanism`, `MechCard`, `ReplaceDialog`, `Pass4Code`, `CodePill`, `ReopenConfirm`, `codeGate`) and
  `Reproduce.tsx` (`ReproduceChip`, `ReproduceCard`, `showReproduceCard`); `AnswerBox` takes `filled` and
  follows answers written elsewhere while nothing unsaved is typed; `StartExperimentDrawer`'s prefill takes
  `purpose` and `doneWhen`. `PaperSteps`/`PrimarySteps` lose Implement (Passes › Quiz › Finish; Read › Quiz)
  and sit in a `.stepsrow` with the chip; the reader's `ImplCard` became the `ReproduceCard`; the Implement
  page became Guided reproduction at `/reproduce` (no redirect); the path page's Implement button is
  Reproduce and its header counts "k reproduced". Styles under the M16 block (`.choose`, `.mech*`,
  `.page-chip`, `.repchip`, `.stepsrow`, `.exp-row`, `.two-up`, `.text-box`, `details.more`).
- **2026-12-26 (M15)**: learning speed. New `WeekBars`, `ExperimentChip`, `useFocusBeat` / `useFocusOn`
  (`shouldBeat` moved out of the reader's geometry), `LearningSpeedCard` + `TrendTable`, `PassTimeline`,
  `MilestoneStrip`, `PathExperiments`; `formatSpan` is the one span formatter; `nodeTone` moved to
  `lib/learn.ts` for reuse. Styles under the M15 block (`sp-*`, `ms-*`, `wk*`, `xp-*`). Deviation from the
  mock: a paper with no acronym in its title or abstract shows its full title (truncated), not an invented
  short name.
- **2026-12-26 (M9b §9b.13)**: installs into a running kernel. `Callout` gains the `good` tone; new
  `PipResult` (`.nb-pip` rows toned good / warn / bad, `.nb-pip-run` spinner line) for a cell's `%pip
  install`; the requirements notice (`ReqsChanged`) replaces §9b.12's "stop and start" bar with the states
  above (new / fresh / installing / waiting / installed / failed). The info tone stays the system's grey
  rather than the mock's accent-weak. An open requirements.txt in the workspace follows lines a live install
  adds (reloads when nothing is unsaved; appends them to a pending edit otherwise).
- **2026-12-26 (M14b)**: trend, badges, "I disagree" and "Replying about". `Trend` in the scorecard's done
  header; `ScoreBadge` in the rail and the reader's pass rows; `Scorecard` `onDisagree`; `Composer` gains
  `header` and `prefill`; `AnswerChip` gains `variant="static"` and "Reply about this" (`onReply`);
  `BackBar` (shared by "Back to the discussion" and the reader's "Back to Pass N review");
  `showAnswerBox` lifted out of the wide view's `useShowAnswer`; the reader store's `drafts` hold
  `{text, about}`, plus `returnPassThread` / `focusAnswer` for the reader's Edit answer.
- **2026-12-25 (M9a §9.11)**: the experiment workspace at `/journal/$expId/files` (the `/nb` page is gone):
  a top bar (☰, ← experiment, the file in mono with its rename pencil and save state, Run… to the Run card),
  `FilePane`, and the file full screen (`NotebookEditor`, `TextFile`, `ImageView`, `OtherCard`). The
  experiment page's Files card is now the folder's top level with Open files; `AttachVolumeMenu` shared;
  `CodeEditor` gains `readOnlyMessage`.
- **2026-12-25 (M14a)**: a score with every pass review. `Scorecard` at the top of a pass thread (wide view
  and reader), `AnswerChip` from `Markdown`'s `answerRefs`, `ScoreDots` shared with the open-problem rubric;
  `PassActions` gains Score again (when a score exists); the wide view's `answer_n` (scroll + flash, and the
  phone drawer steps aside with "Back to the discussion"); `ThreadView` gains `onAnswerRef`.
- **2026-12-25 (M7 §7.9)**: Discuss in the wide view opens beside the pass (column ≥1200px, `Drawer` below);
  `ThreadView` gains `onRun` / `hideBack`; `useMediaQuery`; the reader store's `trackRun`.
- **2026-12-23 (M7 §7.8)**: the wide passes view shows all five passes: the pass rail, one pass at a time,
  `?pass=` in the URL; `passOrder.ts` (lock rule shared with `PassAccordion`); `StartFromPass4`;
  `DimensionsEditor` gains `answers`.
- **2026-12-22 (M12)**: Find answers. `AnswersLine`, the Possible answers drawer, `CandidateCard`, the pinned
  Reading for your question box; `FindingForm` gains the Paper field (`paper`, `answers`, `onSaved`) and is
  exported for inline use; the reader's no-PDF state offers Upload PDF and the DOI page; `Callout` passes
  `data-testid` through.
- **2026-12-22 (M9b-3)**: notebook kernels on Modal. The Start kernel choice offers Modal ("paid · output every
  few seconds"); `PaidConfirmDrawer`'s session mode for Modal says the sandbox ends with the kernel, and the
  notebook drawer adds the output-lag `Callout` and Modal's file and image lines (Push files at most 5 MB).
- **2026-12-21 (M9b-2c)**: notebook kernels on RunPod. `PaidConfirmDrawer` gains a session mode (`session`,
  `lead`, `children`, `description`); the kernel toolbar's paid cost line; Runs lists notebook sessions (a
  `notebook` pill, "Notebook", "ended (idle)", and a Stop that stops the kernel); a pod session's journal line
  names its machine.
- **2026-12-21 (M9b-2b)**: notebook kernels on SSH hosts. `.runnerseg` (the machine choice in Start kernel)
  and the `unreachable` / `failed` kernel pills; the Notebook pattern above; a session's journal line names
  the host and what `outputs/` brought back.
- **2026-12-21 (M9c-1)**: Runs gains route tabs (`TabNav`: Runs, Volumes at `/runs/volumes`). The Volumes
  tab is a list card (rows are `aria-pressed` buttons) beside a detail card (env var line, versions with Pin,
  top-level files, the newest complete checkpoint, Keep run-end versions, Checkpoint pattern, Remove with an
  inline `Callout` confirm). `PaidConfirmDrawer` gains a volumes block for RunPod (what's uploaded, the upload
  range, the final-sync reserve, "keep the pod up to" 0/15/30/60 min) and `continueFrom`; `ExperimentVolumes`
  / `RunVolumes` are the one way volumes show on an experiment.
- **2026-12-19 (M10-4)**: Look back reuses `DiscussDrawer` (`lookBack`: Reviewer callout, "Also invite
  (optional)", Start Look back) and the discussion page (breadcrumb "Look back", a counts `Pill`, "Write it
  up…" on the summary drawer). `Pill` passes `data-testid` through.
- **2026-12-19 (M10-2)**: discussions. Agent colours are tokens `--agent-1`…`--agent-8` (both themes);
  `AgentDot`/`Faces` (`.av-dot`, `.faces`) are the one way to show an agent. Transcript turns are `.dturn`
  (`.me` for the learner, `.bub`, `.hd`); tool calls fold in `.dtools`; list rows are `.drow`
  (`DiscussionList`, used by the Journal's Discussions tab, the experiment page, the reader's Threads tab);
  the token meter is `.tokbar`. `Composer` gains `mentions` (an @ listbox: arrows, Enter/Tab, Esc),
  `footer`, `onDraft` and `label`; every composer stays this one component. `DiscussDrawer` starts every
  kind of discussion; `StartExperimentDrawer` takes a `prefill`. Preferences → Agents puts "Your agents"
  and "Discussion limits" above the definitions catalogue, which now folds.
- **2026-12-19 (M10a)**: `PaperSteps` gains `PrimarySteps` (Passes n/5 › Quiz › Implement k/K › Finish; buttons in the
  reader, links elsewhere; `.psteps.primary`, `Dots`/`.pdot`). The reader header always has a **Passes** button with
  the five dots; a primary paper opens on the Passes tab (n/5 on the tab), passes go in order (`PassAccordion
  inOrder`), and `StepCards` (Quiz, Implementation, Finish) and `ReopenedNotice` sit in the tab; `BeforeFinish` is a
  `Popover`. The quiz page shows a warn callout when the quiz waits for the passes.
- **2026-12-23 (M13)**: question marks on the page: `--pp-q` per page theme (sepia gets its first reader token),
  `--pp-q-ui` for the app-themed passage card and Questions tab, `.pp-q`, `.pp-qchip`, `.pp-qflash`,
  `PassageCard`, `QuestionMarksToggle`, `layoutMargin`; the selection menu's first row "N questions here".
- **2026-12-19 (reader fixes)**
  - `Popover` takes `grow` for content that streams in (Explain): the side is chosen for the size it can
    reach, it is pinned to the anchor and grows away from it, and `--pop-room` caps the content, which scrolls.
  - The reader panel has its own close button (×, the drawer's ghost `X` pattern) at the end of its tabs.
    In Focus, Esc closes the panel first, even from its composer; a second Esc leaves Focus.
  - `--pp-mark` (set on `.reader-pages` per page theme) is the reader's marking blue: an explained passage
    (`.pp-asked`) is a 22% / 30% (dark page) wash with a solid underline; selected text is 38% / 45%.
- **2026-12-19 (M10-1)**: Markdown never loads model-written images; the Socratic debate gains Stop and Ask again (warn callout after a stop).
- **2026-12-19 (M9a-4)**: `MachinePicker` (one component for the Start drawer, the Run card's Change, the paid confirmation and Compute's defaults); the confirmation gains the picker, a per-run limit for both providers, "stops after N min" when the limit buys less than the time limit, and "at most" wording for Modal.
- **2026-12-18 (M9a-2)**
  - Added `PaperSearch` (shared library search; Questions' Link paper uses it), `StartExperimentDrawer`,
    `EntryItem`, `Composer`, the Journal and experiment pages, `.journal-entry`, `download()`.
  - `EnvConfirm` takes `noun` ("level" | "experiment"). Runs shows experiment rows and per-provider spend.
  - Fixed: M7's Markdown export sent no token (403); it now uses `download()`.
- **2026-12-18 (M8)**
  - Added `ReadChecks` (ticked paper list with a reason line each), `DepthField` (the one depth control,
    now also on New path), `ExtendQuestionDrawer`, `TowardQuestionDrawer`, `BuiltOn`, the `useCombine`
    fields and the `Carried` note. New path's Start from gains "Combine paths"; Extend… gains a divider
    and "Toward one of your questions…" / "Combine with other paths…".
  - The lineage line also says Combined from (a deleted parent stays as plain text), Combined into, and
    the question a path was built toward. Open problems gain Add to Questions (then "In Questions").
  - On Questions, an item with a path shows "Path: <title>" (truncated, full title on hover) in place of
    Extend path from this, so the toolbar stays on one line.
- **2026-12-18 (M7)**
  - Added `PrimaryControl`, `PassDots`, `AnswerBox`, `PassAccordion`, `PassActions`,
    `DimensionsEditor`; the Passes, path-primary and Questions patterns. `Pill` takes a `title`.
  - The reader's disabled Concepts and Path context tabs are gone; Export is a `Menu` (Annotated PDF,
    Notes & passes (Markdown)).
  - Rules: PaperPath only suggests a primary paper (a topic path's landmarks); the learner decides, and a
    dismissal survives rebuilds. The tutor reviews pass answers and never fills them in. Removing a
    dimension keeps its answers; proposals never replace the learner's own dimensions.
- **2026-12-12 (path-builder search)**
  - Preferences → Data sources has a "Web search when building a path" card, built only from
    `Card`/`CardHeader`, `Pill` and `CheckboxField`. Its badge reads off / on · provider / on · provider
    can't search, and a status line names the routed provider and model.
  - The card has a *Search with* select (`Field` plus a native `select`, like Habit's rollover hour): Automatic plus
    the providers that can search. It's disabled when the switch is off or no provider can search, and its hint says
    what Automatic does.
  - The build log has an 11th step, "Search the web". When it's skipped it still shows, as "Skipped:"
    plus the reason, so the step list is the same for every build.
- **2026-12-10 (M6)**
  - Added `RunnerPicker`, `RunpodConfirmDrawer`, `RemoteStatus`, `SshRunners`, `RunpodRunner`, the
    debate and rubric patterns; the Open problems, Runs, Compute and path-lineage patterns; the runner,
    cost and open-problems rules.
  - The run bar's runner chip became a menu; `.runner-chip` is gone. A run can be "provisioning"
    (Starting the pod…), and live states everywhere include it.
  - Nav gains Runs. New Paths can't opt out of the open-problems stage (the M6 checkbox is gone).
  - Effects with an expression body must not return a value: Chrome's `scrollIntoView` now returns a
    promise, which React then calls as the cleanup (the debate crashed until it had a block body).
  - Data sources ends with the S2 / OpenAlex / arXiv attribution line.
- **2026-12-10 (M5)**
  - Added `CodeEditor`, `EnvConfirm`, `DatasetPicker`; the Implement and Compute patterns; the
    implementation rules.
  - `PaperSteps` takes `at="impl"`, derives done steps from the node's status and links Implement
    (disabled with a reason when there is nothing to implement); the path page's Implement button too.
  - New `.impl-shell`/`.ibar`/`.lvl`/`.impl`/`.ftabs`/`.test`/`.diff`/`.console`/`.tb-frame`/`.pkgs`/
    `.estimate` styles; responsive at 1180px and 760px.
  - Today's legend has an Implementation row.
- **2026-12-10 (M4)**
  - Added `PaperSteps`, the Today pieces (`Ring`, `Heatmap`, `Sparkline`, `FlameMark`) and `Flashcard`;
    the Quiz page, Review queue and Home dashboard patterns; the quiz/review/streak product rules.
  - Shell: a due-count badge on Review and a live "Now reading" link (path paper, page or "quiz ready").
  - Mastery colours on the concept map and concept card; needs-review / retake node colours.
  - The reader shows the stepper and a Quiz button for path papers; its back link goes to the path.
  - Today's points legend rows don't wrap; the ring shows one decimal.
  - Server events need a listener per name in `lib/sse.ts`; a test now keeps it in step with the
    backend (M4's events were silently dropped until the scenario run).
- **2026-12-10 (M3)**
  - Added `StepLog`, `MiniSpine`, `ScoreRows`, `ConceptDrawer` (`components/path/`) and the three graph
    views with pure, unit-tested layout helpers; the Graph workspace pattern; the Paths product rules.
  - Ask's concept chips are live: they open the concept card.
  - Graph text never relies on glyphs the UI font may lack (a "⌨" showed as a bar): implementable papers
    say "code".
  - Citation graph: empty stretches of years are compressed and only spine papers are labelled (others
    on hover), after the first version piled 2014–2016 papers on top of each other.
  - The path page is its own lazy chunk (~29 KB gzipped, dagre + d3-force); the shell is unchanged.
- **2026-12-09 (M2)**
  - Added `Markdown`, `StreamingText`, `RefChip` and `Composer` (`components/ai/`), the AI answer and
    Conversation panel patterns, the `.md` answer typography and the streaming caret.
  - `MenuItem` takes a `title`, so a disabled item can say why.
  - The Markdown/KaTeX renderer (~130 KB gzipped) is its own lazy chunk, so the Reader's own JS stays
    ~17 KB gzipped (bundled in, it was ~150 KB).
  - Effects use block bodies: Chrome's `scrollIntoView` now returns a Promise, and an expression-bodied
    effect hands React that Promise as its cleanup (it crashed the Threads tab).
- **2026-12-01 (M1)**
  - Added `Popover`, `Menu`/`MenuItem`, `Drawer`, `Dropzone`, `TagSwatch`, `Kbd`, `ProgressPill`,
    `EmptyState` and `Segmented`; reader colour tokens; the Collection, inline-remove and Full-screen
    tool patterns; the reader rules.
  - Shell budget raised to ~150 KB gzipped now that the Library ships; pdf.js stays in a lazy chunk.
  - Error copy for outside services (arXiv, OpenAlex, Semantic Scholar) goes through
    `unreachable_message()`: one plain sentence per case (refused, rate-limited, down, offline), never a
    class name.
  - A mouse click on a control that opens a card on keyboard focus must not open it a second time: open
    on `:focus-visible` only, and return focus with `preventScroll`.
- **2026-12-01**
  - First version.
  - Unified control heights and added the alignment rules (the user saw misaligned components).
  - Merged the duplicated placeholders, code blocks and labels into shared components.
  - Fixed the placeholder milestones (Today and Habit: M4; Compute: M5 local, M6 SSH/RunPod).
  - Added the subscription-provider rules (the user's decision: keep them, never default, always
    warn).
  - Error copy: provider test failures are plain sentences that say what to check ("can't reach the
    provider: check the base URL…"). A raw exception name appears only when nothing better is known.

- M9a-3 (Modal):
  - `RunpodConfirmDrawer` became `PaidConfirmDrawer`, shared by RunPod and Modal, the Implement page and
    the experiment Run card. Never fork it per provider.
  - Preferences → Compute gained `Spending` (provider, spent, cap, a meter; reuses `.runs-table`) and
    `ModalRunner` (two write-only token fields, Save and test, default GPU with $/hr, per-run limit,
    monthly cap, Check for leftover sandboxes, other installs' sandboxes listed only).
  - `PROVIDER_NAME` and `isPaid` (lib/runners) are the one place provider names live.
