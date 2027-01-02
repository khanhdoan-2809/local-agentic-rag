import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, done, read } from "@/api/client";
import { ChangePasswordDialog } from "@/components/ChangePasswordDialog";
import { Conversations } from "@/components/Conversations";
import { Documents } from "@/components/Documents";
import { ErrorMessage } from "@/components/ErrorMessage";
import { forgetConversation, startNewConversation } from "@/conversation";
import { APP_NAME } from "@/lib/app";
import { formatNumber } from "@/lib/format";
import { logOut } from "@shared/api/login";
import { Button } from "@shared/components/ui/button";
import { cn } from "@shared/lib/utils";

export function Sidebar() {
  const [open, setOpen] = useState(false); // only matters on a small screen
  const [changingPassword, setChangingPassword] = useState(false);
  const me = useQuery({ queryKey: ["me"], queryFn: () => read(api.GET("/api/v1/users/me")) });
  const logout = useMutation({
    mutationFn: async () => {
      await done(logOut());
      forgetConversation();
    },
  });

  return (
    <aside className="bg-card border-b p-4 md:sticky md:top-0 md:h-dvh md:overflow-y-auto md:border-r md:border-b-0">
      <div className="flex items-center justify-between gap-3">
        <span className="text-base font-semibold">{APP_NAME}</span>
        <Button
          variant="outline"
          size="sm"
          className="md:hidden"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          Menu
        </Button>
      </div>
      <div className={cn("mt-5 gap-5 md:grid", open ? "grid" : "hidden")}>
        <Status />
        <Button
          variant="outline"
          onClick={() => {
            startNewConversation();
            setOpen(false);
          }}
        >
          Cuộc trò chuyện mới
        </Button>
        <Conversations onOpened={() => setOpen(false)} />
        {me.data?.role === "admin" && <Documents />}
        <div className="grid justify-items-start gap-2 border-t pt-4">
          <span className="max-w-full truncate font-medium">{me.data?.email}</span>
          {/* Admins do it in the admin portal. */}
          {me.data?.role === "user" && (
            <Button variant="link" size="inline" onClick={() => setChangingPassword(true)}>
              Đổi mật khẩu
            </Button>
          )}
          <Button
            variant="link"
            size="inline"
            disabled={logout.isPending}
            onClick={() => logout.mutate()}
          >
            Đăng xuất
          </Button>
          {logout.error && <ErrorMessage error={logout.error} />}
        </div>
      </div>
      {changingPassword && <ChangePasswordDialog onClose={() => setChangingPassword(false)} />}
    </aside>
  );
}

function Status() {
  const status = useQuery({
    queryKey: ["status"],
    queryFn: () => read(api.GET("/api/v1/status")),
  });

  if (status.error) return <ErrorMessage error={status.error} />;

  return (
    <div>
      <p className={status.data ? "text-success" : "text-muted-foreground"}>
        {status.data ? "API đang hoạt động" : "Đang kiểm tra API…"}
      </p>
      {status.data && (
        <p className="text-muted-foreground text-xs wrap-anywhere">
          Đã lập chỉ mục {formatNumber(status.data.indexed_chunks)} đoạn · mô hình{" "}
          {status.data.chat_model}
        </p>
      )}
    </div>
  );
}
