import type { ComponentProps } from "react";

import { cn } from "../../lib/utils";

const box =
  "border-input bg-card h-9 rounded-md border px-3 text-sm aria-invalid:border-destructive disabled:opacity-50";

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(box, "placeholder:text-muted-foreground w-full min-w-0", className)} {...props} />;
}

export function NativeSelect({ className, ...props }: ComponentProps<"select">) {
  return <select className={cn(box, "pr-2", className)} {...props} />;
}
