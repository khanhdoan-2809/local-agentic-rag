import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useLocation } from "react-router";
import { z } from "zod";

import { done } from "@/api/client";
import { logIn } from "@/api/login";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Field } from "@/components/Field";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { email } from "@/lib/forms";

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
        <Field
          label="Password"
          type="password"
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

export function SmallPage({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="grid min-h-dvh place-items-center p-4">
      <Card className="w-full max-w-sm p-6">
        <h1 className="mb-5 text-xl font-semibold">{title}</h1>
        {children}
      </Card>
    </main>
  );
}
