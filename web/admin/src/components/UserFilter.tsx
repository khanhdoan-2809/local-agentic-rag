import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useEffectEvent, useId, useState } from "react";

import { api, read } from "@/api/client";
import { userQuery } from "@/api/users";
import { Button } from "@shared/components/ui/button";
import { Input } from "@shared/components/ui/input";

interface Props {
  label: string;
  onChange: (userId: string | undefined) => void;
}

/** Pick a user by email. The API's filters want the ID. */
export function UserFilter({ userId, ...props }: Props & { userId: string | undefined }) {
  return userId ? <ChosenUser userId={userId} {...props} /> : <UserPicker {...props} />;
}

function ChosenUser({ label, userId, onChange }: Props & { userId: string }) {
  const user = useQuery(userQuery(userId));

  return (
    <div className="grid gap-1">
      <span className="text-muted-foreground text-xs">{label}</span>
      <span className="flex h-9 items-center gap-2">
        <span className="max-w-64 truncate">{user.data?.email ?? "This user"}</span>
        <Button variant="link" size="inline" onClick={() => onChange(undefined)}>
          Show everyone
        </Button>
      </span>
    </div>
  );
}

function UserPicker({ label, onChange }: Props) {
  const id = useId();
  const [typed, setTyped] = useState("");
  const matches = useQuery({
    queryKey: ["users", "matches", typed],
    queryFn: () =>
      read(api.GET("/api/v1/admin/users", { params: { query: { q: typed, limit: 10 } } })),
    enabled: typed.length > 1,
    placeholderData: keepPreviousData,
  });

  // A whole email: picked from the list, typed or pasted.
  const match = matches.data?.items.find((user) => user.email === typed.toLowerCase())?.id;
  const choose = useEffectEvent(onChange);

  useEffect(() => {
    if (match) choose(match);
  }, [match]);

  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="text-muted-foreground text-xs">
        {label}
      </label>
      <Input
        id={id}
        list={`${id}-list`}
        placeholder="Email"
        autoComplete="off"
        value={typed}
        className="w-60"
        onChange={(event) => setTyped(event.target.value.trim())}
      />
      <datalist id={`${id}-list`}>
        {matches.data?.items.map((user) => (
          <option key={user.id} value={user.email} />
        ))}
      </datalist>
    </div>
  );
}
