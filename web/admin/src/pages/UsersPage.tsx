import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { type Schemas, api, read } from "@/api/client";
import type { paths } from "@/api/schema";
import { ClearFilters } from "@/components/ClearFilters";
import { PageTitle } from "@/components/Layout";
import { NewUserDialog } from "@/components/NewUserDialog";
import { PagedTable } from "@/components/PagedTable";
import { TokenDialog } from "@/components/TokenDialog";
import { UserBadges } from "@/components/UserBadges";
import { Td, Th } from "@/components/ui/table";
import { formatDateTime } from "@/lib/format";
import { useFilters } from "@/lib/useFilters";
import { Button } from "@shared/components/ui/button";
import { Card } from "@shared/components/ui/card";
import { Icon } from "@shared/components/ui/icons";
import { Input, NativeSelect } from "@shared/components/ui/input";

type Query = NonNullable<paths["/api/v1/admin/users"]["get"]["parameters"]["query"]>;

export function UsersPage() {
  const client = useQueryClient();
  const filters = useFilters();
  const [adding, setAdding] = useState(false);
  const [created, setCreated] = useState<Schemas["CreateUserResponse"]>();

  const active = filters.get("is_active");
  const query: Query = {
    ...filters.paging,
    q: filters.get("q"),
    role: filters.get("role") as Query["role"],
    is_active: active === undefined ? undefined : active === "true",
    sort: (filters.get("sort") ?? "-created_at") as Query["sort"],
  };
  const users = useQuery({
    queryKey: ["users", "list", query],
    queryFn: () => read(api.GET("/api/v1/admin/users", { params: { query } })),
    placeholderData: keepPreviousData,
  });

  const sortable = (label: string, column: "created_at" | "last_login_at") => {
    const down = query.sort === `-${column}`;
    const up = query.sort === column;

    return (
      <Th aria-sort={down ? "descending" : up ? "ascending" : "none"}>
        <button
          type="button"
          className="hover:text-foreground"
          onClick={() => filters.set({ sort: down ? column : `-${column}` })}
        >
          {label} <span aria-hidden="true">{down ? "↓" : up ? "↑" : "↕"}</span>
        </button>
      </Th>
    );
  };

  return (
    <>
      <PageTitle
        actions={
          <Button onClick={() => setAdding(true)}>
            <Icon name="plus" />
            New user
          </Button>
        }
      >
        Users
      </PageTitle>
      <Card>
        <div className="mb-3 flex flex-wrap items-end gap-3">
          <form
            role="search"
            className="flex w-full gap-2 sm:w-auto"
            onSubmit={(event) => {
              event.preventDefault();
              filters.set({ q: String(new FormData(event.currentTarget).get("q")).trim() });
            }}
          >
            <Input
              key={query.q}
              name="q"
              type="search"
              aria-label="Email or name"
              placeholder="Email or name"
              maxLength={200}
              defaultValue={query.q ?? ""}
              className="sm:w-64"
            />
            <Button type="submit" variant="outline">
              Search
            </Button>
          </form>
          <NativeSelect
            aria-label="Role"
            value={query.role ?? ""}
            onChange={(event) => filters.set({ role: event.target.value })}
          >
            <option value="">All roles</option>
            <option value="user">Users</option>
            <option value="admin">Admins</option>
          </NativeSelect>
          <NativeSelect
            aria-label="Status"
            value={active ?? ""}
            onChange={(event) => filters.set({ is_active: event.target.value })}
          >
            <option value="">Active and disabled</option>
            <option value="true">Active</option>
            <option value="false">Disabled</option>
          </NativeSelect>
          <ClearFilters filters={filters} names={["q", "role", "is_active"]} />
        </div>
        <PagedTable
          label="Users"
          query={users}
          empty="No users match."
          onPage={(page) => filters.set({ page: String(page) })}
          head={
            <>
              <Th>Email</Th>
              <Th>Name</Th>
              <Th>Role</Th>
              <Th>Status</Th>
              {sortable("Last login", "last_login_at")}
              {sortable("Created", "created_at")}
            </>
          }
          row={(user) => (
            <tr key={user.id}>
              <Td className="min-w-44 wrap-anywhere">
                <Link to={`/users/${user.id}`} className="text-primary font-medium hover:underline">
                  {user.email}
                </Link>
              </Td>
              <Td>{user.full_name ?? "—"}</Td>
              <Td>{user.role === "admin" ? "Admin" : "User"}</Td>
              <Td>
                <UserBadges user={user} />
              </Td>
              <Td className="whitespace-nowrap">
                {user.last_login_at ? formatDateTime(user.last_login_at) : "Never"}
              </Td>
              <Td className="whitespace-nowrap">{formatDateTime(user.created_at)}</Td>
            </tr>
          )}
        />
      </Card>
      {adding && (
        <NewUserDialog
          onClose={() => setAdding(false)}
          onCreated={(result) => {
            setAdding(false);
            setCreated(result);
            void client.invalidateQueries();
          }}
        />
      )}
      {created && (
        <TokenDialog
          token={created.password_token}
          user={created.user}
          onClose={() => setCreated(undefined)}
        />
      )}
    </>
  );
}
