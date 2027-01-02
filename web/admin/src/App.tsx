import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";
import { Navigate, Route, Routes } from "react-router";

import { ErrorMessage } from "@/components/ErrorMessage";
import { Layout } from "@/components/Layout";
import { Loading } from "@/components/PagedTable";
import { AuditLogPage } from "@/pages/AuditLogPage";
import { LoginPage } from "@/pages/LoginPage";
import { SetPasswordPage } from "@/pages/SetPasswordPage";
import { UsagePage } from "@/pages/UsagePage";
import { UserPage } from "@/pages/UserPage";
import { UsersPage } from "@/pages/UsersPage";
import { loginStatus, onLoginChange } from "@shared/api/login";
import { useFirstLogin } from "@shared/api/useFirstLogin";
import { SmallPage } from "@shared/components/SmallPage";
import { Button } from "@shared/components/ui/button";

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

function Starting() {
  const { problem, tryAgain } = useFirstLogin();

  if (!problem) return <Loading />;

  return (
    <SmallPage title="Admin portal">
      <div className="grid gap-4">
        <ErrorMessage error={problem} />
        <Button onClick={tryAgain}>Try again</Button>
      </div>
    </SmallPage>
  );
}
