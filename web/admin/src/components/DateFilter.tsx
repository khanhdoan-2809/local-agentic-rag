import type { ComponentProps } from "react";

import { Input } from "@shared/components/ui/input";

export function DateFilter({
  label,
  onChange,
  ...props
}: Omit<ComponentProps<"input">, "onChange"> & {
  label: string;
  onChange: (day: string) => void;
}) {
  return (
    <label className="grid gap-1">
      <span className="text-muted-foreground text-xs">{label}</span>
      <Input
        {...props}
        type="date"
        value={props.value ?? ""}
        className="w-36 sm:w-40"
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}
