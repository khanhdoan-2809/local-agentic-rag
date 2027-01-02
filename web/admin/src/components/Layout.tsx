import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { NavLink, Outlet } from "react-router";

import { done } from "@/api/client";
import { useMe } from "@/api/users";
import { ChangePasswordDialog } from "@/components/ChangePasswordDialog";
import { ErrorMessage } from "@/components/ErrorMessage";
import { logOut } from "@shared/api/login";
import { Button } from "@shared/components/ui/button";
import { cn } from "@shared/lib/utils";

const PAGES = [
  { to: "/users", label: "Users" },
  { to: "/audit-log", label: "Audit log" },
  { to: "/usage", label: "Usage" },
];

export function Layout() {
  const me = useMe();
  const logout = useMutation({ mutationFn: () => done(logOut()) });
  const [changing, setChanging] = useState(false);

  return (
    <div className="mx-auto grid max-w-6xl grid-cols-[minmax(0,1fr)] gap-6 px-4 pb-12">
      <header className="flex flex-wrap items-center gap-x-6 gap-y-2 border-b py-3">
        <span className="font-semibold">Admin portal</span>
        <nav className="flex gap-1">
          {PAGES.map(({ to, label }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                cn("rounded-md px-3 py-1.5 hover:bg-muted", isActive && "bg-muted font-medium")
              }
            >
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <span className="text-muted-foreground max-w-60 truncate">{me.data?.email}</span>
          <Button variant="ghost" size="sm" onClick={() => setChanging(true)}>
            Change password
          </Button>
          <Button
            variant="outline"
            size="sm"
            disabled={logout.isPending}
            onClick={() => logout.mutate()}
          >
            Log out
          </Button>
        </div>
      </header>
      {logout.error && <ErrorMessage error={logout.error} />}
      <main>
        <Outlet />
      </main>
      {changing && <ChangePasswordDialog onClose={() => setChanging(false)} />}
    </div>
  );
}

export function PageTitle({ children, actions }: { children: string; actions?: React.ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold wrap-anywhere">{children}</h1>
      {actions}
    </div>
  );
}
