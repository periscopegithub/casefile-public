export function slug(label: string, max = 40): string {
  return label.toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+/, "").slice(0, max).replace(/_+$/, "");
}

export function fieldId(path: string): string {
  return `type-${path.replaceAll(".", "-")}`;
}

export function resolvePath(path: string, known: ReadonlySet<string>): string {
  const parts = path.replace(/^definition\.?/, "").split(".").filter(Boolean);
  for (let size = parts.length; size > 0; size -= 1) {
    const candidate = parts.slice(0, size).join(".");
    if (known.has(candidate)) return candidate;
  }
  return "";
}
