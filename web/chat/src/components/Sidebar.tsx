import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { done } from "@/api/client";
import { useMe, useStatus } from "@/api/queries";
import { ChangePasswordDialog } from "@/components/ChangePasswordDialog";
import { Conversations } from "@/components/Conversations";
import { Documents } from "@/components/Documents";
import { ErrorMessage } from "@/components/ErrorMessage";
import { forgetConversation } from "@/conversation";
import { APP_NAME } from "@/lib/app";
import { formatNumber } from "@/lib/format";
import { logOut } from "@shared/api/login";
import { Button } from "@shared/components/ui/button";
import { Icon } from "@shared/components/ui/icons";
import { cn } from "@shared/lib/utils";

/** Next to the chat. On a small screen it opens over it, and `open` matters. */
export function Sidebar({
  open,
  onClose,
  onNew,
  onOpened,
}: {
  open: boolean;
  onClose: () => void;
  onNew: () => void;
  onOpened: () => void;
}) {
  const closeButton = useRef<HTMLButtonElement>(null);
  const isAdmin = useMe().data?.role === "admin";

  useEffect(() => {
    if (!open) return;

    closeButton.current?.focus();
    const onKeyDown = ({ key }: KeyboardEvent) => {
      if (key === "Escape" && !document.querySelector("dialog[open]")) onClose();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  return (
    <>
      {open && (
        <div aria-hidden="true" className="fixed inset-0 z-20 bg-black/45 md:hidden" onClick={onClose} />
      )}
      <aside
        aria-label="Thanh bên"
        className={cn(
          "bg-card flex h-dvh flex-col overflow-y-auto border-r md:sticky md:top-0",
          "max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-30 max-md:w-[min(20rem,85vw)] max-md:shadow-xl",
          "motion-safe:transition-transform max-md:starting:-translate-x-full",
          !open && "max-md:hidden",
        )}
      >
        <div className="grid gap-4 p-3">
          <div className="flex h-9 items-center gap-2.5 pl-1">
            <img src="/favicon.svg" alt="" className="size-7" />
            <span className="min-w-0 truncate text-base font-semibold">{APP_NAME}</span>
            <Button
              ref={closeButton}
              variant="ghost"
              size="icon"
              aria-label="Đóng menu"
              className="ml-auto md:hidden"
              onClick={onClose}
            >
              <Icon name="close" className="size-5" />
            </Button>
          </div>
          <Button variant="outline" onClick={onNew}>
            <Icon name="plus" />
            Cuộc trò chuyện mới
          </Button>
        </div>
        <div className="min-h-40 grow basis-0 overflow-y-auto overscroll-contain px-3 pb-3">
          <Conversations onOpened={onOpened} />
        </div>
        {isAdmin && (
          <div className="border-t p-3">
            <Documents />
          </div>
        )}
        <div className="grid gap-3 border-t p-3">
          <Status />
          <Account />
        </div>
      </aside>
    </>
  );
}

function Account() {
  const [changingPassword, setChangingPassword] = useState(false);
  const me = useMe();
  const logout = useMutation({
    mutationFn: async () => {
      await done(logOut());
      forgetConversation();
    },
  });

  return (
    <div className="grid gap-1.5">
      <span className="truncate font-medium" title={me.data?.email}>
        {me.data?.email}
      </span>
      <div className="flex flex-wrap gap-x-4 gap-y-1">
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
      </div>
      {logout.error && <ErrorMessage error={logout.error} />}
      {changingPassword && <ChangePasswordDialog onClose={() => setChangingPassword(false)} />}
    </div>
  );
}

function Status() {
  const status = useStatus();

  if (status.error) return <ErrorMessage error={status.error} />;

  return (
    <div className="text-muted-foreground text-xs">
      <p className="flex items-center gap-1.5">
        <span
          aria-hidden="true"
          className={cn("size-2 rounded-full", status.data ? "bg-success" : "bg-muted-foreground")}
        />
        {status.data ? "API đang hoạt động" : "Đang kiểm tra API…"}
      </p>
      {status.data && (
        <p className="mt-0.5 wrap-anywhere">
          Đã lập chỉ mục {formatNumber(status.data.indexed_chunks)} đoạn · mô hình{" "}
          {status.data.chat_model}
        </p>
      )}
    </div>
  );
}
