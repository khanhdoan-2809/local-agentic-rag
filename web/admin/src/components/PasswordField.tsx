import type { ComponentProps } from "react";

import { PasswordField as SharedPasswordField } from "@shared/components/Field";

export const PasswordField = (props: Omit<ComponentProps<typeof SharedPasswordField>, "showLabel">) => (
  <SharedPasswordField showLabel="Show password" {...props} />
);
