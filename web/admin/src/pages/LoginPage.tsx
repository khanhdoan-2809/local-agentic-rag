import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation } from "react-router";

import { done } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PasswordField } from "@/components/PasswordField";
import { email } from "@/lib/forms";
import { logIn } from "@shared/api/login";
import { Field } from "@shared/components/Field";
import { SmallPage } from "@shared/components/SmallPage";
import { Button } from "@shared/components/ui/button";
import { z } from "@shared/lib/zod";

const schema = z.object({ email, password: z.string().min(1, "Enter your password") });

export function LoginPage() {
  const passwordSet = useLocation().state?.passwordSet === true;
  const [error, setError] = useState<Error>();
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  // A good login changes the login status, and App then shows the portal.
  const submit = form.handleSubmit(async (values) => {
    setError(undefined);
    await done(logIn(values.email, values.password)).catch(setError);
  });

  return (
    <SmallPage title="Admin portal">
      {passwordSet && (
        <p role="status" className="text-success mb-4">
          Your password is set. Log in with it.
        </p>
      )}
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Email"
          type="email"
          autoComplete="username"
          error={errors.email?.message}
          {...form.register("email")}
        />
        <PasswordField
          label="Password"
          autoComplete="current-password"
          error={errors.password?.message}
          {...form.register("password")}
        />
        {error && <ErrorMessage error={error} />}
        <Button type="submit" disabled={isSubmitting}>
          Log in
        </Button>
      </form>
      <p className="text-muted-foreground mt-4">
        Got a setup or reset token?{" "}
        <Link to="/set-password" className="text-primary hover:underline">
          Set a password
        </Link>
      </p>
    </SmallPage>
  );
}
