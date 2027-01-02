import type { ComponentProps } from "react";

import { cn } from "@shared/lib/utils";

export function Table({ className, ...props }: ComponentProps<"table">) {
  return (
    <div className="relative overflow-x-auto">
      <table className={cn("[&_tbody>tr:hover]:bg-muted/50 w-full text-left", className)} {...props} />
    </div>
  );
}

export function Th({ className, ...props }: ComponentProps<"th">) {
  return (
    <th
      scope="col"
      className={cn("text-muted-foreground h-10 border-b px-3 text-xs font-medium whitespace-nowrap", className)}
      {...props}
    />
  );
}

export function Td({ className, ...props }: ComponentProps<"td">) {
  return <td className={cn("border-b px-3 py-2.5", className)} {...props} />;
}
