import { useEffect, useState } from "react";

/** The API answers all at once, so the time is the only progress there is. */
export function Waiting() {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const started = Date.now();
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(timer);
  }, []);

  return (
    <div className="grid gap-1">
      <p>
        <span role="status" className="motion-safe:animate-pulse">
          Đang tìm kiếm và suy nghĩ…
        </span>
        {seconds > 0 && (
          <span role="timer" aria-live="off" className="text-muted-foreground ml-2 tabular-nums">
            {seconds} giây
          </span>
        )}
      </p>
      <p className="text-muted-foreground text-xs">
        Câu trả lời mới có thể mất khoảng một phút. Trong lúc chờ, bạn có thể mở cuộc trò chuyện
        khác: câu trả lời sẽ nằm trong danh sách.
      </p>
    </div>
  );
}
