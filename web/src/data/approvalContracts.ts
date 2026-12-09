import { z } from "zod";

export const approvalSchema = z.object({ can_approve: z.boolean(), reason: z.string().nullable() });
export type Approval = z.infer<typeof approvalSchema>;
