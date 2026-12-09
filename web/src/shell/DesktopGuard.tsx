import { useEffect, useState } from "react";
import type { ReactNode } from "react";

const notice = "Ontograph needs a desktop browser window at least 1280 × 720 pixels. Widen this window to continue.";
const isDesktop = () => window.innerWidth >= 1280 && window.innerHeight >= 720;

export function DesktopGuard({ children }: { readonly children: ReactNode }) {
  const [desktop, setDesktop] = useState(isDesktop);
  useEffect(() => {
    const resize = () => setDesktop(isDesktop());
    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, []);
  if (desktop) return <>{children}</>;
  return (
    <div role="status" className="flex min-h-screen items-center justify-center bg-background p-6 text-foreground">
      <p className="max-w-md text-center text-sm">{notice}</p>
    </div>
  );
}
