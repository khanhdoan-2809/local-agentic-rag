import { zodResolver } from "@hookform/resolvers/zod";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";

import { type Schemas, api, read } from "@/api/client";
import { ErrorMessage } from "@/components/ErrorMessage";
import { email, showFieldErrors } from "@/lib/forms";
import { Field } from "@shared/components/Field";
import { Button } from "@shared/components/ui/button";
import { Dialog, DialogFooter } from "@shared/components/ui/dialog";
import { NativeSelect } from "@shared/components/ui/input";
import { z } from "@shared/lib/zod";

const schema = z.object({
  email,
  full_name: z.string().max(200, "At most 200 characters"),
  role: z.enum(["user", "admin"]),
});

export function NewUserDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (created: Schemas["CreateUserResponse"]) => void;
}) {
  const roleId = useId();
  const [error, setError] = useState<Error>();
  const form = useForm<z.infer<typeof schema>>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", full_name: "", role: "user" },
  });
  const { errors, isSubmitting } = form.formState;

  const submit = form.handleSubmit(async (body) => {
    setError(undefined);

    try {
      onCreated(await read(api.POST("/api/v1/admin/users", { body })));
    } catch (caught) {
      if (!showFieldErrors(form, caught as Error)) setError(caught as Error);
    }
  });

  return (
    <Dialog title="New user" onClose={onClose} closable={!isSubmitting}>
      <form onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Email"
          type="email"
          autoComplete="off"
          error={errors.email?.message}
          {...form.register("email")}
        />
        <Field
          label="Full name"
          hint="Optional"
          autoComplete="off"
          error={errors.full_name?.message}
          {...form.register("full_name")}
        />
        <div className="grid gap-1.5">
          <label htmlFor={roleId} className="font-medium">
            Role
          </label>
          <NativeSelect id={roleId} {...form.register("role")}>
            <option value="user">User: chats</option>
            <option value="admin">Admin: chats, loads documents, manages users</option>
          </NativeSelect>
        </div>
        <p className="text-muted-foreground">
          You get a one-time token for them. They choose their password with it.
        </p>
        {error && <ErrorMessage error={error} />}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={isSubmitting}>
            Cancel
          </Button>
          <Button type="submit" disabled={isSubmitting}>
            Create user
          </Button>
        </DialogFooter>
      </form>
    </Dialog>
  );
}
