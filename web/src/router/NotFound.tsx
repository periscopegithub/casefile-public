import { Link } from "react-router";

export function NotFound() {
  return (
    <section className="flex flex-col gap-2">
      <h1 className="font-heading text-2xl font-semibold text-foreground">Not found</h1>
      <p className="text-sm text-muted-foreground">There is no page at this address, or you can't open it.</p>
      <p className="text-sm">
        <Link to="/" className="text-primary underline-offset-4 hover:underline">Go to the dashboard</Link>
      </p>
    </section>
  );
}
