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
| `Callout` | `ui/callout.tsx` | a sentence-long notice: `info` (empty states), `warn` (keyless S2, subscription terms, no default), `bad` |
| `Toolbar` | `ui/toolbar.tsx` | any row of buttons, selects or pills; `end` for form footers |
| `Button` | `ui/button.tsx` | `default` / `primary` (one per area) / `ghost` (secondary row actions) / `danger` (remove); `md` / `sm` |
| `Field`, `CheckboxField`, `ErrorText` | `ui/field.tsx` | every form control; inline and server errors (`role=alert`) |
| `Pill`, `BusyPill` | `ui/pill.tsx` | short status. Tones: `neutral`, `good`, `warn`, `bad`, `acc` (default/selected) |
| `CodeBlock` | `ui/code.tsx` | prompts, logs (`scroll muted`) |
| `QueryState` | `ui/state.tsx` | Loading… / error gate around a query |
| `ComingSoon`, `SoonPanel` | `coming-soon.tsx` | a later-milestone placeholder, as a page or inside a tab. The milestone must match `docs/PLAN.md` §16 |
| `Toaster`, `useToast` | `toast.tsx` | one-line confirmations ("Provider saved") |
| `TermsWarning`, `SubscriptionPill` | `routes/prefs/terms.tsx` | subscription-login providers (see §5) |
| `Popover`, `anchorOf` | `ui/popover.tsx` | a floating panel anchored to a rect (selection, citation, button). Flips above when there's no room, Esc and outside click close it, focus returns. Focus goes to a `data-autofocus` child if present (a note editor), else the first control |
| `Menu`, `MenuList`, `MenuItem` | `ui/menu.tsx` | a button that opens a list of actions; arrow keys move. `MenuItem soon="M2"` is disabled and names its milestone, so layouts stay stable as features land |
| `Drawer` | `ui/drawer.tsx` | a right-side panel over the page (paper details, arXiv search). Full width on phones |
| `Dropzone` | `ui/dropzone.tsx` | drop PDFs anywhere on a page; shows a dashed outline only while files are dragged |
| `TagSwatch` | `ui/bits.tsx` | a highlight tag's colour dot (+ name); `on` marks the current one |
| `Kbd` | `ui/bits.tsx` | a keyboard key in shortcut hints |
| `ProgressPill` | `ui/bits.tsx` | a running job: stage · percent with a thin bar (parse, download) |
| `EmptyState` | `ui/bits.tsx` | first-run state: what this is, plus the one or two ways to start |
| `Segmented` | `ui/bits.tsx` | a one-of-N filter or setting (library status, reader theme); buttons with `aria-pressed` |
| `Markdown` | `ai/markdown.tsx` | model-written text: GFM + KaTeX math (`.md` styles). Never renders raw HTML; links open in a new tab with `noopener`. The renderer is a lazy chunk (plain text shows for the moment it loads); `preloadMarkdown()` warms it once asking is possible |
| `StreamingText` | `ai/markdown.tsx` | an answer while it arrives: Markdown so far + an accent caret, "Thinking…" before the first word; `aria-busy` while streaming, announced once complete |
| `RefChip` | `ai/refchip.tsx` | a "read this" chip under an answer (`section` / `paper` / `concept`). A button when it does something; otherwise an inert chip whose tooltip says why (concepts: "Coming in M3") |
| `Composer` | `ai/composer.tsx` | the message box for a conversation: Enter sends, Shift+Enter is a newline, grows to 160px; turns into Stop while an answer runs; disabled with the reason as placeholder |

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
- **Long job** (Spike B, M3 path builds): a controls `Card` → a log `Card` (progress bar plus
  `CodeBlock scroll muted`, every step announced, readable final error) → results.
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
- **Conversation panel** (Threads tab): list of threads (title, page, answer count, date) with a
  `Composer` at the bottom for whole-paper questions; a thread view with a back button, title, ghost
  rename and inline delete (Delete + Keep, one sentence on what goes), "Go to the passage", the turns,
  and a `Composer`.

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
  - Actions that arrive later (Add to review, Add to path) are visible but disabled, and labelled with
    their milestone.
  - Explain (`e`) and Ask in thread (`t`) need an AI provider: without one they're disabled, their
    tooltip says why, and the menu shows a "set up an AI provider in Preferences" link. An area ask needs
    a model that reads images; otherwise its buttons are disabled with the model's name and the reason.
  - A thread's pin is an accent icon in the margin (`.pp-thread`), never a highlight, and isn't counted
    or listed in Notes.
- **Library:** a paper that couldn't be identified is still readable: it stays in Unread/Reading with a
  quiet "Not identified" pill. "Needs attention" is only for failures, missing files and "Is this…?"
  questions.

## 6. Change log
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
