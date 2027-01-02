import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";

import { type Schemas, api, read } from "./client";

export const userQuery = (userId: string) =>
  queryOptions({
    queryKey: ["users", "one", userId],
    queryFn: () =>
      read(api.GET("/api/v1/admin/users/{user_id}", { params: { path: { user_id: userId } } })),
  });

/** The admin who is logged in. */
export const useMe = () =>
  useQuery({ queryKey: ["me"], queryFn: () => read(api.GET("/api/v1/users/me")) });

export function useUserChanges(userId: string) {
  const client = useQueryClient();
  const path = { user_id: userId };

  // A change of a user also changes their logins and the audit log.
  const then = <T>(call: Promise<T>) => call.finally(() => client.invalidateQueries());

  return {
    update: (body: Schemas["UpdateUserRequest"]) =>
      then(read(api.PATCH("/api/v1/admin/users/{user_id}", { params: { path }, body }))),
    resetPassword: () =>
      then(read(api.POST("/api/v1/admin/users/{user_id}/password-reset", { params: { path } }))),
    endSessions: () =>
      then(read(api.DELETE("/api/v1/admin/users/{user_id}/sessions", { params: { path } }))),
    endSession: (sessionId: string) =>
      then(
        read(
          api.DELETE("/api/v1/admin/users/{user_id}/sessions/{session_id}", {
            params: { path: { ...path, session_id: sessionId } },
          }),
        ),
      ),
  };
}
