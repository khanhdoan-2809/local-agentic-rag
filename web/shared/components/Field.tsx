import { type ComponentProps, type ReactNode, useId, useState } from "react";

import { cn } from "../lib/utils";
import { Icon } from "./ui/icons";
import { Input } from "./ui/input";

type FieldProps = ComponentProps<"input"> & { label: string; hint?: string; error?: string };

/** A labelled input with its hint and its error. `end` is inside it, on the right. */
export function Field({ label, hint, error, end, ...props }: FieldProps & { end?: ReactNode }) {
  const id = useId();
  const noteId = `${id}-note`;

  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className="font-medium">
        {label}
      </label>
      <div className="relative">
        <Input id={id} aria-invalid={Boolean(error)} aria-describedby={noteId} {...props} />
        {end}
      </div>
      <p id={noteId} className={error ? "text-destructive text-xs" : "text-muted-foreground text-xs empty:hidden"}>
        {error ?? hint}
      </p>
    </div>
  );
}

/** Long passwords are easier to type when one can look at them. */
export function PasswordField({
  showLabel,
  className,
  ...props
}: Omit<FieldProps, "type"> & { showLabel: string }) {
  const [shown, setShown] = useState(false);

  return (
    <Field
      {...props}
      type={shown ? "text" : "password"}
      autoCapitalize="none"
      spellCheck={false}
      className={cn("pr-10", className)}
      end={
        <button
          type="button"
          aria-label={showLabel}
          aria-pressed={shown}
          title={showLabel}
          className="text-muted-foreground hover:text-foreground absolute inset-y-0 right-0 grid w-10 place-items-center rounded-md"
          onClick={() => setShown(!shown)}
        >
          <Icon name={shown ? "eyeOff" : "eye"} />
        </button>
      }
    />
  );
}
