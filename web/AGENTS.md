# web — Ontograph SPA

## OVERVIEW
React 19 + Vite 6 + TypeScript 5.9 (strict) + Tailwind 4 + zod 4, pnpm 10.32.1. Routing with
`react-router` 7.18.5 and URL state with `nuqs` 2.8.9; primitives on `@base-ui/react` 1.3.0
(shadcn style, in `src/ui/`); tables on `@tanstack/react-table` 8.21.3; the graph on
`react-force-graph-2d` 1.29.1; the two-pane shell on `react-resizable-panels` 4.9.0; palette
`cmdk` 1.1.1; toasts `sonner` 2.0.7; icons `lucide-react` 1.6.0; Geist fonts from
`@fontsource-variable`. No ESLint or Prettier. Design rules: `DESIGN.md`.
Desktop only (a window of at least 1280 × 720) and dark theme only.

Entry: `index.html` → `src/main.tsx` (imports `invitationBootstrap`, then renders
`shell/OntographApp.tsx` and `styles/app.css`). `OntographApp` nests `DesktopGuard` →
`SessionProvider` → `BrowserRouter` → the nuqs adapter → `shell/AppShell.tsx` (sidebar, header,
routed screen, co-pilot pane).

## COMMANDS
Run from the repository root:
```sh
pnpm --dir web install --frozen-lockfile
pnpm --dir web dev                       # vite on 127.0.0.1; proxies /api to 127.0.0.1:8077 (the QA server)
pnpm --dir web exec tsc --noEmit         # typecheck; there is no typecheck script
pnpm --dir web exec vitest run <files>   # name the files: no argument runs the whole suite (208 files, ~5 min)
pnpm --dir web build -- --outDir <new directory outside web>   # tsc + vite build; never writes web/dist
```
Browser tests need Playwright Chromium (`pnpm --dir web exec playwright install chromium`).
`pnpm --dir web build` with no argument builds into a fresh temporary directory; with `--outDir`
the directory must be new and outside `web/` (`scripts/build-safety.mjs`). Either way the build
fails if `web/dist` changes. Build, card and pre-production scripts: `scripts/AGENTS.md`.

## WHERE TO LOOK
| Folder (`src/`) | What it holds |
|------|----------|
| `shell/` | `OntographApp.tsx`, `AppShell.tsx` (two-pane layout, Cmd/Ctrl+K and Cmd/Ctrl+J), `Sidebar.tsx`, `navigation.ts`, `Header.tsx`, `SearchTrigger.tsx`, `CommandPalette.tsx`, `UserChip.tsx`, `CoPilotPane.tsx` (the pane frame), `EdgeRail.tsx`, `ContextBadge.tsx`, `panePrefs.ts` (local storage keys), `DesktopGuard.tsx`, `SessionProvider.tsx`, `SignIn.tsx`, `ConsoleShell.tsx`, `DeploymentBanner.tsx`, `LiveStatus.tsx`, `typeIcons.ts` |
| `router/` | `routes.ts` (route table, tab lists, `href`), `screens.ts` (lazy screen per route, its heading, co-pilot view kind and access), `AppRoutes.tsx`, `RouteGuard.tsx`, `NotFound.tsx` |
| `api/` | `client.ts` (`api(token)`: ky with prefix `/api`, bearer token and the release header from `../release.ts`; the two identity refusal sentences), `contracts.ts` (config, session, presentation, search), `session.ts`, `usePresentation.ts`, `useChanges.ts` + `changeStream.ts` (live change feed), `deployment.ts` |
| `copilot/` | the co-pilot pane: `CoPilotChat.tsx` (provider, body, header actions), `copilotState.tsx`, `CoPilotTranscript.tsx`, `CoPilotComposer.tsx`, `ConversationsOverlay.tsx`, `useConversations.ts`, `conversationSearch.ts`, `conversationGroups.ts`, `uiActions.ts` (the 16-action catalog mirror), `stepRunner.ts`, `NextStepChips.tsx`, `QuickAskRow.tsx`, `PromptChip.tsx`, `useSuggestions.ts`, `viewContext.tsx` + `viewContextContract.ts` (the current view) |
| `assistant/` | answer, citation, tool-card and source-pane renderers used by the co-pilot (own AGENTS.md) |
| `entities/` | Entities explorer (`EntitiesPage.tsx`, `EntityExplorer.tsx`, `EntityTable.tsx`, `EntityTypeTabs.tsx`, `EntitySearchInput.tsx`, `FloatingEntityCard.tsx`, `FloatingActionBar.tsx`, `entityUrlState.ts`) and Compare (`ComparePage.tsx`, `CompareTable.tsx`, `ComparePairSection.tsx`) |
| `entities/detail/` | Entity 360: `EntityDetailPage.tsx`, `EntityDetail.tsx`, `EntityHeader.tsx`, `EntityFieldsCard.tsx`, `RelationshipPanel.tsx`, `TimelineTab.tsx`, `useEntityDetail.ts` |
| `proposals/` | `ProposalDialog.tsx`, `AddRelationshipWizard.tsx`, `EntityPicker.tsx`, `ProposalSources.tsx`, `proposalDraft.ts`, `proposalPayload.ts`, `proposalToast.tsx` |
| `graph/` | `GraphPage.tsx`, `GraphCanvas.tsx`, `graphDraw.ts` (canvas colours and forces), `graphModel.ts`, `graphApi.ts`, `useGraphData.ts`, `useGraphLiveUpdates.ts`, `GraphToolbar.tsx`, `RadialMenu.tsx`, `SelectionPill.tsx`, `LinkTooltip.tsx`, `ViewsPopover.tsx`, `GraphCommands.ts`, `graphHook.ts` + `testHook.ts` |
| `dashboard/` | Dashboard at `/`: `DashboardPage.tsx`, `KpiGrid.tsx`, `KpiCard.tsx`, `RecentActivity.tsx`, `BriefButton.tsx` |
| `review/` | Review & activity: `ReviewPage.tsx`, `QueueList.tsx`, `ReviewDrawer.tsx`, `DecisionButtons.tsx`, `TasksTab.tsx`, `NotesTab.tsx`, `ActivityLogTab.tsx` |
| `sources/` | Source documents: `SourcesPage.tsx`, `SourceTable.tsx`, `SourceDetailPage.tsx`, `SourceDocumentView.tsx` |
| `data/` | Data: `DataPage.tsx` with `DatasetsTab.tsx`, `PipelinesTab.tsx`, `QualityTab.tsx`, `ImportsTab.tsx`; `GatedButton.tsx`; `useApproval.ts` |
| `insights/` | Summaries & dashboards: `InsightsPage.tsx`, `SummariesTab.tsx`, `DashboardsTab.tsx` |
| `hypotheses/` | Hypotheses (read only): `HypothesesPage.tsx`, `HypothesisCard.tsx` |
| `automation/` | Triggers and firings: `AutomationPage.tsx`, `TriggerRow.tsx`, `TriggerEditor.tsx`, `TriggerFirings.tsx` |
| `schema/` | Types and action types: `SchemaPage.tsx`, `TypesTab.tsx`, `ActionTypesTab.tsx`, `TypeEditor.tsx`, `TypeSchemaGraph.tsx` |
| `settings/` | Organisation AI at `/settings/ai`: `OrganisationAIPage.tsx`, `OrganisationAI.tsx`, `AssistantPlugins.tsx`, `AssistantPluginSwitches.tsx` |
| `admin/` | Org chart, Users and Team setup: `OrgChart.tsx`, `OrgTreeRow.tsx`, `orgTree.ts`, `UsersAdmin.tsx`, `UsersTable.tsx`, `TeamSetup.tsx`, `AccessCard.tsx`, `accessSelection.ts`, `ReplicateDialog.tsx`, `TeamFormDialog.tsx`, `UserFormDialog.tsx`, `RemoveTeamDialog.tsx`, `adminRequests.ts`, `adminText.ts` |
| `ui/` | primitives: badge, button, card, checkbox, command, `data-table-column-header`, `data-table-pagination`, dialog, dropdown-menu, hover-card, input-group, input, label, popover, scroll-area, select, separator, skeleton, table, tabs, textarea, tooltip |
| `lib/` | `utils.ts` (`cn`) |
| `styles/` | `app.css` (Tailwind, fonts, theme tokens) |
| `test/` | `browserBuild.ts` (`bundle`, `openPage`), the shared browser-test harness |

Root files of `src/` (shared modules kept from the earlier app, plus the entry):
`main.tsx`, `vite-env.d.ts`; contracts `changeContracts.ts`, `graphContracts.ts`,
`objectContracts.ts`, `objectSetContracts.ts`, `typeContracts.ts`; Organisation AI
`personalAI.ts`, `personalReasoning.ts`, `connectionTest.ts`, `connectionTestStorage.ts`; release
`release.ts`; invitation sign-in `invitation.ts`, `invitationAuth.ts`, `invitationBootstrap.ts`,
`invitationFlow.ts`, `invitationScreen.tsx`; the pre-production profile's (off by default)
`preproduction.browser.test.ts`, `preproduction.test.ts`, `vitest.isolated.config.ts` and
`preproduction-manual-qa.mjs` (a manual pre-production harness, not part of any build or test
run); and the tests beside them. Check with `ls -p web/src | grep -v /`.

## TEST HARNESS
- `test/browserBuild.ts`: `bundle(entry)` builds an inline entry in memory (no `web/dist`);
  `openPage(bundle, reply, {path, width, height, colorScheme})` serves it on
  `http://127.0.0.1:8081` and intercepts every request. A request to another origin, or one the
  `reply` function leaves unanswered, is recorded as an error and aborted. Replies are `{json}`,
  `{body, contentType}` (each with an optional `status`) or `"abort"`.
- Per-folder harness files: `shell/shellTestSupport.ts` (`appEntry`, `tokens`, `sessions`,
  `shellApi`, `signIn`, `navigateTo`, `paneWidth`, `storedPrefs`), `entities/entitiesTestSupport.ts`,
  `entities/detail/detailTestSupport.ts`, `proposals/proposalsTestSupport.ts`,
  `graph/graphTestSupport.ts`, `dashboard/screensTestSupport.ts` (dashboard, review and sources),
  `data/dataTestSupport.ts` + `data/dataFixtures.ts`, `insights/insightsTestSupport.ts`,
  `automation/automationTestSupport.ts`, `schema/schemaTestSupport.ts`,
  `settings/settingsTestSupport.ts`, `admin/adminTestSupport.ts`, `copilot/copilotTestSupport.ts`;
  in `assistant/` the `*Browser.testSupport.ts` files.
- Default replies: `shellApi` answers the reads every signed-in screen makes (config, session,
  presentation, dashboard KPIs, the admin org, conversations, suggestions, Organisation AI status,
  entity search, the change feed). A screen that every shell test reaches adds one default reply
  there and changes no other line. Route tests add
  fake replies to `screenReplies` in `router/AppRoutes.browser.test.ts`; palette tests pass
  fixture replies through `open(who, overrides)` in `shell/CommandPalette.browser.test.ts`.

## GRAPH TEST HOOK
`graph/testHook.ts` is the only production file that names `window.__ontographGraph` (read only:
node and link ids, selection, highlight, `settled`, `screen(id)`). `GraphPage.tsx` loads it with a
dynamic `import()` only when `graphHookEnabled` (`graph/graphHook.ts`) is true: Vite's `test` mode
(browser tests), or `?qa=1` in the URL **and** `/api/config` answering `qa: true`. The server sets
`qa` only in QA mode, which it refuses outside development sign-in on a local deployment. A build
holds the hook in exactly one lazy `testHook-*.js` chunk and `index.html` names no `testHook`
(`graph/graphHook.build.test.ts`).
`graph/GraphCommands.ts` is how the co-pilot drives the graph: the open `GraphPage` registers
`expand`, `findPath`, `filterTypes` and `select`; `copilot/stepRunner.ts` waits for them at most
10 s (`waitForGraphCommands`), else "The graph is not open.".

## LIVE UPDATES
- `api/useChanges.ts` (`ChangesProvider`) reads `changes/stream?after=` with `fetch` and a body
  reader (not `EventSource`); 45 s without data is a stall. The fallback polls `changes?after=`
  every 5 s and retries the stream after 60 s. 401/403/404 stop it; 410/422 reset the cursor.
- Subscribe to the provider instead of adding polling (as the graph, Recent activity, Review,
  Schema, Automation, Insights, Hypotheses, Data, the presentation and the live status do). The
  stream sets the bearer and release headers by hand: mirror any header change in `api/client.ts`.
- The co-pilot polls its conversation every 3 s (`copilot/useConversations.ts`, paused while the
  page is hidden).

## CONVENTIONS
- tsconfig: `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`,
  `verbatimModuleSyntax` (use `import type`), `noFallthroughCasesInSwitch`.
- Parse every response with zod; a field the server leaves out at its default gets `.default(...)`.
- URL state through `nuqs` with `shallow: false` (the `*_URL_OPTIONS` of the `*Url.ts` files and
  `GraphPage`); links through
  `router/routes.ts` `href`.
- The sign-in token lives in memory only (never in storage). Browser storage holds only: the pane
  and sidebar keys of `shell/panePrefs.ts` (`ontograph:pane:open`, `ontograph:pane:size`,
  `ontograph:sidebar:pinned`, local storage), the Organisation AI connection-test recovery ids of
  `connectionTestStorage.ts` (local storage) and the open source-pane tabs of
  `assistant/sourceTabs.ts` (session storage, opaque descriptors per staff id and conversation).
  Every access is wrapped in try/catch or checked first.
- The client never sends an actor id, a role, or the Team or data source a write is stamped with:
  the server sets them (a proposal body has no `proposer_team_id`). Admin access grants send
  source ids only as the selection being saved.
- Tests beside code: `X.test.ts(x)` run in Node and render with `renderToStaticMarkup` (no
  jsdom); `*.browser.test.ts` use `test/browserBuild.ts`, bundle in `beforeAll`, and close the
  browser in `finally`. Test names are sentences with Given/When/Then comments.
- CSS: only `styles/app.css` (Tailwind and tokens) and `assistant/cards.css` (runtime tool cards).
  Style with Tailwind classes and the tokens; no other `.css` file.

## ANTI-PATTERNS
- Layouts below 1280 px, a light theme, new palette colours or tokens, new dependencies.
- Colour-only states; native confirm dialogs; a control refused by eligibility or
  permission shown disabled without its reason (`DESIGN.md`).
- Building into `web/dist`, or `vite build` without `--outDir`.
- Persisting bearer tokens; fetching localhost from a remote page; auto-repeating inference.
- Raw HTML from source or model text (render escaped; Markdown without HTML).
- Running a co-pilot next step without a click; submitting a proposal the co-pilot prefilled.

## NOTES
- Only system admins see `/admin/*` and only AI administrators `/settings/ai`
  (`router/RouteGuard.tsx`); other screens need a Team.
- The pre-production profile is off by default: `ConsoleShell.tsx` and `DeploymentBanner.tsx`
  serve it, and `scripts/preproduction-build*` builds `src/main.tsx` for it.
