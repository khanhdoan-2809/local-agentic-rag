import { type ComponentProps, useId } from "react";

import { Input } from "@/components/ui/input";

/** A labelled input with its hint and its error. */
export function Field({
  label,
  hint,
  error,
  ...props
}: ComponentProps<"input"> & { label: string; hint?: string; error?: string }) {
  const id = useId();
  const noteId = `${id}-note`;

  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <Input id={id} aria-invalid={Boolean(error)} aria-describedby={noteId} {...props} />
      <p id={noteId} className={error ? "text-destructive text-xs" : "text-muted-foreground text-xs empty:hidden"}>
        {error ?? hint}
      </p>
    </div>
  );
}
