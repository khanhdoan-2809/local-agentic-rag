import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { ApiError, api, read } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PasswordField } from "@/components/PasswordField";
import { PASSWORD_RULE, newPassword } from "@/lib/forms";
import { Field } from "@shared/components/Field";
import { Button } from "@shared/components/ui/button";
import { z } from "@shared/lib/zod";

const schema = z.object({
  token: z.string().trim().min(1, "Hãy nhập mã từ quản trị viên."),
  new_password: newPassword,
});

/** For a new user, or after a reset: an admin hands out a one-time code. */
export function PasswordCode() {
  const [error, setError] = useState<Error>();
  const [done, setDone] = useState(false);
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: { token: "", new_password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  const submit = form.handleSubmit(async (body) => {
    setError(undefined);
    setDone(false);

    try {
      await read(api.POST("/api/v1/auth/password-reset", { body }));
      form.reset();
      setDone(true);
    } catch (refusal) {
      const code = refusal instanceof ApiError ? refusal.code : undefined;

      if (code === "invalid_token") {
        form.setError("token", { message: "Mã không đúng, đã được dùng hoặc đã hết hạn." });
      } else if (code === "validation_failed") {
        form.setError("new_password", { message: `Mật khẩu mới không hợp lệ. ${PASSWORD_RULE}` });
      } else {
        setError(refusal as Error);
      }
    }
  });

  return (
    <details className="mt-5 border-t pt-4">
      <summary className="text-primary cursor-pointer">Bạn có mã đặt mật khẩu?</summary>
      <form onSubmit={submit} noValidate className="mt-4 grid gap-4">
        <Field
          label="Mã từ quản trị viên"
          autoComplete="off"
          spellCheck={false}
          error={errors.token?.message}
          {...form.register("token")}
        />
        <PasswordField
          label="Mật khẩu mới"
          autoComplete="new-password"
          hint={PASSWORD_RULE}
          error={errors.new_password?.message}
          {...form.register("new_password")}
        />
        {error && <ErrorMessage error={error} />}
        {done && (
          <p role="status" className="text-success">
            Đã đặt mật khẩu. Hãy đăng nhập.
          </p>
        )}
        <Button type="submit" variant="outline" disabled={isSubmitting}>
          Đặt mật khẩu
        </Button>
      </form>
    </details>
  );
}
