# web/src/assistant — answer, citation and tool-card renderers

## OVERVIEW
Renders what a co-pilot turn holds: answers, citations, source cues, tool steps, traces and the
source pane. The co-pilot pane itself lives in `../copilot/`:
pane state, transcript feed, composer, Conversations overlay, suggestion and next-step chips, the
action catalog and the step runner. This folder has no conversation state of its own; the pane
passes turns and callbacks in. It reads no change feed: the pane polls (`../copilot/useConversations.ts`).

## WHERE TO LOOK
| Task | Location |
|------|----------|
| Pane, transcript feed, composer, overlay, chips (outside this dir) | `../copilot/CoPilotChat.tsx`, `CoPilotTranscript.tsx`, `CoPilotComposer.tsx`, `ConversationsOverlay.tsx`, `NextStepChips.tsx`, `QuickAskRow.tsx` |
| Action catalog and step runner (outside this dir) | `../copilot/uiActions.ts` (16 actions), `../copilot/stepRunner.ts` |
| One turn | `ChatRun.tsx` (question, "Asked from", answer, related objects, suggested graph views, tool activity) |
| Contracts | `chatContracts.ts` (conversations, `ChatTurn`, `HiddenTurn`), `runContracts.ts` (`runSchema`, citations), `analyticalContracts.ts` (analytical answers, `next_steps`), `personalContracts.test.ts` |
| Renderer maps with fallbacks | `registry.tsx` (`answer` by mode, `context` by plugin), `referenceRenderers.tsx` |
| Answers | `EvidenceAnswer.tsx`, `AnalyticalAnswer.tsx`, `AnswerMarkdown.tsx` (lazy `AnswerMarkdownContent.tsx`) |
| Citations and source cues | `CitationMarker.tsx`, `referenceText.ts` (`citationNumbers`, `referenceIndex`, `draftSources`), `sourceCues.tsx` ("Sources used: …" and citation labels) |
| Tool cards | `toolCards.ts`, `toolCardContract.ts`, `RuntimeToolCard.tsx`, `GenericToolCard.tsx`, `ToolActivity.tsx`, `EvidenceStepRecord.tsx`, `cards.css` |
| Step traces | `useStepTrace.ts`, `analyticalTrace.ts`, `PersonalAITrace.tsx` |
| Source pane | `SourcePane.tsx`, `SourcePaneContent.tsx`, `sourceTabs.ts`, `ReferenceRecord.tsx` |
| Status, layers, empty state | `AIStatusPill.tsx`, `AssistantLayers.tsx` (Escape stack), `EmptyState.tsx` |
| Failure reasons and the no-evidence explainer | `failureReasons.ts`, `FailureNotice.tsx`, `NoEvidenceExplainer.tsx` |
| Turn controls, announcer, feed keys | `TurnControls.tsx`, `TurnAnnouncer.tsx`, `transcriptKeys.ts` |
| @-mention picker and / commands | `ContextMentions.tsx`, `contextMentionApi.ts`, `commands.ts`; keys in `../copilot/CoPilotComposer.tsx` |
| Suggested graph views | `graphSuggestions.ts` (`graphSuggestions`, `graphViewLabel`), `showOnGraph.ts` (`showOnGraphSchema`, `showOnGraphStep`) |
| The graph itself | `../graph/` (`GraphPage.tsx`, `GraphCommands.ts`; see `../../AGENTS.md`) |

## CONVENTIONS
- Unknown renderer keys show a visible "renderer unavailable" message; never drop or reinterpret
  saved data (`registry.test.tsx`).
- Tool cards load (`import(/* @vite-ignore */ …)`) from `/api/assistant/cards/<route>` (the
  profile row id, e.g. `tool-search-evidence`) only when the entry's `plugin` equals
  `step.plugin` and `supportedToolVersions` includes `step.tool_version`; otherwise
  `GenericToolCard`. A tool with no entry always renders generically.
- Cards use `props.runtime.createElement`/`Fragment` only — no React or other imports. A loaded
  card renders inside `CardBoundary`; one that cannot load shows "Card unavailable. Showing the
  recorded fields." above the generic fields. Card styles live in `cards.css` (imported by
  `RuntimeToolCard.tsx`), the only CSS file here.
- `[[id]]` markers become `[n]` `CitationMarker` buttons opening the source pane. Citations are
  numbered by first appearance (`citationNumbers`); a saved source tab keeps its array index
  (`referenceIndex`) and shows the citation number.
- Source cues: the label of each cited document comes from `GET /api/sources/{id}`
  (`source_label`), read once per token and evidence id for the page's life (`sourceCues.tsx`).
  A document the reader cannot read gets no label. Labels are never raw ids.
- Hidden turns arrive in place: the server sends a `HiddenTurn` (`hidden: true`, `notice`) at the
  turn's position and `../copilot/CoPilotTranscript.tsx` renders its `notice` as a feed article.
  No count, no names, no gap line.
- Polling: the conversation every 3 s (`../copilot/useConversations.ts`) and step traces every
  3 s (`useStepTrace.ts`), each with an `AbortController` and paused while the page is hidden.
- The transcript is an APG feed of `article`s with one roving Tab stop. Exactly one polite
  announcer (`TurnAnnouncer`) reports turns that finish during the session. Inside a turn,
  loading lines are plain text and errors are `role="alert"`. Focus never moves without a user
  action.
- The @ picker keeps DOM focus in the textarea (textbox role; `aria-autocomplete`,
  `aria-haspopup="listbox"`, `aria-controls`, `aria-activedescendant`). Up/Down move, Enter or Tab
  attach, Shift+Enter previews the entity in the source pane, Escape closes and keeps the text. Escape closes only the top layer of
  `AssistantLayers` (menu, preview, Conversations overlay, source pane); with no layer open it is
  not consumed.
- Failure codes map through `failureReasons.ts`; an unknown code is `unexpected`. The stored
  sentence stays visible as "Details: …". No action retries on its own.
- "Edit question" and "Run again" (`TurnControls.tsx`) post `source_turn_id` with
  `source_relation` `edit` or `regenerate`; turns show "Edited from" / "Rerun of" the source
  turn, and a hidden source reads "an earlier turn".
- Proposal drafts from an answer (`AnalyticalAnswer.tsx` `sourcesDraft`) are task drafts whose
  proof is the first cited document (with its quote) and whose `origin {kind: "assistant",
  conversation_id, turn_id}` comes from the rendered turn, never from user input. The pane opens
  the draft in `../proposals/ProposalDialog.tsx`; nothing is submitted without the user.
- Graph views run only on a click. A completed, unrefused `analyze_path`, `compare_objects` or
  `suggest_graph_view` step that returned references offers its view under "Suggested graph
  views" (`ChatRun.tsx`) and on its card (`onShowOnGraph`, checked against `showOnGraphSchema`; a
  failed check shows "This graph view is unavailable."). A click turns the view into a co-pilot
  step (`showOnGraphStep`: `open_graph`, `graph_find_path` or `open_compare`) and runs it through
  `../copilot/stepRunner.ts`. Next steps of an answer (`../copilot/NextStepChips.tsx`, toolbar
  "Next steps") follow the same rule.
- Trace call payloads (`analyticalTrace.ts`) carry four optional fields with defaults:
  `other_object_id` `""`, `max_hops` `0`, `follow_direction` `false`, `object_ids` `[]`. The
  server leaves them out at their defaults, so older steps read as before.

## ANTI-PATTERNS
- Changing the conversation API, payloads, polling or storage without a plan saying so.
- Editing the privacy notice, the "No AI · stays in Ontograph" line or the read-only text in
  `../copilot/CoPilotComposer.tsx` and `EmptyState.tsx`.
- Hand-editing a plugin's generated `card.js` (source is `card.tsx` in the backend plugin;
  regenerate with `node web/scripts/assistant-cards.mjs`).
- Adding conversation pins, published-run pinning, legacy case runs or marking cues: they were
  removed.
