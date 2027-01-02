import { useSearchParams } from "react-router";

export const PAGE_SIZE = 25;

/** Filters and the page number live in the address, so Back and a reload keep them. */
export function useFilters() {
  const [params, setParams] = useSearchParams();
  const page = Math.max(1, Math.trunc(Number(params.get("page"))) || 1);

  return {
    get: (name: string) => params.get(name) ?? undefined,
    paging: { limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE },

    /** An empty value removes a filter. Another filter starts at page 1 again. */
    set: (changes: Record<string, string | undefined>) =>
      setParams((old) => {
        const next = new URLSearchParams(old);
        next.delete("page");

        for (const [name, value] of Object.entries(changes)) {
          if (value) next.set(name, value);
          else next.delete(name);
        }

        return next;
      }),
  };
}

export type Filters = ReturnType<typeof useFilters>;
