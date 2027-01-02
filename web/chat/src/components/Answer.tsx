import { useId, useMemo } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import type { Schemas } from "@/api/client";
import type { Answered } from "@/conversation";
import { citedSource, linkCitations } from "@/lib/citations";
import { formatScore, formatSeconds } from "@/lib/format";

const PLUGINS = [remarkGfm];

const ACTIVITIES: Record<string, string | undefined> = {
  search_documents: "Tìm kiếm tài liệu",
  answer_cache_hit: "Lấy câu trả lời từ bộ nhớ đệm",
  small_talk: "Trả lời trực tiếp, không cần tìm kiếm",
  empty_index: "Chưa có tài liệu nào được nạp",
  duplicate_search_skipped: "Bỏ qua tìm kiếm trùng lặp",
  limit_reached: "Đã đạt giới hạn số lần tìm kiếm",
  invalid_tool_request: "Yêu cầu tìm kiếm không hợp lệ",
  asked_user: "Hỏi lại bạn",
  user_replied: "Tiếp tục với câu trả lời của bạn",
};

export function Answer({ answer, sources, awaitingReply, run }: Answered) {
  const listId = useId();

  return (
    <div className="grid gap-3">
      <AnswerText text={linkCitations(answer, sources)} listId={listId} />
      {awaitingReply && (
        <p className="border-primary/40 rounded-md border px-3 py-2">
          Trợ lý cần thêm thông tin: tin nhắn tiếp theo là câu trả lời cho câu hỏi này. Muốn hỏi
          việc khác, hãy bấm “Cuộc trò chuyện mới”.
        </p>
      )}
      {run && <RunSummary run={run} sourceCount={sources.length} />}
      {sources.length > 0 && <Sources sources={sources} listId={listId} />}
      {run && <Activities activities={run.activities} />}
    </div>
  );
}

type Run = NonNullable<Answered["run"]>;

function RunSummary({ run, sourceCount }: { run: Run; sourceCount: number }) {
  const actions = run.activities.map(({ action }) => action);
  const searches = actions.filter((action) => action === "search_documents").length;

  return (
    <p className="text-muted-foreground text-xs wrap-anywhere">
      {[
        actions.includes("answer_cache_hit") ? "Từ bộ nhớ đệm" : "Câu trả lời mới",
        formatSeconds(run.seconds),
        `${searches} lần tìm kiếm`,
        `${sourceCount} nguồn`,
      ].join(" · ")}
      {run.requestId && (
        <>
          {" · Mã yêu cầu: "}
          <code className="font-mono select-all">{run.requestId}</code>
        </>
      )}
    </p>
  );
}

function Activities({ activities }: Pick<Run, "activities">) {
  return (
    <details>
      <summary className="cursor-pointer">Các bước xử lý</summary>
      <ul className="mt-2 grid list-disc gap-1 pl-5">
        {activities.map(({ action, query, result_count: count }, index) => (
          // oxlint-disable-next-line react/no-array-index-key
          <li key={index} className="wrap-anywhere">
            {ACTIVITIES[action] ?? action}
            {query && (
              <>
                {" "}
                <code className="bg-muted rounded px-1 font-mono text-xs">{query}</code>
              </>
            )}{" "}
            ({count} kết quả)
          </li>
        ))}
      </ul>
    </details>
  );
}

/**
 * Markdown, without HTML, pictures and links: text hidden in a document could
 * make the model write one that sends the conversation to another server.
 */
function AnswerText({ text, listId }: { text: string; listId: string }) {
  const components = useMemo<Components>(
    () => ({
      img: () => null,
      a: ({ href, children }) => {
        const source = citedSource(href);

        return source === null ? (
          <>{children}</>
        ) : (
          <button
            type="button"
            title={`Xem nguồn ${source}`}
            className="text-primary font-medium hover:underline"
            onClick={() => showSource(listId, source)}
          >
            {children}
          </button>
        );
      },
    }),
    [listId],
  );

  return (
    <div className="answer">
      <Markdown remarkPlugins={PLUGINS} components={components}>
        {text}
      </Markdown>
    </div>
  );
}

const sourceId = (listId: string, number: number) => `${listId}-${number}`;

function showSource(listId: string, number: number): void {
  const item = document.getElementById(sourceId(listId, number));
  const list = item?.closest("details");

  if (!item || !list) return;

  list.open = true;
  item.focus();
}

function Sources({
  sources,
  listId,
}: {
  sources: Schemas["SourceResponse"][];
  listId: string;
}) {
  return (
    <details>
      <summary className="cursor-pointer">Nguồn tham khảo ({sources.length})</summary>
      <ol className="mt-2 grid gap-1">
        {sources.map(({ chunk_id: id, source, page, score }, index) => (
          <li
            key={id}
            id={sourceId(listId, index + 1)}
            tabIndex={-1}
            className="focus:bg-muted rounded-md px-2 py-1 wrap-anywhere"
          >
            [{index + 1}] <strong>{source}</strong>
            {page > 0 && `, trang ${page}`} (điểm {formatScore(score)})
          </li>
        ))}
      </ol>
    </details>
  );
}
