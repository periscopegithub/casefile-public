import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { typeIcon } from "../shell/typeIcons";

const markup = new Map<string, string>();
const images = new Map<string, HTMLImageElement>();

export function iconSvg(icon: string): string {
  const cached = markup.get(icon);
  if (cached !== undefined) return cached;
  const svg = renderToStaticMarkup(createElement(typeIcon(icon), { size: 24, color: "white", strokeWidth: 2 }));
  markup.set(icon, svg);
  return svg;
}

export function getIconImage(icon: string): HTMLImageElement {
  const cached = images.get(icon);
  if (cached) return cached;
  const url = URL.createObjectURL(new Blob([iconSvg(icon)], { type: "image/svg+xml" }));
  const image = new Image();
  image.src = url;
  images.set(icon, image);
  return image;
}

export async function preloadIcons(names: Iterable<string>): Promise<void> {
  await Promise.all([...new Set(names)].map(name => new Promise<void>(resolve => {
    const image = getIconImage(name);
    if (image.complete) { resolve(); return; }
    image.addEventListener("load", () => resolve(), { once: true });
    image.addEventListener("error", () => resolve(), { once: true });
  })));
}
