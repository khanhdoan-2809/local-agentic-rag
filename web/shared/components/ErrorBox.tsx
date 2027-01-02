/** What went wrong, with the ID that finds it in the server's logs. */
export function ErrorBox({ text, idLabel, id }: { text: string; idLabel: string; id?: string }) {
  return (
    <div role="alert" className="border-destructive/50 text-destructive rounded-md border px-3 py-2">
      <p className="wrap-anywhere">{text}</p>
      {id && (
        <p className="mt-1 text-xs">
          {idLabel}: <code className="font-mono select-all">{id}</code>
        </p>
      )}
    </div>
  );
}
