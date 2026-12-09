# web/scripts — build, verification, assistant-card and pre-production tooling

## OVERVIEW
Plain Node ESM `.mjs`: 27 files (about 1.7k lines) plus `assistant-test-screenshots.d.mts`. No
dependencies beyond `web/package.json`. 16 files serve the local build, verification and assistant
cards; the 11 `preproduction-*` files build and package the hosted pre-production frontend.
10 files are `*.test.mjs`: 7 run in the web vitest suite; the 3 `preproduction-*` tests are
excluded from it (`../vite.config.ts`) and run with their own config.

## BUILD, VERIFICATION AND CARDS
| Task | Entry | Safety |
|------|-------|--------|
| Isolated build (`pnpm --dir web build [-- --outDir <new dir>]`) | `build.mjs`, `build-safety.mjs`, `build-vite.mjs` (the Vite `releaseGuard` plugin and default temp `outDir`, loaded by `../vite.config.ts`) | safe: a new directory outside `web/`; hashes `web/dist` before and after and fails if it changed |
| Tested artifact (`pnpm --dir web verify:build [--outDir <new dir>] [--tests all\|graph]`, `--check <tested-artifact.json>`) | `verify-build.mjs`, `build-verification.mjs`, `build-inputs.mjs`, `build-backend.mjs` | safe, but heavy: `--tests all` runs tsc, the whole vitest suite (`vitest run src scripts`) and a build |
| Assistant cards (`node web/scripts/assistant-cards.mjs`) | `assistant-cards.mjs` | writes `src/harbor/assistant/tool_plugins/*/card.js` from each `card.tsx` |
| Browser-test screenshots | `assistant-test-screenshots.mjs` (imported by `src/assistant/TurnControls.browser.test.ts`, `src/assistant/ContextMentions.browser.test.ts` and `src/preproduction.browser.test.ts`) | safe |

`--tests graph` runs tsc, the 12 test files of `src/graph/` and `build-verification.test.mjs`
(the list in `build-verification.mjs` `verificationCommands`), then the build.

Live tests (the `scripts/` entries of the vitest `include` list in `../vite.config.ts`):
`assistant-card-browser.test.mjs`, `assistant-card-contract.test.mjs`,
`assistant-card-timeout.test.mjs`, `assistant-cards-drift.test.mjs`, `assistant-cards.test.mjs`,
`assistant-test-screenshots.test.mjs`, `build-verification.test.mjs`. Run them with
`pnpm --dir web exec vitest run scripts/<file>`.

## PRE-PRODUCTION
| Task | Entry | Safety |
|------|-------|--------|
| Hosted frontend build and package (`node web/scripts/preproduction-cli.mjs build\|package --manifest <abs json> --destination <new abs dir>`) | `preproduction-cli.mjs`, `preproduction-build*.mjs`, `preproduction-package.mjs`, `preproduction-contract.mjs`, `preproduction-http.mjs`, `preproduction-routing.mjs` | never deploys; `package` reads the origin secret from protected stdin |
| Tests | `preproduction-build.test.mjs`, `preproduction-package.test.mjs`, `preproduction-routing.test.mjs` | `pnpm --dir web exec vitest run -c scripts/preproduction-test.config.mjs` |

The hosted profile is off by default (README.md, Hosted mode).

## CONVENTIONS
- Edit a plugin's `card.tsx`, then regenerate with `node web/scripts/assistant-cards.mjs`;
  `assistant-cards-drift.test.mjs` fails on a stale `card.js`. The drift check of the final gate is
  `git status --porcelain` before and after the script, compared (no change expected).
- Outputs go to NEW absolute destinations only, outside `web/` and never overlapping `web/dist`
  (`build-safety.mjs` `assertIsolatedOutput`).
- Only a `--tests all` artifact is a tested artifact; `--tests graph` is focused verification.

## ANTI-PATTERNS
- Reusing, emptying or symlinking output directories, or aliasing `web/dist`.
- `vite build` without `--outDir`, or any build that writes `web/dist`.
