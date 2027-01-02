import { expect, test } from "vitest";

import { axisSteps, localMidnight, plural, words } from "./format";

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
