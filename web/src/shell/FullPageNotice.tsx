import type { ReactNode } from "react";

export function Mark({ className }: { readonly className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" className={className}>
      <path d="M12 2L3 7v10l9 5 9-5V7l-9-5z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M12 7l-5 3v4l5 3 5-3v-4l-5-3z" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  );
}

export function FullPageNotice({ title, children, actions }: {
  readonly title: string;
  readonly children: ReactNode;
  readonly actions?: ReactNode;
}) {
  return (
    <main className="flex min-h-0 flex-1 items-center justify-center bg-background p-8 text-foreground">
      <section className="flex w-full max-w-md flex-col gap-4 rounded-xl bg-card p-8 text-sm text-card-foreground ring-1 ring-foreground/10">
        <Mark className="size-8 text-primary" />
        <h1 className="font-heading text-xl font-semibold">{title}</h1>
        <div className="flex flex-col gap-3 text-muted-foreground [&_[role=alert]]:text-foreground">{children}</div>
        {actions && <div className="flex gap-2">{actions}</div>}
      </section>
    </main>
  );
}
