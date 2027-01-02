import { zodResolver } from "@hookform/resolvers/zod";
import { useState, useSyncExternalStore } from "react";
import { useForm } from "react-hook-form";

import { done } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PasswordCode } from "@/components/PasswordCode";
import { PasswordField } from "@/components/PasswordField";
import { getConversation, onConversationChange } from "@/conversation";
import { APP_NAME } from "@/lib/app";
import { email, password } from "@/lib/forms";
import { logIn } from "@shared/api/login";
import { Field } from "@shared/components/Field";
import { SmallPage } from "@shared/components/SmallPage";
import { Button } from "@shared/components/ui/button";
import { z } from "@shared/lib/zod";

const schema = z.object({ email, password });

export function LoginPage() {
  const loginEnded = useSyncExternalStore(onConversationChange, getConversation).user !== null;
  const [error, setError] = useState<Error>();
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  // A good login changes the login status, and App then shows the chat.
  const submit = form.handleSubmit(async (values) => {
    setError(undefined);
    await done(logIn(values.email, values.password)).catch(setError);
  });

  return (
    <SmallPage title={APP_NAME}>
      {loginEnded && (
        <p role="status" className="mb-4">
          Phiên đăng nhập đã kết thúc. Hãy đăng nhập lại để tiếp tục.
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
          label="Mật khẩu"
          autoComplete="current-password"
          error={errors.password?.message}
          {...form.register("password")}
        />
        {error && <ErrorMessage error={error} />}
        <Button type="submit" disabled={isSubmitting}>
          Đăng nhập
        </Button>
      </form>
      <PasswordCode />
    </SmallPage>
  );
}
