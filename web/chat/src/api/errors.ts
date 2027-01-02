import { ApiError, type Schemas } from "./client";

type ErrorTexts = Partial<Record<Schemas["ErrorCode"], string>>;

const WAIT = "{wait}";

const BY_CODE: ErrorTexts = {
  invalid_credentials: "Email hoặc mật khẩu không đúng.",
  invalid_token: "Phiên đăng nhập đã kết thúc. Hãy đăng nhập lại.",
  permission_denied: "Chỉ quản trị viên mới được làm việc này.",
  origin_not_allowed: "Máy chủ không nhận đăng nhập từ địa chỉ này của trang.",
  validation_failed: "Nội dung gửi đi không hợp lệ.",

  rate_limited: `Quá nhiều yêu cầu. Vui lòng thử lại sau ${WAIT} giây.`,
  server_busy: `Máy chủ đang bận. Vui lòng thử lại sau ${WAIT} giây.`,
  database_unavailable: `Cơ sở dữ liệu tạm thời không hoạt động. Vui lòng thử lại sau ${WAIT} giây.`,

  chat_rejected: "Trợ lý không nhận câu hỏi này. Hãy viết lại câu hỏi.",
  chat_timeout:
    "Câu trả lời mất quá nhiều thời gian nên API đã dừng. Hãy thử câu hỏi ngắn hơn.",
  chat_failed: "Trợ lý gặp lỗi khi trả lời. Hãy thử lại.",

  conversation_not_found: "Cuộc trò chuyện này không còn nữa.",
  history_unavailable: `Lịch sử trò chuyện tạm thời không hoạt động. Vui lòng thử lại sau ${WAIT} giây.`,

  document_not_found: "Không tìm thấy tài liệu này.",
  job_not_found: "Không tìm thấy việc nạp tài liệu này.",
  queue_full: `Có quá nhiều việc nạp tài liệu đang chờ. Vui lòng thử lại sau ${WAIT} giây.`,
  queue_unavailable: `Hàng đợi tạm thời không hoạt động. Vui lòng thử lại sau ${WAIT} giây.`,
};

/** For a code this page doesn't know: the API may add some. */
const BY_STATUS: Record<number, string | undefined> = {
  401: BY_CODE.invalid_token,
  403: BY_CODE.permission_denied,
  429: BY_CODE.rate_limited,
  503: BY_CODE.server_busy,
  504: BY_CODE.chat_timeout,
};

/** In Vietnamese. `texts` are for codes that mean something else at one place. */
export function errorText(error: Error, texts: ErrorTexts = {}): string {
  if (error.name === "TimeoutError") return "API không phản hồi. Hãy thử lại sau.";
  if (!(error instanceof ApiError)) return "Không kết nối được máy chủ. Hãy kiểm tra mạng.";

  const code = error.code as Schemas["ErrorCode"] | undefined;
  const text = (code && (texts[code] ?? BY_CODE[code])) ?? BY_STATUS[error.status];

  return (
    text?.replace(WAIT, String(error.retryAfter ?? "vài")) ??
    `Lỗi API ${error.status}: ${error.message}`
  );
}
