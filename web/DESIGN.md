# Ontograph interface contract

Audience: analysts who read a shared evidence graph through their Team's access, propose
changes, and approve the changes of lower Teams. Primary workflow: entity → sources →
relationship → reviewed proposal, with the co-pilot beside every screen.

A compact dark analytical workspace: one theme, desktop windows only. Every value below is read
from `src/styles/app.css`, `src/shell/*`, `src/ui/*` or `src/graph/graphDraw.ts`; change the code
and this file together.

## Theme (dark only)
`index.html` sets `class="dark"` on `<html>`; there is no light theme and no theme switch.
Tokens are CSS variables on `:root` in `src/styles/app.css`, exposed to Tailwind through
`@theme inline` (`bg-background`, `text-muted-foreground`, `border-border`, …):

| Token | Value | Token | Value |
|---|---|---|---|
| `--background` | `hsl(240 6% 6%)` | `--foreground` | `hsl(0 0% 93%)` |
| `--card`, `--popover`, `--secondary`, `--sidebar` | `hsl(240 5% 10%)` | `--card-foreground`, `--popover-foreground`, `--secondary-foreground`, `--accent-foreground`, `--sidebar-foreground`, `--sidebar-accent-foreground` | `hsl(0 0% 93%)` |
| `--primary`, `--ring`, `--sidebar-primary`, `--sidebar-ring`, `--chart-1` | `hsl(210 100% 52%)` | `--primary-foreground`, `--destructive-foreground`, `--sidebar-primary-foreground` | `hsl(0 0% 100%)` |
| `--muted`, `--accent`, `--sidebar-accent`, `--chart-2` | `hsl(240 4% 14%)` | `--muted-foreground`, `--chart-3` | `hsl(0 0% 55%)` |
| `--border`, `--input`, `--sidebar-border` | `hsl(240 4% 18%)` | `--destructive` | `hsl(0 72% 51%)` |
| `--chart-4` | `hsl(0 0% 35%)` | `--chart-5` | `hsl(0 0% 20%)` |
| `--radius` | `0.625rem` (`--radius-sm` … `--radius-4xl` scale from it) | | |

Every element gets `border-border` and `outline-ring/50`; `body` is `bg-background
text-foreground`. Do not add tokens or palette colours.

## Type and icons
Geist Variable (`--font-sans`) and Geist Mono Variable (`--font-mono`) from
`@fontsource-variable/geist` and `@fontsource-variable/geist-mono`, bundled (no network fonts);
headings use the sans font. Mono for ids, keyboard hints and recorded JSON. Icons from
`lucide-react`, `aria-hidden` beside a text label or with an `aria-label`. Entity type icons
come from the presentation (`icon` name → `src/shell/typeIcons.ts`; unknown names show `Circle`);
the graph draws the same icons in white through `src/graph/iconCache.ts`.
English only.

## Primitives
Use `src/ui/` (shadcn style on `@base-ui/react`): badge, button, card, checkbox, command,
`data-table-column-header`, `data-table-pagination`, dialog, dropdown-menu, hover-card,
input-group, input, label, popover, scroll-area, select, separator, skeleton, table, tabs,
textarea, tooltip; `cn` from `src/lib/utils.ts`. Dialogs are `ui/dialog` modals (never native
`confirm`). Loading states use `ui/skeleton`; empty and error states say what happened in text.

## Desktop only
`src/shell/DesktopGuard.tsx` renders the app only when the window is at least 1280 × 720 CSS px.
Below either size it renders only this sentence, in a `role="status"` region, and the app sends
no API request:

> Ontograph needs a desktop browser window at least 1280 × 720 pixels. Widen this window to continue.

No layout, sheet or variant exists below 1280 px. The few `sm:`/`md:` classes kept in the ported
primitives always apply at that width. QA screenshots use 1280×800, 1440×900 and 1920×1080, and
1279×800 for the guard.

## Two-pane shell (`src/shell/AppShell.tsx`)
- A `react-resizable-panels` horizontal group: the left panel (`main`, at least 40%) holds the
  sidebar, the header and the routed screen (`main#main-content`, `p-8`, its own vertical scroll);
  the right panel is the co-pilot pane (`#copilot-pane`).
- **Co-pilot pane:** default 30% of the window, minimum 25%, maximum 60%, collapsible to 0
  (`src/shell/panePrefs.ts`). The share is the same at every width: about 384 px at 1280, 432 px
  at 1440 and 576 px at 1920. A 1 px separator ("Resize co-pilot pane") resizes it. It shows only
  for users with a Team.
- **Collapsed:** a 36 px edge rail (`#copilot-rail`, toolbar "Co-pilot rail") on the right with
  two icon buttons, "Open co-pilot" and "Search conversations".
- **Toggle:** the header button "Toggle co-pilot" or Cmd/Ctrl+J. Focus moves to the pane's
  "Collapse co-pilot" button or the rail's "Open co-pilot" button only when it was inside the part
  that closed.
- **Persistence:** `ontograph:pane:open` (`"1"`/`"0"`, default open) and `ontograph:pane:size`
  (25–60) in local storage; every access is wrapped in try/catch and a throwing storage behaves
  as empty.
- **Sidebar** (`src/shell/Sidebar.tsx`, "Main navigation"): a 48 px rail; the menu button expands
  it to 240 px; the pin is stored in `ontograph:sidebar:pinned`. An unpinned, expanded sidebar
  collapses 300 ms after the mouse leaves. The active item has a 3 px primary left border on
  `bg-muted`.
- **Header** (`src/shell/Header.tsx`): 56 px. Left the "Ontograph" wordmark (link "Ontograph
  home"); centre the search trigger "Search entities and pages" with a ⌘K / Ctrl K hint that opens
  the command palette (Cmd/Ctrl+K); right the user chip with Sign out.

## Tables
`ui/table` with `@tanstack/react-table`. Sortable columns use `ui/data-table-column-header`
(unsorted, ascending and descending icons; the server sorts). The entities table pages 25 rows
with "Showing a-b of n" and "Page n of m" (`ui/data-table-pagination`).

## Graph colours
Node fill and icon come from the presentation (`GET /api/presentation`, from the seed's
`presentation.json`; a type without one gets `#6b7280` and `Circle`). The seed types: person
`#3b82f6`, organization `#f97316`, vehicle `#f59e0b`, account `#06b6d4`, phone `#10b981`, address
`#8b5cf6`, case `#ef4444`, text `#6b7280`. Canvas constants (`src/graph/graphDraw.ts`): background
`#0f0f11`, labels `#94a3b8`, links `#475569`, selection ring `#0080ff`, path `#f59e0b` (others
dimmed to 20%), expansion `#22c55e`, seed ring `#22d3ee`; entities a co-pilot step adds or selects pulse in the
selection colour for 700 ms.

## Toasts
`sonner`, dark, bottom right of the left panel (offset past the open pane, 16 px from the
bottom). A toast states the outcome in words ("Proposal sent for approval") and may carry one link.

## Disabled with a reason
A control the reader may not use because of eligibility or permission stays visible, disabled,
with the reason as tooltip text: `aria-disabled="true"`, `opacity-50`, `cursor-not-allowed`, the
click prevented, and `ui/tooltip` holding the server's sentence (for example "Only a higher Team
or a global approver can approve this change"). `src/data/GatedButton.tsx` is the shared form;
review decisions, compare limits, admin and schema controls follow it. Never use colour alone for
a state; every state also has text.

## Accessibility and motion
Keyboard focus is always visible (`ring`). Controls have text labels or `aria-label`s. Model and
source text render as escaped React text; answers use Markdown with raw HTML skipped
(`skipHtml`). Focus never moves without a user action.

## Not in Ontograph
No light theme, no layout below 1280 px, no phone or tablet variants, no new palette colours,
tokens or fonts, no localisation.
