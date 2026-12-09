const FILENAME = /filename\s*=\s*(?:"([^"]*)"|([^;\s]+))/i;

export function filenameFrom(disposition: string | null, fallback: string): string {
  const match = disposition === null ? null : FILENAME.exec(disposition);
  const raw = match?.[1] ?? match?.[2] ?? "";
  const name = raw.split(/[\\/]/).pop()?.trim() ?? "";
  return name === "" || name === "." || name === ".." ? fallback : name;
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
