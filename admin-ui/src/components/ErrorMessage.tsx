import { ApiError } from "@/api/client";

/** What went wrong, with the ID that finds it in the server's logs. */
export function ErrorMessage({ error }: { error: Error }) {
  const refused = error instanceof ApiError;

  return (
    <div role="alert" className="border-destructive/50 text-destructive rounded-md border px-3 py-2">
      <p>{refused ? error.message : "The server can't be reached. Check your connection."}</p>
      {refused && error.requestId && (
        <p className="mt-1 text-xs">
          Request ID: <code className="font-mono select-all">{error.requestId}</code>
        </p>
      )}
    </div>
  );
}
