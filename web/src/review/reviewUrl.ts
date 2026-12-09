import { parseAsString, parseAsStringLiteral } from "nuqs";
import { href, routeTabs } from "../router/routes";
import type { RouteTab } from "../router/routes";

export const QUEUE_TABS = ["awaiting", "mine", "all"] as const;
export type QueueTab = (typeof QUEUE_TABS)[number];
export type ReviewTab = RouteTab<"review">;

export const reviewParsers = {
  tab: parseAsStringLiteral(routeTabs.review).withDefault("awaiting"),
  proposal: parseAsString.withDefault(""),
};

export const REVIEW_URL_OPTIONS = { shallow: false, history: "push" } as const;

const queueTabs: readonly string[] = QUEUE_TABS;

export function isQueueTab(tab: ReviewTab): tab is QueueTab {
  return queueTabs.includes(tab);
}

export function reviewHref(tab: ReviewTab, proposalId?: string): string {
  const base = href("review", { tab });
  return proposalId ? `${base}&${new URLSearchParams({ proposal: proposalId }).toString()}` : base;
}
