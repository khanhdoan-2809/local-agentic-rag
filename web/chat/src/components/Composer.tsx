import { type KeyboardEvent, type Ref, useState } from "react";

import { formatNumber } from "@/lib/format";
import { typesOnScreen } from "@/lib/device";
import { Button } from "@shared/components/ui/button";
import { Icon } from "@shared/components/ui/icons";

const MAX_CHARACTERS = 4000; // ChatRequest in the API
const ALMOST_FULL = MAX_CHARACTERS * 0.9;

export const QUESTION_ID = "question";

export function Composer({
  busy,
  onSend,
  ref,
}: {
  busy: boolean;
  onSend: (question: string) => void;
  ref: Ref<HTMLTextAreaElement>;
}) {
  const [text, setText] = useState("");
  const question = text.trim();

  const send = () => {
    if (busy || !question) return;
    setText("");
    onSend(question);
  };

  const onKeyDown = (event: KeyboardEvent) => {
    // While an input method builds a Vietnamese word, Enter only accepts the word.
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    if (typesOnScreen()) return; // that keyboard has no Shift+Enter
    event.preventDefault();
    send();
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
    >
      <div className="border-input bg-card has-[textarea:focus-visible]:outline-ring flex items-end gap-1 rounded-2xl border p-1.5 shadow-sm outline-offset-1 has-[textarea:focus-visible]:outline-2">
        <textarea
          ref={ref}
          id={QUESTION_ID}
          aria-label="Câu hỏi"
          rows={1}
          maxLength={MAX_CHARACTERS}
          value={text}
          placeholder="Đặt câu hỏi về tài liệu…"
          onChange={(event) => setText(event.target.value)}
          onKeyDown={onKeyDown}
          className="placeholder:text-muted-foreground field-sizing-content max-h-48 min-h-9 w-full min-w-0 resize-none px-2.5 py-1.5 text-base outline-none"
        />
        <Button
          type="submit"
          size="icon"
          aria-label="Gửi"
          title="Gửi"
          className="rounded-xl"
          disabled={busy || !question}
        >
          <Icon name="arrowUp" className="size-5" />
        </Button>
      </div>
      <p className="text-muted-foreground mt-2 text-center text-xs">
        {text.length >= ALMOST_FULL ? (
          <span className="text-warning tabular-nums">
            {formatNumber(text.length)}/{formatNumber(MAX_CHARACTERS)} ký tự
          </span>
        ) : (
          "Trợ lý có thể sai. Hãy kiểm tra lại với nguồn được trích dẫn."
        )}
      </p>
    </form>
  );
}
