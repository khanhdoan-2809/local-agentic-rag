import type { ReactNode } from "react";

import { cn } from "../../lib/utils";

export function Card({
  title,
  actions,
  className,
  children,
}: {
  title?: string;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={cn("bg-card rounded-lg border p-5", className)}>
      {title && (
        <div className="mb-4 flex min-h-8 flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold">{title}</h2>
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}
