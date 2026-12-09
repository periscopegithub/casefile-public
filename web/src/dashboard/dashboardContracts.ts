import { z } from "zod";

export const typeCountSchema = z.object({ type_id: z.string(), label: z.string(), count: z.number().int().min(0) });
export const kpisSchema = z.object({
  types: z.array(typeCountSchema),
  links: z.number().int().min(0),
  awaiting_my_approval: z.number().int().min(0),
});

export type TypeCount = z.infer<typeof typeCountSchema>;
export type Kpis = z.infer<typeof kpisSchema>;
