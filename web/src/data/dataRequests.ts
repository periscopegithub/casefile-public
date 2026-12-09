import type { z } from "zod";
import type { JsonValue } from "../entities/entityContracts";
import type { Api } from "../proposals/useProposalData";
import { uploadContentType } from "./datasetMapping";

type Payload = Readonly<Record<string, JsonValue>>;
export type Download = { readonly blob: Blob; readonly disposition: string | null };

export class DataRequests {
  private readonly controller = new AbortController();
  private readonly ids = new Map<string, string>();
  private pending = false;
  constructor(private readonly api: Api) {}
  stop() { this.controller.abort(); }
  get active() { return !this.controller.signal.aborted; }
  forget(path: string) {
    for (const key of this.ids.keys()) if (key.startsWith(`[${JSON.stringify(path)},`)) this.ids.delete(key);
  }

  async get<T>(path: string, schema: z.ZodType<T>): Promise<T | null> {
    const raw = await this.api.get(path, { signal: this.controller.signal }).json();
    return this.active ? schema.parse(raw) : null;
  }

  async download(path: string): Promise<Download | null> {
    const response = await this.api.get(path, { signal: this.controller.signal });
    const blob = await response.blob();
    return this.active ? { blob, disposition: response.headers.get("Content-Disposition") } : null;
  }

  post<T>(path: string, payload: Payload, schema: z.ZodType<T>): Promise<T | null> {
    const key = JSON.stringify([path, payload]);
    return this.write(schema, () => {
      const requestId = this.ids.get(key) ?? crypto.randomUUID();
      this.ids.set(key, requestId);
      return this.api.post(path, { json: { ...payload, request_id: requestId }, signal: this.controller.signal }).json();
    });
  }

  send<T>(path: string, payload: Payload | null, schema: z.ZodType<T>): Promise<T | null> {
    return this.write(schema, () => this.api.post(path, payload === null
      ? { signal: this.controller.signal }
      : { json: payload, signal: this.controller.signal }).json());
  }

  upload<T>(path: string, file: File, schema: z.ZodType<T>): Promise<T | null> {
    return this.write(schema, () => this.api.post(path, {
      body: file, searchParams: { filename: file.name }, signal: this.controller.signal,
      headers: { "Content-Type": uploadContentType(file.name) },
    }).json());
  }

  private async write<T>(schema: z.ZodType<T>, request: () => Promise<unknown>): Promise<T | null> {
    if (this.pending || !this.active) return null;
    this.pending = true;
    try {
      const raw = await request();
      return this.active ? schema.parse(raw) : null;
    } finally { this.pending = false; }
  }
}
