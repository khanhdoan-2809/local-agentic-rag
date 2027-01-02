import { ApiError } from "@/api/client";
import { errorText } from "@/api/errors";
import { ErrorBox } from "@shared/components/ErrorBox";

export function ErrorMessage({ error, text = errorText(error) }: { error: Error; text?: string }) {
  return (
    <ErrorBox
      text={text}
      idLabel="Mã yêu cầu"
      id={error instanceof ApiError ? error.requestId : undefined}
    />
  );
}
