import { useMutation } from "@tanstack/react-query";
import { useId, useRef } from "react";

import { done } from "@/api/client";
import { useMe } from "@/api/users";
import { ErrorMessage } from "@/components/ErrorMessage";
import { logOut } from "@shared/api/login";
import { Button } from "@shared/components/ui/button";
import { Icon } from "@shared/components/ui/icons";

/** The browser's own popover: Escape and a click next to it close it. */
export function AccountMenu({ onChangePassword }: { onChangePassword: () => void }) {
  const email = useMe().data?.email;
  const logout = useMutation({ mutationFn: () => done(logOut()) });
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();

  return (
    <>
      <Button
        variant="ghost"
        popoverTarget={id}
        aria-label={email ? `Account: ${email}` : "Account"}
        className="px-2"
      >
        <Icon name="user" />
        <span className="hidden max-w-60 truncate font-normal sm:inline">{email}</span>
        <Icon name="chevronDown" />
      </Button>
      <div
        ref={menu}
        id={id}
        popover="auto"
        className="bg-card text-foreground inset-auto m-0 mt-1 w-64 rounded-lg border p-1.5 shadow-lg [position-area:bottom_span-left]"
      >
        <p className="text-muted-foreground mb-1 border-b px-3 pt-1 pb-2 text-xs break-all">
          Logged in as <span className="text-foreground block text-sm font-medium">{email}</span>
        </p>
        <Button
          variant="ghost"
          className="w-full justify-start px-3"
          onClick={() => {
            menu.current?.hidePopover(); // first, so that the dialog gives the focus back here
            onChangePassword();
          }}
        >
          Change password
        </Button>
        <Button
          variant="ghost"
          className="w-full justify-start px-3"
          disabled={logout.isPending}
          onClick={() => logout.mutate()}
        >
          Log out
        </Button>
        {logout.error && <ErrorMessage error={logout.error} />}
      </div>
    </>
  );
}
