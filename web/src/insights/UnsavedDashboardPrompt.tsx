import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";

export function UnsavedDashboardPrompt({ open, onKeep, onDiscard }: {
  readonly open: boolean; readonly onKeep: () => void; readonly onDiscard: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={next => { if (!next) onKeep(); }}>
      <DialogContent showCloseButton={false}>
        <DialogHeader>
          <DialogTitle>Leave dashboard editing?</DialogTitle>
          <DialogDescription>Your unsaved draft will be discarded. If a save result is uncertain, retry its exact
            request before leaving.</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button type="button" variant="outline" autoFocus onClick={onKeep}>Keep editing</Button>
          <Button type="button" variant="outline" onClick={onDiscard}>Discard draft and continue</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
