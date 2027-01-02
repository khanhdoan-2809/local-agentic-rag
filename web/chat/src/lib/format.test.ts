import { expect, test } from "vitest";

import { formatNumber, formatScore, formatSeconds, groupByAge, timeAgo } from "./format";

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

test("conversations are grouped by the user's own days", () => {
  const at = (text: string) => ({ updated_at: new Date(text).getTime() / 1000, text });
  const groups = groupByAge(
    [
      at("2027-01-02T09:30"), // the server's clock is a bit ahead
      at("2027-01-02T00:00"),
      at("2027-01-01T23:59"),
      at("2026-12-31T23:59"),
      at("2026-12-26T00:00"),
      at("2026-12-25T23:59"),
    ],
    new Date("2027-01-02T09:00"),
  );

  expect(groups.map(({ label, items }) => [label, items.map(({ text }) => text.slice(5))])).toEqual([
    ["Hôm nay", ["01-02T09:30", "01-02T00:00"]],
    ["Hôm qua", ["01-01T23:59"]],
    ["7 ngày qua", ["12-31T23:59", "12-26T00:00"]],
    ["Cũ hơn", ["12-25T23:59"]],
  ]);
  expect(groupByAge([])).toEqual([]);
});
