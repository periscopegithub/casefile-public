import { HTTPError } from "ky";

export const LOAD_FAILED = "Unable to load entities. Check your connection and reload the page.";
export const COMPARE_FAILED = "Unable to load the comparison. Check your connection and reload the page.";
export const COMPARE_NOT_FOUND = "One or more of these entities could not be found.";

export async function failureMessage(error: unknown, fallback: string): Promise<string> {
  if (!(error instanceof HTTPError)) return fallback;
  try {
    const body: unknown = await error.response.clone().json();
    if (typeof body === "object" && body !== null && "detail" in body && typeof body.detail === "string") {
      return body.detail;
    }
  } catch {
    return fallback;
  }
  return fallback;
}

export function isAbort(error: unknown): boolean {
  return (error instanceof DOMException || error instanceof Error) && error.name === "AbortError";
}
