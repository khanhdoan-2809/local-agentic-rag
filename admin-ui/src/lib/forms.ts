import type { FieldPath, FieldValues, UseFormReturn } from "react-hook-form";
import { z } from "zod";

import { ApiError } from "@/api/client";

// Zod otherwise tries to compile code, which the Content-Security-Policy forbids.
z.config({ jitless: true });

export const email = z.string().trim().min(1, "Enter an email address");
export const newPassword = z
  .string()
  .min(15, "At least 15 characters")
  .max(128, "At most 128 characters");
export const PASSWORD_HINT = "15 to 128 characters, without your email address in it.";

/**
 * Put the API's refusal at the fields it is about. True when all of it found
 * its place, so there is nothing left to show above the form.
 */
export function showFieldErrors<Values extends FieldValues>(
  form: UseFormReturn<Values>,
  error: Error,
): boolean {
  if (!(error instanceof ApiError)) return false;

  const known = form.getValues();
  const fields = error.fields.map(({ field, message }) => ({
    name: field.replace(/^body\./, "") as FieldPath<Values>,
    message: message.replace(/^Value error, /, ""),
  }));

  if (error.code === "email_taken") {
    fields.push({ name: "email" as FieldPath<Values>, message: error.message });
  }

  fields.forEach(({ name, message }) => form.setError(name, { message }));
  return fields.length > 0 && fields.every(({ name }) => name in known);
}
