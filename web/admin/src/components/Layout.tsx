import { type ReactNode, useEffect, useEffectEvent, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigationType } from "react-router";

import { AccountMenu } from "@/components/AccountMenu";
import { ChangePasswordDialog } from "@/components/ChangePasswordDialog";
import { Notice } from "@/components/Notice";
import { SkipLink } from "@shared/components/SkipLink";
import { cn } from "@shared/lib/utils";

const NAME = "Admin portal";
const PAGES = [
  { to: "/users", label: "Users" },
  { to: "/audit-log", label: "Audit log" },
  { to: "/usage", label: "Usage" },
];

export function Layout() {
  const [changing, setChanging] = useState(false);
  const { pathname } = useLocation();

  return (
    <>
      <SkipLink to="content">Skip to the content</SkipLink>
      <header className="bg-card z-10 border-b sm:sticky sm:top-0">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-1 px-4 py-2">
          <Link to="/users" className="flex items-center gap-2.5 rounded-md font-semibold">
            <img src="/favicon.svg" alt="" className="size-7" />
            {NAME}
          </Link>
          <nav className="order-last -mx-3 flex w-full gap-1 sm:order-none sm:mx-0 sm:w-auto">
            {PAGES.map(({ to, label }) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  cn(
                    "hover:bg-muted rounded-md px-3 py-1.5",
                    isActive ? "bg-muted font-medium" : "text-muted-foreground",
                  )
                }
              >
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto">
            <AccountMenu onChangePassword={() => setChanging(true)} />
          </div>
        </div>
      </header>
      <Content key={pathname} />
      <Notice />
      {changing && <ChangePasswordDialog onClose={() => setChanging(false)} />}
    </>
  );
}

/** A followed link starts at the top, also for the keyboard. Back keeps its place. */
function Content() {
  const main = useRef<HTMLElement>(null);
  const navigation = useNavigationType();

  const start = useEffectEvent(() => {
    if (navigation !== "PUSH") return;
    window.scrollTo(0, 0);
    main.current?.focus({ preventScroll: true });
  });

  useEffect(() => start(), []);

  return (
    <main
      ref={main}
      id="content"
      tabIndex={-1}
      className="mx-auto max-w-6xl px-4 pt-6 pb-16 outline-none"
    >
      <Outlet />
    </main>
  );
}

export function PageTitle({ children, actions }: { children: string; actions?: ReactNode }) {
  useEffect(() => {
    document.title = `${children} · ${NAME}`;
    return () => {
      document.title = NAME;
    };
  }, [children]);

  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <h1 className="text-xl font-semibold wrap-anywhere">{children}</h1>
      {actions}
    </div>
  );
}
