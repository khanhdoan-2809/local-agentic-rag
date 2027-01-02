import { useMutation } from "@tanstack/react-query";
import { useEffect } from "react";

import { ApiError, done } from "./client";
import { refresh } from "./login";

/**
 * The page was opened or reloaded: is there still a login? "No" changes the
 * login status. `problem` is set when the API couldn't say.
 */
export function useFirstLogin() {
  const { mutate, error, isPending } = useMutation({ mutationFn: () => done(refresh(null)) });

  useEffect(() => mutate(), [mutate]);

  const answered = isPending || (error instanceof ApiError && error.status === 401);

  return { problem: answered ? null : error, tryAgain: () => mutate() };
}
