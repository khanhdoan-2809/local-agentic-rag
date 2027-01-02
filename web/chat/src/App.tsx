import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";

import { ErrorMessage } from "@/components/ErrorMessage";
import { APP_NAME } from "@/lib/app";
import { ChatPage } from "@/pages/ChatPage";
import { LoginPage } from "@/pages/LoginPage";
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

  if (status === "starting") return <Starting />;
  return status === "in" ? <ChatPage /> : <LoginPage />;
}

function Starting() {
  const { problem, tryAgain } = useFirstLogin();

  if (!problem) {
    return (
      <p role="status" className="text-muted-foreground py-10 text-center">
        Đang tải…
      </p>
    );
  }

  return (
    <SmallPage title={APP_NAME}>
      <div className="grid gap-4">
        <ErrorMessage error={problem} />
        <Button onClick={tryAgain}>Thử lại</Button>
      </div>
    </SmallPage>
  );
}
