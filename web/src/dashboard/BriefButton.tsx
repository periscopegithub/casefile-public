import { Download } from "lucide-react";
import { useState } from "react";
import { errorMessage } from "../api/client";
import { useApi } from "../api/session";
import { Button } from "../ui/button";
import { saveBlob } from "./download";

export function BriefButton() {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function download() {
    setBusy(true);
    setError("");
    try {
      const text = await api.get("brief").text();
      saveBlob(new Blob([text], { type: "text/markdown;charset=utf-8" }), "ontograph-brief.md");
    } catch (cause: unknown) {
      setError(await errorMessage(cause));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col items-end gap-2">
      <Button type="button" variant="outline" disabled={busy} onClick={() => { void download(); }}>
        <Download aria-hidden="true" />
        {busy ? "Downloading…" : "Download brief"}
      </Button>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </div>
  );
}
