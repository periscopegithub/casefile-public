import { z } from "zod";

export const connectionTestSchema = z.object({
  id: z.string().min(1), status: z.enum(["queued", "running", "completed", "failed", "cancelled"]),
  error: z.string().nullable(),
});
export type ConnectionTest = z.infer<typeof connectionTestSchema>;
export function testInProgress(test: ConnectionTest | null): boolean {
  return test?.status === "queued" || test?.status === "running";
}
