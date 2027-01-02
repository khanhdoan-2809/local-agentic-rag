import type { Schemas } from "@/api/client";
import { AuditTable } from "@/components/AuditTable";
import { ClearFilters } from "@/components/ClearFilters";
import { DateFilter } from "@/components/DateFilter";
import { PageTitle } from "@/components/Layout";
import { UserFilter } from "@/components/UserFilter";
import { localMidnight, words } from "@/lib/format";
import { useFilters } from "@/lib/useFilters";
import { Card } from "@shared/components/ui/card";
import { NativeSelect } from "@shared/components/ui/input";

type Action = Schemas["AuditAction"];

const ACTIONS: Record<Action, true> = {
  USER_CREATED: true,
  USER_UPDATED: true,
  USER_ROLE_CHANGED: true,
  USER_DISABLED: true,
  USER_ENABLED: true,
  PASSWORD_RESET_ISSUED: true,
  SESSION_REVOKED: true,
  CORPUS_INGEST_REQUESTED: true,
};

export function AuditLogPage() {
  const filters = useFilters();
  const from = filters.get("from");
  const to = filters.get("to");

  return (
    <>
      <PageTitle>Audit log</PageTitle>
      <Card>
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <label className="grid gap-1">
            <span className="text-muted-foreground text-xs">Action</span>
            <NativeSelect
              value={filters.get("action") ?? ""}
              onChange={(event) => filters.set({ action: event.target.value })}
            >
              <option value="">All actions</option>
              {Object.keys(ACTIONS).map((action) => (
                <option key={action} value={action}>
                  {words(action)}
                </option>
              ))}
            </NativeSelect>
          </label>
          <DateFilter label="From" value={from} max={to} onChange={(day) => filters.set({ from: day })} />
          <DateFilter label="To" value={to} min={from} onChange={(day) => filters.set({ to: day })} />
          <UserFilter
            label="Admin"
            userId={filters.get("actor_id")}
            onChange={(id) => filters.set({ actor_id: id })}
          />
          <ClearFilters filters={filters} names={["action", "from", "to", "actor_id"]} />
        </div>
        <AuditTable
          query={{
            ...filters.paging,
            action: filters.get("action") as Action | undefined,
            actor_id: filters.get("actor_id"),
            from: from && localMidnight(from),
            to: to && localMidnight(to, 1),
          }}
          onPage={(page) => filters.set({ page: String(page) })}
        />
      </Card>
    </>
  );
}
