import { zodResolver } from "@hookform/resolvers/zod";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useParams } from "react-router";

import { type Schemas, api, read } from "@/api/client";
import { useMe, userQuery, useUserChanges } from "@/api/users";
import { AuditTable } from "@/components/AuditTable";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PageTitle } from "@/components/Layout";
import { Loading, PagedTable } from "@/components/PagedTable";
import { TokenDialog } from "@/components/TokenDialog";
import { UserBadges } from "@/components/UserBadges";
import { Badge } from "@/components/ui/badge";
import { Td, Th } from "@/components/ui/table";
import { browserName, formatDateTime, plural, words } from "@/lib/format";
import { email, showFieldErrors } from "@/lib/forms";
import { notify } from "@/lib/notices";
import { Field } from "@shared/components/Field";
import { Button, buttonVariants } from "@shared/components/ui/button";
import { Card } from "@shared/components/ui/card";
import { Icon } from "@shared/components/ui/icons";
import { z } from "@shared/lib/zod";

type User = Schemas["UserResponse"];
type Session = Schemas["SessionResponse"];

const PAGE = 10;

export function UserPage() {
  const { userId = "" } = useParams();
  const user = useQuery(userQuery(userId));

  return (
    <>
      <Link
        to="/users"
        className="text-muted-foreground hover:text-foreground mb-2 inline-flex items-center gap-1"
      >
        <Icon name="chevronLeft" />
        All users
      </Link>
      {user.isPending && <Loading />}
      {user.isError && <ErrorMessage error={user.error} />}
      {user.data && <UserDetail key={userId} user={user.data} />}
    </>
  );
}

function UserDetail({ user }: { user: User }) {
  const [auditPage, setAuditPage] = useState(1);
  const link = buttonVariants({ variant: "link", size: "inline" });

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-5">
      <div>
        <PageTitle actions={<UserBadges user={user} />}>{user.email}</PageTitle>
        <p className="text-muted-foreground -mt-2">
          Created {formatDateTime(user.created_at)}. Last login:{" "}
          {user.last_login_at ? formatDateTime(user.last_login_at) : "never"}.
        </p>
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Profile key={`${user.email} ${user.full_name}`} user={user} />
        <Access user={user} />
      </div>
      <Sessions user={user} />
      <Card
        title="What admins did with this user"
        actions={
          <span className="flex gap-4">
            <Link to={`/audit-log?actor_id=${user.id}`} className={link}>
              What this user did
            </Link>
            <Link to={`/usage?user_id=${user.id}`} className={link}>
              Usage
            </Link>
          </span>
        }
      >
        <AuditTable
          query={{ target_id: user.id, limit: PAGE, offset: (auditPage - 1) * PAGE }}
          onPage={setAuditPage}
        />
      </Card>
    </div>
  );
}

const profile = z.object({ email, full_name: z.string().max(200, "At most 200 characters") });

function Profile({ user }: { user: User }) {
  const { update } = useUserChanges(user.id);
  const [error, setError] = useState<Error>();
  const [newEmail, setNewEmail] = useState<string>();
  const form = useForm({
    resolver: zodResolver(profile),
    defaultValues: { email: user.email, full_name: user.full_name ?? "" },
  });
  const { errors, isSubmitting, isDirty } = form.formState;

  // Only what changed: another admin may have changed the rest in the meantime.
  const changes = (values: z.infer<typeof profile>) => ({
    ...(values.email.toLowerCase() !== user.email && { email: values.email }),
    ...(values.full_name.trim() !== (user.full_name ?? "") && { full_name: values.full_name }),
  });

  const save = async (values: z.infer<typeof profile>) => {
    setError(undefined);

    try {
      await update(changes(values));
      notify("Profile saved");
    } catch (caught) {
      if (!showFieldErrors(form, caught as Error)) setError(caught as Error);
    }
  };

  const submit = form.handleSubmit(async (values) => {
    if (changes(values).email) setNewEmail(values.email);
    else await save(values);
  });

  return (
    <Card title="Profile">
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Email"
          type="email"
          autoComplete="off"
          error={errors.email?.message}
          {...form.register("email")}
        />
        <Field
          label="Full name"
          autoComplete="off"
          error={errors.full_name?.message}
          {...form.register("full_name")}
        />
        {error && <ErrorMessage error={error} />}
        <Button type="submit" className="justify-self-start" disabled={!isDirty || isSubmitting}>
          Save
        </Button>
      </form>
      {newEmail && (
        <ConfirmDialog
          title="Change the email address?"
          action="Change email"
          run={() => save(form.getValues())}
          onClose={() => setNewEmail(undefined)}
        >
          <p>
            From now on they log in as <strong className="break-all">{newEmail}</strong>.{" "}
            <EndsLogins user={user} />
          </p>
        </ConfirmDialog>
      )}
    </Card>
  );
}

type Action = "status" | "role" | "password";

function Access({ user }: { user: User }) {
  const { update, resetPassword } = useUserChanges(user.id);
  const [asking, setAsking] = useState<Action>();
  const [token, setToken] = useState<Schemas["PasswordTokenResponse"]>();
  const close = () => setAsking(undefined);
  const isAdmin = user.role === "admin";

  return (
    <Card title="Access">
      <div className="grid gap-4">
        <Row
          label="Role"
          value={isAdmin ? "Admin" : "User"}
          action={isAdmin ? "Make a normal user" : "Make an admin"}
          onClick={() => setAsking("role")}
        />
        <Row
          label="Account"
          value={user.is_active ? "Active" : "Disabled"}
          action={user.is_active ? "Disable" : "Enable"}
          onClick={() => setAsking("status")}
        />
        <Row
          label="Password"
          value={user.has_password ? "Set" : "Not set yet"}
          action={user.has_password ? "Reset" : "New token"}
          disabled={!user.is_active}
          onClick={() => setAsking("password")}
        />
      </div>
      {asking === "role" && (
        <ConfirmDialog
          title={isAdmin ? "Take away the admin role?" : "Make this user an admin?"}
          action={isAdmin ? "Make a normal user" : "Make an admin"}
          destructive={isAdmin}
          done={isAdmin ? "Now a normal user" : "Now an admin"}
          run={() => update({ role: isAdmin ? "user" : "admin" })}
          onClose={close}
        >
          <p>
            {isAdmin
              ? "They can still chat, but can't open this portal or load documents."
              : "They can manage all users, also you, and load documents."}{" "}
            <EndsLogins user={user} />
          </p>
        </ConfirmDialog>
      )}
      {asking === "status" && (
        <ConfirmDialog
          title={user.is_active ? "Disable this user?" : "Enable this user?"}
          action={user.is_active ? "Disable" : "Enable"}
          destructive={user.is_active}
          done={user.is_active ? "User disabled" : "User enabled"}
          run={() => update({ is_active: !user.is_active })}
          onClose={close}
        >
          <p>
            {user.is_active ? (
              <>
                They can't log in until you enable them again. <EndsLogins user={user} />
              </>
            ) : (
              "They can log in again with their old password."
            )}
          </p>
        </ConfirmDialog>
      )}
      {asking === "password" && (
        <ConfirmDialog
          title={user.has_password ? "Reset the password?" : "Make a new token?"}
          action={user.has_password ? "Reset password" : "Make a token"}
          destructive={user.has_password}
          run={async () => setToken(await resetPassword())}
          onClose={close}
        >
          <p>
            {user.has_password && "Their password stops working at once. "}
            You get a one-time token for them to choose a new one. An earlier token stops working.{" "}
            <EndsLogins user={user} />
          </p>
        </ConfirmDialog>
      )}
      {token && !asking && (
        <TokenDialog token={token} user={user} onClose={() => setToken(undefined)} />
      )}
    </Card>
  );
}

function Row({
  label,
  value,
  action,
  disabled,
  onClick,
}: {
  label: string;
  value: string;
  action: string;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span>
        <span className="text-muted-foreground block text-xs">{label}</span>
        {value}
      </span>
      <Button variant="outline" size="sm" disabled={disabled} onClick={onClick}>
        {action}
      </Button>
    </div>
  );
}

/** What the change does to the user's logins, for the confirmations. */
function EndsLogins({ user }: { user: User }) {
  const me = useMe();
  const count = user.active_sessions;

  return (
    <>
      {count > 0 ? `This ends ${plural(count, "active session")}.` : "They have no active session."}
      {me.data?.id === user.id && <strong> This is you: you will be logged out.</strong>}
    </>
  );
}

function Sessions({ user }: { user: User }) {
  const { endSession, endSessions } = useUserChanges(user.id);
  const [page, setPage] = useState(1);
  const [ending, setEnding] = useState<Session | "all">();
  const paging = { limit: PAGE, offset: (page - 1) * PAGE };
  const sessions = useQuery({
    queryKey: ["users", "sessions", user.id, paging],
    queryFn: () =>
      read(
        api.GET("/api/v1/admin/users/{user_id}/sessions", {
          params: { path: { user_id: user.id }, query: paging },
        }),
      ),
    placeholderData: keepPreviousData,
  });

  return (
    <Card
      title="Sessions"
      actions={
        <Button
          variant="outline"
          size="sm"
          disabled={user.active_sessions === 0}
          onClick={() => setEnding("all")}
        >
          End all
        </Button>
      }
    >
      <PagedTable
        label="Sessions"
        query={sessions}
        empty="They have not logged in lately."
        onPage={setPage}
        head={
          <>
            <Th>App</Th>
            <Th>Started</Th>
            <Th>Last used</Th>
            <Th>Address</Th>
            <Th>Browser</Th>
            <Th>Status</Th>
          </>
        }
        row={(session) => (
          <tr key={session.id}>
            <Td>{session.app === "admin" ? "Portal" : "Chat"}</Td>
            <Td className="whitespace-nowrap">{formatDateTime(session.created_at)}</Td>
            <Td className="whitespace-nowrap">{formatDateTime(session.last_used_at)}</Td>
            <Td>{session.ip ?? "—"}</Td>
            <Td className="max-w-56 truncate" title={session.user_agent ?? undefined}>
              {session.user_agent ? browserName(session.user_agent) : "—"}
            </Td>
            <Td>
              {session.active ? (
                <span className="flex items-center justify-between gap-3">
                  <Badge tone="success">Active</Badge>
                  <Button variant="link" size="inline" onClick={() => setEnding(session)}>
                    End
                  </Button>
                </span>
              ) : (
                <span className="text-muted-foreground">
                  {session.revoke_reason ? words(session.revoke_reason) : "Expired"}
                </span>
              )}
            </Td>
          </tr>
        )}
      />
      {ending && (
        <ConfirmDialog
          title={ending === "all" ? "End all sessions?" : "End this session?"}
          action={ending === "all" ? "End all" : "End session"}
          destructive
          done={ending === "all" ? "All sessions ended" : "Session ended"}
          run={() => (ending === "all" ? endSessions() : endSession(ending.id))}
          onClose={() => setEnding(undefined)}
        >
          <p>
            {ending === "all" ? (
              <EndsLogins user={user} />
            ) : (
              `This ends the ${ending.app === "admin" ? "portal" : "chat"} session from ${ending.ip ?? "an unknown address"}.`
            )}{" "}
            They can log in again with their password.
          </p>
        </ConfirmDialog>
      )}
    </Card>
  );
}
