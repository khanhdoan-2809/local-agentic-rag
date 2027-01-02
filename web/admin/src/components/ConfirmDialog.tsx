import { useMutation } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { ErrorMessage } from "@/components/ErrorMessage";
import { notify } from "@/lib/notices";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";

interface Question {
  title: string;
  action: string;
  destructive?: boolean;
  /** Said after the dialog has closed. */
  done?: string;
  run: () => Promise<unknown>;
  children: ReactNode;
}

/** Says what will happen, and stays open with the reason when it doesn't. */
export function ConfirmDialog({ onClose, ...question }: Question & { onClose: () => void }) {
  // As it was asked: the data behind it changes before the dialog closes.
  const [{ title, action, destructive, done, run, children }] = useState<Question>(question);
  const mutation = useMutation({
    mutationFn: run,
    onSuccess: () => {
      if (done) notify(done);
      onClose();
    },
  });

  return (
    <Dialog title={title} onClose={onClose} closable={!mutation.isPending}>
      <div className="grid gap-3">
        {children}
        {mutation.error && <ErrorMessage error={mutation.error} />}
      </div>
      <DialogFooter>
        <Button variant="outline" disabled={mutation.isPending} onClick={onClose}>
          Cancel
        </Button>
        <Button
          variant={destructive ? "destructive" : "default"}
          disabled={mutation.isPending}
          onClick={() => mutation.mutate()}
        >
          {action}
        </Button>
      </DialogFooter>
    </Dialog>
  );
}
