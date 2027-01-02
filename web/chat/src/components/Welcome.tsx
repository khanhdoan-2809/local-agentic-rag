import { useMe, useStatus } from "@/api/queries";
import { EXAMPLES } from "@/lib/app";

export function Welcome({ onAsk }: { onAsk: (question: string) => void }) {
  const noDocuments = useStatus().data?.indexed_chunks === 0;
  const isAdmin = useMe().data?.role === "admin";

  return (
    <div className="m-auto w-full py-8 text-center">
      <img src="/favicon.svg" alt="" className="mx-auto mb-4 size-12" />
      <h1 className="text-2xl font-semibold text-balance">Hỏi đáp về khoản vay</h1>
      <p className="text-muted-foreground mt-2 text-base text-balance">
        Câu trả lời dựa trên tài liệu đã nạp, kèm trích dẫn nguồn.
      </p>
      {noDocuments ? (
        <p role="status" className="bg-card mx-auto mt-8 max-w-md rounded-lg border px-4 py-3">
          Chưa có tài liệu nào nên trợ lý chưa trả lời được.{" "}
          {isAdmin
            ? "Hãy bấm “Nạp tài liệu” ở thanh bên."
            : "Hãy nhờ quản trị viên nạp tài liệu."}
        </p>
      ) : (
        <ul aria-label="Câu hỏi ví dụ" className="mt-8 grid gap-2.5 text-left sm:grid-cols-2">
          {EXAMPLES.map((question) => (
            <li key={question} className="grid">
              <button
                type="button"
                className="bg-card hover:border-primary hover:bg-primary/5 rounded-xl border px-4 py-3 text-left transition-colors"
                onClick={() => onAsk(question)}
              >
                {question}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
