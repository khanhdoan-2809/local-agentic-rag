import { expect, test } from "vitest";

import { axisSteps, browserName, firstOfLastDays, localMidnight, plural, words } from "./format";

test.each([
  [0, [0, 1]],
  [3, [0, 1, 2, 3]],
  [7, [0, 2, 4, 6, 8]],
  [100, [0, 50, 100]],
  [1234, [0, 500, 1000, 1500]],
])("the axis for %i has round steps", (highest, steps) => {
  expect(axisSteps(highest)).toEqual(steps);
});

test("a day ends at the next midnight, also at the end of a month", () => {
  const start = new Date(localMidnight("2026-01-31"));
  const end = new Date(localMidnight("2026-01-31", 1));

  expect([start.getDate(), start.getHours()]).toEqual([31, 0]);
  expect([end.getMonth(), end.getDate(), end.getHours()]).toEqual([1, 1, 0]);
});

test("names from the API read as text", () => {
  expect(words("USER_ROLE_CHANGED")).toBe("User role changed");
  expect(plural(1, "session")).toBe("1 session");
  expect(plural(1200, "session")).toBe("1,200 sessions");
});

const CHROME = "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0";

test.each([
  [`Mozilla/5.0 (Windows NT 10.0; Win64; x64) ${CHROME} Safari/537.36`, "Chrome on Windows"],
  [`Mozilla/5.0 (Windows NT 10.0; Win64; x64) ${CHROME} Safari/537.36 Edg/143.0.0.0`, "Edge on Windows"],
  [`Mozilla/5.0 (Linux; Android 10; K) ${CHROME} Mobile Safari/537.36`, "Chrome on Android"],
  [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1",
    "Safari on iOS",
  ],
  ["Mozilla/5.0 (X11; Linux x86_64; rv:146.0) Gecko/20100101 Firefox/146.0", "Firefox on Linux"],
  ["curl/8.16.0", "curl/8.16.0"],
])("%s is shown as %s", (userAgent, name) => {
  expect(browserName(userAgent)).toBe(name);
});

test("the last days count today, in UTC", () => {
  const now = Date.parse("2027-01-02T23:30:00Z");

  expect(firstOfLastDays(1, now)).toBe("2027-01-02");
  expect(firstOfLastDays(7, now)).toBe("2026-12-27");
});
