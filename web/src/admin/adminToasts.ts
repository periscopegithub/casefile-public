import { toast } from "sonner";

export function conflictToast(message: string, onReload: () => void): void {
  toast.error(message, { id: "admin-conflict", duration: Infinity, action: { label: "Reload", onClick: onReload } });
}
