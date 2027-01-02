import { ApiError } from "@/api/client";
import { ErrorBox } from "@shared/components/ErrorBox";

export function ErrorMessage({ error }: { error: Error }) {
  const refused = error instanceof ApiError;

  return (
    <ErrorBox
      text={refused ? error.message : "The server can't be reached. Check your connection."}
      idLabel="Request ID"
      id={refused ? error.requestId : undefined}
    />
  );
}
