import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { Answer } from "@/components/Answer";
import { Composer, QUESTION_ID } from "@/components/Composer";
import { ErrorMessage } from "@/components/ErrorMessage";
import { Sidebar } from "@/components/Sidebar";
import { Waiting } from "@/components/Waiting";
import { Welcome } from "@/components/Welcome";
import {
  type Turn,
  ask,
  askAgain,
  getConversation,
  onConversationChange,
  startNewConversation,
} from "@/conversation";
import { APP_NAME } from "@/lib/app";
import { typesOnScreen } from "@/lib/device";
import { SkipLink } from "@shared/components/SkipLink";
import { Button } from "@shared/components/ui/button";
import { Icon } from "@shared/components/ui/icons";

/** To each question when it appears. */
function scrollTo(element: HTMLLIElement | null): void {
  element?.scrollIntoView({ block: "start" });
}

export function ChatPage() {
  const { turns } = useSyncExternalStore(onConversationChange, getConversation);
  const busy = turns.at(-1)?.status === "asking";
  const composer = useRef<HTMLTextAreaElement>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  const end = useEnd();

  const readyToType = () => {
    closeMenu();
    if (!typesOnScreen()) composer.current?.focus({ preventScroll: true });
  };
  const startNew = () => {
    startNewConversation();
    readyToType();
  };

  useEffect(() => {
    if (!typesOnScreen()) composer.current?.focus();
  }, []);

  useEffect(() => {
    if (!menuOpen) return;
    const button = menuButton.current;
    return () => button?.focus();
  }, [menuOpen]);

  return (
    <div className="md:grid md:grid-cols-[18rem_minmax(0,1fr)]">
      <SkipLink to={QUESTION_ID}>Đến ô câu hỏi</SkipLink>
      <Sidebar open={menuOpen} onClose={closeMenu} onNew={startNew} onOpened={readyToType} />
      <div inert={menuOpen} className="flex min-h-dvh flex-col">
        <div className="bg-background sticky top-0 z-10 flex h-14 items-center gap-2 border-b px-2 md:hidden">
          <Button
            ref={menuButton}
            variant="ghost"
            size="icon"
            aria-label="Menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen(true)}
          >
            <Icon name="menu" className="size-5" />
          </Button>
          <span className="min-w-0 truncate text-base font-semibold">{APP_NAME}</span>
          {turns.length > 0 && (
            <Button
              variant="ghost"
              size="icon"
              aria-label="Cuộc trò chuyện mới"
              className="ml-auto"
              onClick={startNew}
            >
              <Icon name="plus" className="size-5" />
            </Button>
          )}
        </div>
        <main className="mx-auto flex w-full max-w-3xl grow flex-col px-4">
          {turns.length === 0 ? (
            <Welcome onAsk={ask} />
          ) : (
            <h1 className="sr-only">Hỏi đáp về khoản vay</h1>
          )}
          <ol aria-label="Cuộc trò chuyện" aria-live="polite" className="grid content-start gap-8">
            {turns.map((turn, index) => (
              <li
                key={turn.id}
                ref={scrollTo}
                // The last one fills the page, so that its question can move to the top.
                className="grid scroll-mt-14 grid-cols-[minmax(0,1fr)] content-start gap-5 pt-6 last:min-h-[calc(100dvh-10rem)] md:scroll-mt-0 md:last:min-h-[calc(100dvh-6.5rem)]"
              >
                <p className="bg-primary/10 max-w-[85%] justify-self-end rounded-2xl rounded-br-md px-4 py-2.5 text-base wrap-anywhere whitespace-pre-wrap">
                  {turn.question}
                </p>
                <Reply turn={turn} busy={busy} />
                {index === turns.length - 1 && <div ref={end.watch} />}
              </li>
            ))}
          </ol>
          <div className="bg-background sticky bottom-0 mt-auto pt-2 pb-3">
            {turns.length > 0 && !end.visible && (
              <Button
                variant="outline"
                size="icon"
                aria-label="Xuống cuối"
                title="Xuống cuối"
                className="absolute -top-11 left-1/2 -translate-x-1/2 rounded-full shadow-sm"
                onClick={() => scrollBy({ top: document.documentElement.scrollHeight })}
              >
                <Icon name="arrowDown" />
              </Button>
            )}
            <Composer ref={composer} busy={busy} onSend={ask} />
          </div>
        </main>
      </div>
    </div>
  );
}

/** Is there more below? */
function useEnd() {
  const [visible, setVisible] = useState(true);

  const watch = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;

    const observer = new IntersectionObserver(
      ([entry]) => setVisible(entry!.isIntersecting || entry!.boundingClientRect.top < 0),
      { rootMargin: "0px 0px -90px" }, // the composer covers that
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return { visible, watch };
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

  return <Waiting />;
}
