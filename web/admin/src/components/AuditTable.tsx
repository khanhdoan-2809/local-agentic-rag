import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link } from "react-router";

import { type Schemas, api, read } from "@/api/client";
import type { paths } from "@/api/schema";
import { PagedTable } from "@/components/PagedTable";
import { Td, Th } from "@/components/ui/table";
import { formatDateTime, words } from "@/lib/format";
import { Button } from "@shared/components/ui/button";

type Entry = Schemas["AuditLogResponse"];
type Query = NonNullable<paths["/api/v1/admin/audit-logs"]["get"]["parameters"]["query"]>;

export function AuditTable({ query, onPage }: { query: Query; onPage: (page: number) => void }) {
  const [open, setOpen] = useState<string>();
  const entries = useQuery({
    queryKey: ["audit-logs", query],
    queryFn: () => read(api.GET("/api/v1/admin/audit-logs", { params: { query } })),
    placeholderData: keepPreviousData,
  });

  return (
    <PagedTable
      label="Audit log"
      query={entries}
      onPage={onPage}
      empty="No admin actions match."
      head={
        <>
          <Th>Time</Th>
          <Th>Admin</Th>
          <Th>Action</Th>
          <Th>Target</Th>
          <Th>
            <span className="sr-only">Details</span>
          </Th>
        </>
      }
      row={(entry) => (
        <Fragment key={entry.id}>
          <tr>
            <Td className="whitespace-nowrap">{formatDateTime(entry.created_at)}</Td>
            <Td className="min-w-44 wrap-anywhere">
              <Person id={entry.actor_id} email={entry.actor_email} />
            </Td>
            <Td className="whitespace-nowrap">{words(entry.action)}</Td>
            <Td className="min-w-44 wrap-anywhere">
              {entry.target_type === "user" ? (
                <Person id={entry.target_id} email={entry.target_email} />
              ) : (
                `${words(entry.target_type)}: ${entry.target_id === "." ? "all documents" : entry.target_id}`
              )}
            </Td>
            <Td className="text-right">
              <Button
                variant="link"
                size="inline"
                aria-expanded={open === entry.id}
                onClick={() => setOpen(open === entry.id ? undefined : entry.id)}
              >
                {open === entry.id ? "Hide" : "Details"}
              </Button>
            </Td>
          </tr>
          {open === entry.id && (
            <tr>
              <Td colSpan={5} className="bg-muted/50">
                <Details entry={entry} />
              </Td>
            </tr>
          )}
        </Fragment>
      )}
    />
  );
}

function Person({ id, email }: { id: string | null; email: string | null }) {
  if (!id) return "—";

  return (
    <Link to={`/users/${id}`} className="text-primary hover:underline">
      {email ?? "Deleted user"}
    </Link>
  );
}

function Details({ entry }: { entry: Entry }) {
  const changes = Object.entries(entry.changes);

  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1.5 [&_dt]:text-muted-foreground">
      {changes.map(([name, value]) => (
        <Fragment key={name}>
          <dt>{words(name)}</dt>
          <dd className="wrap-anywhere">
            {name === "sessions" ? (
              (value as string[]).join(", ")
            ) : entry.action === "USER_CREATED" ? (
              show((value as unknown[])[1])
            ) : Array.isArray(value) && value.length === 2 ? (
              <>
                <del className="text-muted-foreground">{show(value[0])}</del> →{" "}
                <strong>{show(value[1])}</strong>
              </>
            ) : (
              show(value)
            )}
          </dd>
        </Fragment>
      ))}
      <dt>IP address</dt>
      <dd>{entry.ip ?? "Unknown"}</dd>
      <dt>Request ID</dt>
      <dd className="font-mono text-xs wrap-anywhere">{entry.request_id ?? "None"}</dd>
    </dl>
  );
}

function show(value: unknown): string {
  if (value === null || value === "") return "(none)";
  if (typeof value === "boolean") return value ? "yes" : "no";
  return typeof value === "string" ? value : JSON.stringify(value);
}
