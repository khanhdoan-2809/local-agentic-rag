import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";
import { Navigate, Route, Routes } from "react-router";

import { ApiError, done } from "@/api/client";
import { loginStatus, onLoginChange, refresh } from "@/api/login";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Layout } from "@/components/Layout";
import { Loading } from "@/components/PagedTable";
import { Button } from "@/components/ui/button";
import { AuditLogPage } from "@/pages/AuditLogPage";
import { LoginPage, SmallPage } from "@/pages/LoginPage";
import { SetPasswordPage } from "@/pages/SetPasswordPage";
import { UsagePage } from "@/pages/UsagePage";
import { UserPage } from "@/pages/UserPage";
import { UsersPage } from "@/pages/UsersPage";

export function App() {
  const status = useSyncExternalStore(onLoginChange, loginStatus);
  const client = useQueryClient();

  useEffect(() => {
    if (status === "out") client.clear(); // the next person must not see it
  }, [status, client]);

  return (
    <Routes>
      <Route path="/set-password" element={<SetPasswordPage />} />
      {status === "starting" && <Route path="*" element={<Starting />} />}
      {/* At any address: after the login, the page they wanted opens. */}
      {status === "out" && <Route path="*" element={<LoginPage />} />}
      {status === "in" && (
        <Route element={<Layout />}>
          <Route path="/users" element={<UsersPage />} />
          <Route path="/users/:userId" element={<UserPage />} />
          <Route path="/audit-log" element={<AuditLogPage />} />
          <Route path="/usage" element={<UsagePage />} />
          <Route path="*" element={<Navigate to="/users" replace />} />
        </Route>
      )}
    </Routes>
  );
}

/** The page was opened or reloaded: is there still a login? */
function Starting() {
  const { mutate, error, isPending } = useMutation({ mutationFn: () => done(refresh(null)) });

  useEffect(() => mutate(), [mutate]);

  if (!error || isPending || (error instanceof ApiError && error.status === 401)) {
    return <Loading />;
  }

  return (
    <SmallPage title="Admin portal">
      <div className="grid gap-4">
        <ErrorMessage error={error} />
        <Button onClick={() => mutate()}>Try again</Button>
      </div>
    </SmallPage>
  );
}
