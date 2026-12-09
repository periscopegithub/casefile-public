import { Link } from "react-router";
import { toast } from "sonner";
import { href } from "../router/routes";
import { proposalReceiptSchema } from "./proposalContracts";
import type { ProposalReceipt } from "./proposalContracts";
import type { ProposalPayload } from "./proposalPayload";
import type { Api } from "./useProposalData";

export function announceProposal(receipt: ProposalReceipt): void {
  if (receipt.status === "approved") {
    toast.success("Proposal approved automatically");
    return;
  }
  if (receipt.status !== "pending") return;
  toast.success("Proposal sent for approval", {
    description: (
      <Link className="text-primary underline-offset-4 hover:underline" to={href("review", { tab: "mine" })}>
        View my proposals
      </Link>
    ),
  });
}

export async function submitProposal(api: Api, payload: ProposalPayload): Promise<ProposalReceipt> {
  return proposalReceiptSchema.parse(await api.post("proposals", { json: payload }).json());
}
