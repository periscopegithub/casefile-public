import { useCallback, useRef } from "react";
import { useLocation, useNavigate } from "react-router";
import { toast } from "sonner";
import { useApi } from "../api/session";
import { usePresentation } from "../api/usePresentation";
import { entityDetailSchema } from "../entities/detail/detailContracts";
import { waitForGraphCommands } from "../graph/GraphCommands";
import type { GraphCommandResult, GraphCommands } from "../graph/GraphCommands";
import type { AnswerOrigin, ProposalDraft } from "../proposals/proposalDraft";
import { href, routes } from "../router/routes";
import { STEP_UNAVAILABLE, graphSeed, navigateHref, parseStep, proposeDraft } from "./uiActions";
import type { StepInput, UiStep } from "./uiActions";

export type StepHost = { readonly ask: (question: string) => unknown; readonly propose: (draft: ProposalDraft) => void };
export type StepRunner = (input: StepInput, origin?: AnswerOrigin) => Promise<void>;

type PresentStep = Extract<UiStep, { action: "graph_expand" | "graph_find_path" | "graph_filter_types" | "graph_select" }>;

const unavailable = () => { toast.error(STEP_UNAVAILABLE); };

// The graph's path finder shows its own outcome toast; never show the same sentence twice.
const shownAlready = (message: string) =>
  toast.getToasts().some(item => "title" in item && item.title === message);

function command(commands: GraphCommands, step: PresentStep): GraphCommandResult | Promise<GraphCommandResult> {
  switch (step.action) {
    case "graph_expand": return commands.expand(step.params.object_id);
    case "graph_find_path": return commands.findPath(step.params.from_id, step.params.to_id);
    case "graph_filter_types": return commands.filterTypes(step.params.type_ids);
    case "graph_select": return commands.select(step.params.object_ids);
  }
}

function graphAddress(seed: readonly string[]): string {
  return seed.length > 0 ? href("graph", { seed }) : href("graph");
}

function searchOf(address: string): string {
  const at = address.indexOf("?");
  return at === -1 ? "" : address.slice(at);
}

export function useStepRunner(host: StepHost): StepRunner {
  const navigate = useNavigate();
  const location = useLocation();
  const api = useApi();
  const { presentation } = usePresentation();
  const latest = useRef({ host, pathname: location.pathname, presentation });
  latest.current = { host, pathname: location.pathname, presentation };
  const presenting = useRef(false);

  const present = useCallback(async (step: PresentStep) => {
    if (presenting.current) return;
    presenting.current = true;
    try {
      let commands: GraphCommands;
      if (latest.current.pathname === routes.graph) {
        commands = await waitForGraphCommands();
      } else {
        const address = graphAddress(graphSeed(step));
        void navigate(address);
        commands = await waitForGraphCommands({ search: searchOf(address) });
      }
      const outcome = await command(commands, step);
      if (shownAlready(outcome.message)) return;
      if (outcome.ok) toast.success(outcome.message);
      else toast.error(outcome.message);
    } catch {
      unavailable();
    } finally {
      presenting.current = false;
    }
  }, [navigate]);

  const readEntity = useCallback(async (objectId: string) => {
    const raw = await api.get(`objects/${encodeURIComponent(objectId)}`).json();
    return entityDetailSchema.parse(raw).object;
  }, [api]);

  const openEntity = useCallback(async (objectId: string) => {
    const object = await readEntity(objectId);
    void navigate(href("entity", { typeId: object.type_id, objectId: object.id }));
  }, [navigate, readEntity]);

  return useCallback(async (input: StepInput, origin?: AnswerOrigin) => {
    try {
      const step = parseStep(input);
      if (!step) { unavailable(); return; }
      const { host: current, presentation: shown } = latest.current;
      switch (step.action) {
        case "open_entity":
          await openEntity(step.params.object_id);
          return;
        case "open_entities":
          if (!Object.hasOwn(shown?.object_types ?? {}, step.params.type_id)) { unavailable(); return; }
          void navigate(navigateHref(step));
          return;
        case "open_compare":
        case "open_graph":
        case "open_review":
        case "open_source":
          void navigate(navigateHref(step));
          return;
        case "graph_expand":
        case "graph_find_path":
        case "graph_filter_types":
        case "graph_select":
          await present(step);
          return;
        case "propose_link":
        case "propose_change":
          await Promise.all((step.action === "propose_link" ? [step.params.source_id, step.params.target_id]
            : [step.params.object_id]).map(readEntity));
          latest.current.host.propose(proposeDraft(step, origin));
          return;
        case "propose_entity":
          if (step.params.type_id !== undefined && !Object.hasOwn(shown?.object_types ?? {}, step.params.type_id)) {
            unavailable(); return;
          }
          current.propose(proposeDraft(step, origin));
          return;
        case "propose_retire_link":
        case "propose_task":
          current.propose(proposeDraft(step, origin));
          return;
        case "ask":
          void Promise.resolve(current.ask(step.params.question)).catch(() => undefined);
          return;
      }
    } catch {
      unavailable();
    }
  }, [navigate, openEntity, present, readEntity]);
}
