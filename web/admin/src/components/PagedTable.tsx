import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ErrorMessage } from "@/components/ErrorMessage";
import { Table } from "@/components/ui/table";
import { formatNumber } from "@/lib/format";
import { Button } from "@shared/components/ui/button";

interface Page<Row> {
  items: Row[];
  total: number;
  limit: number;
  offset: number;
}

/** A table of one page of rows, with its loading, empty and error states. */
export function PagedTable<Row>({
  label,
  query,
  head,
  row,
  empty,
  onPage,
}: {
  label: string;
  query: UseQueryResult<Page<Row>>;
  head: ReactNode;
  row: (item: Row) => ReactNode;
  empty: string;
  onPage: (page: number) => void;
}) {
  if (query.isPending) return <Loading />;

  if (query.isError) {
    return (
      <div className="grid justify-items-start gap-3">
        <ErrorMessage error={query.error} />
        <Button variant="outline" size="sm" onClick={() => query.refetch()}>
          Try again
        </Button>
      </div>
    );
  }

  const { items, total, limit, offset } = query.data;
  const page = offset / limit + 1;

  if (items.length === 0) {
    return (
      <div className="text-muted-foreground grid justify-items-center gap-3 py-10">
        <p>{total === 0 ? empty : "There is nothing on this page any more."}</p>
        {total > 0 && (
          <Button variant="outline" size="sm" onClick={() => onPage(1)}>
            Go to the first page
          </Button>
        )}
      </div>
    );
  }

  return (
    <div aria-busy={query.isPlaceholderData} className="aria-busy:opacity-60">
      <Table aria-label={label}>
        <thead>
          <tr>{head}</tr>
        </thead>
        <tbody>{items.map(row)}</tbody>
      </Table>
      <div className="text-muted-foreground flex items-center justify-between gap-3 pt-3 tabular-nums">
        <span>
          {formatNumber(offset + 1)}–{formatNumber(offset + items.length)} of {formatNumber(total)}
        </span>
        {total > limit && (
          <span className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPage(page - 1)}>
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={offset + limit >= total}
              onClick={() => onPage(page + 1)}
            >
              Next
            </Button>
          </span>
        )}
      </div>
    </div>
  );
}

export function Loading() {
  return (
    <p role="status" className="text-muted-foreground py-10 text-center">
      Loading…
    </p>
  );
}
