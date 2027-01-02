import { useMutation } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ErrorMessage } from "@/components/ErrorMessage";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";

/** Says what will happen, and stays open with the reason when it doesn't. */
export function ConfirmDialog({
  title,
  action,
  destructive,
  run,
  onClose,
  children,
}: {
  title: string;
  action: string;
  destructive?: boolean;
  run: () => Promise<unknown>;
  onClose: () => void;
  children: ReactNode;
}) {
  const mutation = useMutation({ mutationFn: run, onSuccess: onClose });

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
