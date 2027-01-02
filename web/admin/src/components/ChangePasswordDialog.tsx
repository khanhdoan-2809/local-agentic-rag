import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";

import { ApiError, api, read } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { PASSWORD_HINT, newPassword, showFieldErrors } from "@/lib/forms";
import { Field } from "@shared/components/Field";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";
import { z } from "@shared/lib/zod";

const schema = z.object({
  current_password: z.string().min(1, "Enter your current password"),
  new_password: newPassword,
});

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
    } catch (caught) {
      const refusal = caught as Error;

      if (refusal instanceof ApiError && refusal.code === "invalid_credentials") {
        form.setError("current_password", { message: refusal.message });
      } else if (!showFieldErrors(form, refusal)) {
        setError(refusal);
      }
    }
  });

  if (changed) {
    return (
      <Dialog title="Password changed" onClose={onClose}>
        <p>Your other logins have ended, in the portal and in chat. This one stays.</p>
        <DialogFooter>
          <Button onClick={onClose}>Done</Button>
        </DialogFooter>
      </Dialog>
    );
  }

  return (
    <Dialog title="Change password" onClose={onClose} closable={!isSubmitting}>
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Current password"
          type="password"
          autoComplete="current-password"
          error={errors.current_password?.message}
          {...form.register("current_password")}
        />
        <Field
          label="New password"
          type="password"
          autoComplete="new-password"
          hint={PASSWORD_HINT}
          error={errors.new_password?.message}
          {...form.register("new_password")}
        />
        {error && <ErrorMessage error={error} />}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={isSubmitting}>
            Cancel
          </Button>
          <Button type="submit" disabled={isSubmitting}>
            Change password
          </Button>
        </DialogFooter>
      </form>
    </Dialog>
  );
}
