import type { TopHighlight } from "./graphModel";

export function graphHookEnabled(mode: string, search: string, config: { readonly qa: boolean }): boolean {
  return mode === "test" || (new URLSearchParams(search).get("qa") === "1" && config.qa === true);
}

export type GraphHookState = {
  readonly nodeIds: readonly string[]; readonly linkIds: readonly string[];
  readonly visibleNodeIds: readonly string[]; readonly visibleLinkIds: readonly string[];
  readonly selection: readonly string[]; readonly pinnedIds: readonly string[];
  readonly hiddenTypeIds: readonly string[]; readonly hiddenLinkTypeIds: readonly string[];
  readonly highlight: TopHighlight;
  readonly degrees: Readonly<Record<string, number>>; readonly radii: Readonly<Record<string, number>>;
  readonly alphas: Readonly<Record<string, number>>;
  readonly scaleByConnections: boolean; readonly showLinkLabels: boolean; readonly cardId: string | null;
  readonly loading: boolean; readonly settled: boolean; readonly zoom: number;
  readonly screen: (id: string) => { readonly x: number; readonly y: number } | null;
  readonly linkScreen: (id: string) => { readonly x: number; readonly y: number } | null;
};
