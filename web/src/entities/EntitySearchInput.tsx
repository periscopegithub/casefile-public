import { useEffect, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import { Button } from "../ui/button";
import { Input } from "../ui/input";
import { MAX_QUERY, SEARCH_DEBOUNCE_MS } from "./entityUrlState";

export function EntitySearchInput({ value, onChange, plural }: {
  readonly value: string;
  readonly onChange: (q: string) => void;
  readonly plural: string;
}) {
  const [local, setLocal] = useState(value);
  const [shown, setShown] = useState(value);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latest = useRef(onChange);
  useEffect(() => { latest.current = onChange; }, [onChange]);
  useEffect(() => () => { if (timer.current !== null) clearTimeout(timer.current); }, []);

  const cancel = () => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
  };

  // An outside change (a tab switch, a back step) overwrites the box unless a newer keystroke is still waiting.
  if (value !== shown) {
    setShown(value);
    if (timer.current === null) setLocal(value);
  }

  const type = (next: string) => {
    setLocal(next);
    cancel();
    timer.current = setTimeout(() => {
      timer.current = null;
      latest.current(next);
    }, SEARCH_DEBOUNCE_MS);
  };

  const clear = () => {
    cancel();
    setLocal("");
    onChange("");
  };

  return (
    <div className="relative">
      <Search className="absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
      <Input type="search" aria-label={`Search ${plural}`} placeholder={`Search ${plural}…`} maxLength={MAX_QUERY}
        value={local} onChange={event => type(event.target.value)} className="bg-card pr-9 pl-9" />
      {local ? (
        <Button variant="ghost" size="icon-xs" className="absolute top-1/2 right-1 -translate-y-1/2"
          aria-label="Clear search" onClick={clear}>
          <X className="size-4" aria-hidden="true" />
        </Button>
      ) : null}
    </div>
  );
}
