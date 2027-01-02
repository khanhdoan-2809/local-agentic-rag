import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router";

import { ApiError, api, read } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PasswordField } from "@/components/PasswordField";
import { PASSWORD_HINT, newPassword, showFieldErrors } from "@/lib/forms";
import { Field } from "@shared/components/Field";
import { SmallPage } from "@shared/components/SmallPage";
import { Button } from "@shared/components/ui/button";
import { z } from "@shared/lib/zod";

const schema = z.object({
  token: z.string().trim().min(1, "Paste the token you were given"),
  new_password: newPassword,
});

/** The token is typed in and never part of an address, which ends up in logs. */
export function SetPasswordPage() {
  const navigate = useNavigate();
  const [error, setError] = useState<Error>();
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: { token: "", new_password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  const submit = form.handleSubmit(async (body) => {
    setError(undefined);

    try {
      await read(api.POST("/api/v1/auth/password-reset", { body }));
      await navigate("/", { state: { passwordSet: true } });
    } catch (caught) {
      const refusal = caught as Error;

      if (refusal instanceof ApiError && refusal.code === "invalid_token") {
        form.setError("token", { message: "This token is wrong, was already used or has expired" });
      } else if (!showFieldErrors(form, refusal)) {
        setError(refusal);
      }
    }
  });

  return (
    <SmallPage title="Set a password">
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Setup or reset token"
          autoComplete="off"
          spellCheck={false}
          error={errors.token?.message}
          {...form.register("token")}
        />
        <PasswordField
          label="New password"
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          error={errors.new_password?.message}
          {...form.register("new_password")}
        />
        {error && <ErrorMessage error={error} />}
        <Button type="submit" disabled={isSubmitting}>
          Set password
        </Button>
      </form>
      <p className="mt-4">
        <Link to="/" className="text-primary hover:underline">
          Back to the login page
        </Link>
      </p>
    </SmallPage>
  );
}
