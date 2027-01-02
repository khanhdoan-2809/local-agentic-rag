import { useId, useMemo } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import type { Schemas } from "@/api/client";
import { CopyAnswer } from "@/components/CopyAnswer";
import type { Answered } from "@/conversation";
import { citedSources, linkCitations, place } from "@/lib/citations";
import { formatScore, formatSeconds } from "@/lib/format";

type Source = Schemas["SourceResponse"];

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
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <AnswerText answer={answer} sources={sources} listId={listId} />
      {awaitingReply && (
        <p className="border-primary/40 rounded-md border px-3 py-2">
          Trợ lý cần thêm thông tin: tin nhắn tiếp theo là câu trả lời cho câu hỏi này. Muốn hỏi
          việc khác, hãy bấm “Cuộc trò chuyện mới”.
        </p>
      )}
      {sources.length > 0 && <Sources sources={sources} listId={listId} />}
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
        <CopyAnswer answer={answer} sources={sources} />
        {run && <Steps run={run} />}
      </div>
    </div>
  );
}

function Steps({ run }: { run: NonNullable<Answered["run"]> }) {
  const cached = run.activities.some(({ action }) => action === "answer_cache_hit");

  return (
    <details className="text-muted-foreground min-w-0 grow basis-60 text-xs">
      <summary className="hover:text-foreground w-fit cursor-pointer leading-8">
        Các bước xử lý · {cached ? "Từ bộ nhớ đệm" : "Câu trả lời mới"} ·{" "}
        {formatSeconds(run.seconds)}
      </summary>
      <ol className="my-1 grid list-decimal gap-1.5 pl-5">
        {run.activities.map(({ action, query, result_count: count }, index) => (
          // oxlint-disable-next-line react/no-array-index-key
          <li key={index} className="wrap-anywhere">
            {ACTIVITIES[action] ?? action}
            {query && (
              <>
                {" "}
                <code className="bg-muted text-foreground rounded px-1 font-mono">{query}</code>
              </>
            )}{" "}
            ({count} kết quả)
          </li>
        ))}
      </ol>
      {run.requestId && (
        <p className="mt-2 wrap-anywhere">
          Mã yêu cầu: <code className="font-mono select-all">{run.requestId}</code>
        </p>
      )}
    </details>
  );
}

/**
 * Markdown, without HTML, pictures and links: text hidden in a document could
 * make the model write one that sends the conversation to another server.
 */
function AnswerText({
  answer,
  sources,
  listId,
}: {
  answer: string;
  sources: Source[];
  listId: string;
}) {
  const components = useMemo<Components>(() => {
    const citation = (number: number) => {
      const source = sources[number - 1];

      return (
        source && (
          <button
            key={number}
            type="button"
            title={place(source)}
            className="text-primary hover:bg-primary/10 rounded px-0.5 font-medium"
            onClick={() => document.getElementById(sourceId(listId, number))?.focus()}
          >
            [{number}]
          </button>
        )
      );
    };

    return {
      img: () => null,
      a: ({ href, children }) => {
        const numbers = citedSources(href);

        if (!numbers) return <>{children}</>;

        return (
          <>
            {numbers.slice(0, -1).map(citation)}
            <span className="whitespace-nowrap">
              {citation(numbers.at(-1)!)}
              {children}
            </span>
          </>
        );
      },
    };
  }, [sources, listId]);

  return (
    <div className="answer">
      <Markdown remarkPlugins={PLUGINS} components={components}>
        {linkCitations(answer, sources)}
      </Markdown>
    </div>
  );
}

const sourceId = (listId: string, number: number) => `${listId}-${number}`;

function Sources({ sources, listId }: { sources: Source[]; listId: string }) {
  return (
    <section aria-label="Nguồn tham khảo">
      <h2 className="text-muted-foreground mb-2 text-xs font-medium">
        Nguồn tham khảo ({sources.length})
      </h2>
      <ol className="grid gap-2 sm:grid-cols-2">
        {sources.map(({ chunk_id: id, source, page, score }, index) => (
          <li
            key={id}
            id={sourceId(listId, index + 1)}
            tabIndex={-1}
            className="bg-card focus:border-ring focus:bg-primary/10 flex min-w-0 scroll-mt-20 scroll-mb-36 gap-2 rounded-lg border px-3 py-2 transition-colors outline-none"
          >
            <span className="text-primary font-medium">[{index + 1}]</span>
            <span className="min-w-0">
              <span className="line-clamp-2 font-medium wrap-anywhere" title={source}>
                {source}
              </span>
              <span className="text-muted-foreground text-xs">
                {page > 0 && `Trang ${page} · `}điểm {formatScore(score)}
              </span>
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}
