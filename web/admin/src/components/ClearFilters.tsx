import type { Filters } from "@/lib/useFilters";
import { Button } from "@shared/components/ui/button";

/** Only there while one of these filters is set. */
export function ClearFilters({ filters, names }: { filters: Filters; names: string[] }) {
  if (!names.some((name) => filters.get(name))) return null;

  return (
    <Button
      variant="ghost"
      onClick={() => filters.set(Object.fromEntries(names.map((name) => [name, undefined])))}
    >
      Clear filters
    </Button>
  );
}
