import { useState } from "react";

import type { Schemas } from "@/api/client";
import { formatDateTime } from "@/lib/format";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";
import { Input } from "@shared/components/ui/input";

/** The only time a setup or reset token is visible. */
export function TokenDialog({
  token,
  user,
  onClose,
}: {
  token: Schemas["PasswordTokenResponse"];
  user: { email: string; role: string };
  onClose: () => void;
}) {
  const [copied, setCopied] = useState<"yes" | "failed">();

  const copy = () =>
    navigator.clipboard.writeText(token.token).then(
      () => setCopied("yes"),
      () => setCopied("failed"),
    );

  return (
    <Dialog
      title={token.purpose === "setup" ? "Setup token" : "Reset token"}
      onClose={onClose}
      closable={false}
    >
      <div className="grid gap-3">
        <p>
          Give this token to <strong className="break-all">{user.email}</strong> yourself, over a
          channel you trust. Whoever has it can choose the password.
        </p>
        <div className="flex gap-2">
          <Input
            readOnly
            aria-label="Token"
            value={token.token}
            className="font-mono text-xs"
            onFocus={(event) => event.target.select()}
          />
          <Button variant="outline" onClick={copy}>
            {copied === "yes" ? "Copied" : "Copy"}
          </Button>
        </div>
        {copied === "failed" && <p role="alert">Copying didn't work. Select the token instead.</p>}
        <p>
          They enter it{" "}
          {user.role === "admin"
            ? "in this portal, under “Set a password” on the login page."
            : "on the login page of the chat, under “Bạn có mã đặt mật khẩu?”."}
        </p>
        <p className="text-warning">
          It works once, until {formatDateTime(token.expires_at)}, and won't be shown again.
        </p>
      </div>
      <DialogFooter>
        <Button onClick={onClose}>Done</Button>
      </DialogFooter>
    </Dialog>
  );
}
