import { useSyncExternalStore } from "react";

import { Answer } from "@/components/Answer";
import { Composer } from "@/components/Composer";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Sidebar } from "@/components/Sidebar";
import { type Turn, ask, askAgain, getConversation, onConversationChange } from "@/conversation";
import { Button } from "@shared/components/ui/button";

/** To each question when it appears. */
function scrollTo(element: HTMLLIElement | null): void {
  element?.scrollIntoView({ block: "start" });
}

export function ChatPage() {
  const { turns } = useSyncExternalStore(onConversationChange, getConversation);
  const busy = turns.at(-1)?.status === "asking";

  return (
    <div className="md:grid md:grid-cols-[17rem_minmax(0,1fr)]">
      <Sidebar />
      <main className="mx-auto flex w-full max-w-3xl flex-col px-4 max-md:min-h-[calc(100dvh-4.1rem)] md:min-h-dvh">
        <header className="py-6">
          <h1 className="text-2xl font-semibold">Hỏi đáp về khoản vay</h1>
          <p className="text-muted-foreground mt-1">
            Câu trả lời dựa trên tài liệu đã nạp, kèm trích dẫn nguồn.
          </p>
        </header>
        <ol aria-label="Cuộc trò chuyện" aria-live="polite" className="grid flex-1 content-start gap-8">
          {turns.map((turn) => (
            <li
              key={turn.id}
              ref={scrollTo}
              className="grid scroll-mt-4 grid-cols-[minmax(0,1fr)] gap-4"
            >
              <p className="bg-muted justify-self-end rounded-lg px-4 py-2.5 wrap-anywhere whitespace-pre-wrap">
                {turn.question}
              </p>
              <Reply turn={turn} busy={busy} />
            </li>
          ))}
        </ol>
        <Composer busy={busy} onSend={ask} />
      </main>
    </div>
  );
}

function Reply({ turn, busy }: { turn: Turn; busy: boolean }) {
  if (turn.status === "answered") return <Answer {...turn} />;

  if (turn.status === "failed") {
    return (
      <div className="grid justify-items-start gap-3">
        <ErrorMessage error={turn.error} />
        <Button variant="outline" size="sm" disabled={busy} onClick={() => askAgain(turn)}>
          Hỏi lại
        </Button>
      </div>
    );
  }

  return (
    <p role="status" className="text-muted-foreground animate-pulse">
      Đang tìm kiếm và suy nghĩ… (câu trả lời mới có thể mất khoảng một phút)
    </p>
  );
}
