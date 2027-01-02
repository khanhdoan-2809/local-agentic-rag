import { expect, test } from "vitest";

import { ApiError } from "./client";
import { errorText } from "./errors";

test("the code decides, not the status", () => {
  expect(errorText(new ApiError(503, { code: "server_busy" }, 5))).toBe(
    "Máy chủ đang bận. Vui lòng thử lại sau 5 giây.",
  );
  expect(errorText(new ApiError(503, { code: "queue_full" }, 30))).toContain("nạp tài liệu đang chờ");
});

test("without a Retry-After the wait is vague", () => {
  expect(errorText(new ApiError(429, { code: "rate_limited" }))).toContain("sau vài giây");
});

test("a new code is understood by its status", () => {
  expect(errorText(new ApiError(429, { code: "too_many_tokens" }, 9))).toContain("sau 9 giây");
  expect(errorText(new ApiError(418, { code: "teapot", detail: "No coffee" }))).toBe(
    "Lỗi API 418: No coffee",
  );
});

test("one place can say it in its own words", () => {
  const error = new ApiError(401, { code: "invalid_token" });
  expect(errorText(error, { invalid_token: "Mã không đúng." })).toBe("Mã không đúng.");
});

test("no answer at all", () => {
  expect(errorText(new TypeError("Failed to fetch"))).toContain("Không kết nối được máy chủ");
  expect(errorText(new DOMException("", "TimeoutError"))).toContain("API không phản hồi");
});
