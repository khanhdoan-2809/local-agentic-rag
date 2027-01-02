import { useEffect, useState } from "react";

import type { Answered } from "@/conversation";
import { answerAsText } from "@/lib/citations";
import { Button } from "@shared/components/ui/button";
import { Icon } from "@shared/components/ui/icons";

const SHOWN_MS = 2000;

export function CopyAnswer({ answer, sources }: Pick<Answered, "answer" | "sources">) {
  const [result, setResult] = useState<"copied" | "failed">();

  useEffect(() => {
    if (!result) return;
    const timer = setTimeout(() => setResult(undefined), SHOWN_MS);
    return () => clearTimeout(timer);
  }, [result]);

  const copy = () =>
    navigator.clipboard.writeText(answerAsText(answer, sources)).then(
      () => setResult("copied"),
      () => setResult("failed"),
    );

  return (
    <Button
      variant="ghost"
      size="sm"
      className="text-muted-foreground -ml-2 px-2 text-xs"
      onClick={copy}
    >
      <Icon name={result === "copied" ? "check" : "copy"} />
      {result === "copied" ? "Đã sao chép" : result === "failed" ? "Không sao chép được" : "Sao chép"}
    </Button>
  );
}
