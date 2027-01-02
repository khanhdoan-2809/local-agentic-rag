import { expect, test } from "vitest";

import { formatNumber, formatScore, formatSeconds, timeAgo } from "./format";

test("numbers are written as in Vietnamese", () => {
  expect(formatNumber(1234)).toBe("1.234");
  expect(formatSeconds(2.345)).toBe("2,3 giây");
  expect(formatScore(0.5)).toBe("0,500");
});

test.each([
  [-5, "vừa xong"], // the two clocks differ a little
  [59, "vừa xong"],
  [5 * 60, "5 phút trước"],
  [3 * 3600, "3 giờ trước"],
  [50 * 3600, "2 ngày trước"],
])("%i seconds ago", (seconds, text) => {
  const now = Date.now();
  expect(timeAgo(now / 1000 - seconds, now)).toBe(text);
});
