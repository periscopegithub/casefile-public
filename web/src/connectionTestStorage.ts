const prefix = "ontograph:connection-test:";
const accountPrefix = (accountId: string) => `${prefix}${encodeURIComponent(accountId)}:`;
const storageKey = (accountId: string, generation: string) => `${accountPrefix(accountId)}${encodeURIComponent(generation)}`;

export function clearConnectionTests(accountId?: string, generation?: string) {
  if (typeof localStorage === "undefined") return;
  const keep = accountId === undefined ? null : generation === undefined ? accountPrefix(accountId) : storageKey(accountId, generation);
  const keys = Array.from({ length: localStorage.length }, (_, index) => localStorage.key(index));
  for (const key of keys) {
    if (key?.startsWith(prefix) && !(keep && (generation === undefined ? key.startsWith(keep) : key === keep || key === `${keep}:pending`))) localStorage.removeItem(key);
  }
}

export function loadConnectionTest(accountId: string, generation: string) {
  clearConnectionTests(accountId, generation);
  if (typeof localStorage === "undefined") return null;
  const key = storageKey(accountId, generation);
  return { id: localStorage.getItem(key), pending: localStorage.getItem(`${key}:pending`) };
}

export function saveConnectionTestAttempt(accountId: string, generation: string, idempotencyKey: string) {
  if (typeof localStorage === "undefined") throw new Error("Browser storage is unavailable; the test was not submitted.");
  localStorage.setItem(`${storageKey(accountId, generation)}:pending`, idempotencyKey);
}

export function saveConnectionTest(scope: { readonly accountId: string; readonly generation: string }, id: string | null) {
  if (typeof localStorage === "undefined") return;
  const key = storageKey(scope.accountId, scope.generation);
  if (id === null) localStorage.removeItem(key);
  else localStorage.setItem(key, id);
  localStorage.removeItem(`${key}:pending`);
}
