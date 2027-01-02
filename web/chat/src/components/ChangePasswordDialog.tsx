import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { ApiError, api, read } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PASSWORD_RULE, newPassword, password } from "@/lib/forms";
import { Field } from "@shared/components/Field";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";
import { z } from "@shared/lib/zod";

const schema = z.object({ current_password: password, new_password: newPassword });

export function ChangePasswordDialog({ onClose }: { onClose: () => void }) {
  const [changed, setChanged] = useState(false);
  const [error, setError] = useState<Error>();
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: { current_password: "", new_password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  const submit = form.handleSubmit(async (body) => {
    setError(undefined);

    try {
      await read(api.POST("/api/v1/users/me/password", { body }));
      setChanged(true);
    } catch (refusal) {
      const code = refusal instanceof ApiError ? refusal.code : undefined;

      if (code === "invalid_credentials") {
        form.setError("current_password", { message: "Mật khẩu hiện tại không đúng." });
      } else if (code === "validation_failed") {
        form.setError("new_password", { message: `Mật khẩu mới không hợp lệ. ${PASSWORD_RULE}` });
      } else {
        setError(refusal as Error);
      }
    }
  });

  if (changed) {
    return (
      <Dialog title="Đã đổi mật khẩu" onClose={onClose}>
        <p>Các thiết bị khác đã bị đăng xuất. Bạn vẫn đăng nhập ở đây.</p>
        <DialogFooter>
          <Button onClick={onClose}>Xong</Button>
        </DialogFooter>
      </Dialog>
    );
  }

  return (
    <Dialog title="Đổi mật khẩu" onClose={onClose} closable={!isSubmitting}>
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Mật khẩu hiện tại"
          type="password"
          autoComplete="current-password"
          error={errors.current_password?.message}
          {...form.register("current_password")}
        />
        <Field
          label="Mật khẩu mới"
          type="password"
          autoComplete="new-password"
          hint={PASSWORD_RULE}
          error={errors.new_password?.message}
          {...form.register("new_password")}
        />
        {error && <ErrorMessage error={error} />}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={isSubmitting}>
            Hủy
          </Button>
          <Button type="submit" disabled={isSubmitting}>
            Đổi mật khẩu
          </Button>
        </DialogFooter>
      </form>
    </Dialog>
  );
}
