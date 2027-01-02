import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, useSyncExternalStore } from "react";

import { type Schemas, api, read } from "@/api/client";
import { DeleteConversationDialog } from "@/components/DeleteConversationDialog";
import { ErrorMessage } from "@/components/ErrorMessage";
import { getConversation, onConversationChange, openConversation } from "@/conversation";
import { groupByAge, timeAgo } from "@/lib/format";
import { Icon } from "@shared/components/ui/icons";
import { cn } from "@shared/lib/utils";

/** The user's recent conversations, newest first. The API forgets one that nobody uses. */
export function Conversations({ onOpened }: { onOpened: () => void }) {
  const { answers } = useSyncExternalStore(onConversationChange, getConversation);
  const [deleting, setDeleting] = useState<{ id: string; question: string }>();
  const client = useQueryClient();

  const list = useQuery({
    queryKey: ["conversations", answers], // every answer changes the list
    queryFn: () => read(api.GET("/api/v1/conversations")),
    placeholderData: keepPreviousData,
  });

  const open = useMutation({
    mutationFn: openConversation,
    onSuccess: onOpened,
    onError: () => client.invalidateQueries({ queryKey: ["conversations"] }),
  });

  if (list.error) return <ErrorMessage error={list.error} />;

  const conversations = list.data?.conversations ?? [];

  if (conversations.length === 0 && !open.error) return null;

  return (
    <nav aria-label="Cuộc trò chuyện gần đây" className="grid gap-4">
      {open.error && <ErrorMessage error={open.error} />}
      {groupByAge(conversations).map(({ label, items }) => (
        <section key={label}>
          <h2 className="text-muted-foreground px-2 pb-1 text-xs font-medium">{label}</h2>
          <ul className="grid gap-0.5">
            {items.map((item) => (
              <Item
                key={item.session_id}
                conversation={item}
                opening={open.isPending && open.variables === item.session_id}
                onOpen={() => open.mutate(item.session_id)}
                onDelete={() => setDeleting({ id: item.session_id, question: item.last_question })}
              />
            ))}
          </ul>
        </section>
      ))}
      {deleting && (
        <DeleteConversationDialog {...deleting} onClose={() => setDeleting(undefined)} />
      )}
    </nav>
  );
}

function Item({
  conversation: { session_id: id, last_question: question, updated_at: time },
  opening,
  onOpen,
  onDelete,
}: {
  conversation: Schemas["ConversationResponse"];
  opening: boolean;
  onOpen: () => void;
  onDelete: () => void;
}) {
  const isOpen = useSyncExternalStore(onConversationChange, getConversation).sessionId === id;

  return (
    <li
      className={cn(
        "group hover:bg-muted flex min-w-0 items-center rounded-md",
        isOpen && "bg-muted font-medium",
      )}
    >
      <button
        type="button"
        title={`${question}\n${timeAgo(time)}`}
        aria-current={isOpen}
        aria-busy={opening}
        className="min-w-0 grow truncate rounded-md py-2 pl-2 text-left aria-busy:opacity-50"
        onClick={onOpen}
      >
        {question}
      </button>
      {/* With a mouse, only on the row it is over. */}
      <button
        type="button"
        title="Xóa"
        aria-label={`Xóa cuộc trò chuyện: ${question}`}
        className="text-muted-foreground hover:text-destructive grid size-9 shrink-0 place-items-center rounded-md group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:hover)]:not-group-hover:not-group-focus-within:opacity-0"
        onClick={onDelete}
      >
        <Icon name="trash" />
      </button>
    </li>
  );
}
