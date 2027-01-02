import { type KeyboardEvent, useState } from "react";

import { Button } from "@shared/components/ui/button";

const MAX_CHARACTERS = 4000; // ChatRequest in the API

export function Composer({ busy, onSend }: { busy: boolean; onSend: (question: string) => void }) {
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
    event.preventDefault();
    send();
  };

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        send();
      }}
      className="bg-background sticky bottom-0 flex items-end gap-2 py-4"
    >
      <textarea
        aria-label="Câu hỏi"
        rows={1}
        maxLength={MAX_CHARACTERS}
        value={text}
        placeholder="Đặt câu hỏi về tài liệu, ví dụ: Điều kiện vay vốn là gì?"
        onChange={(event) => setText(event.target.value)}
        onKeyDown={onKeyDown}
        className="border-input bg-card placeholder:text-muted-foreground field-sizing-content max-h-48 min-h-11 w-full min-w-0 resize-none rounded-md border px-3 py-2.5"
      />
      <Button type="submit" className="h-11" disabled={busy || !question}>
        Gửi
      </Button>
    </form>
  );
}
