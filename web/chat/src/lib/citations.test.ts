import { expect, test } from "vitest";

import { citedSource, linkCitations } from "./citations";

const source = (chunk_id: string) => ({ chunk_id, source: "loan.pdf", page: 1, score: 0.9 });

test("a citation becomes a link to its place in the list of sources", () => {
  const text = linkCitations("80% [[b-2]], nhưng [[a_1]].", [source("a_1"), source("b-2")]);

  expect(text).toBe("80% [\\[2\\]](#source-2), nhưng [\\[1\\]](#source-1).");
});

test("a citation of an unknown passage is left out", () => {
  expect(linkCitations("80% [[c]].", [source("a")])).toBe("80%.");
});

test("only the addresses made here are sources", () => {
  expect(citedSource("#source-12")).toBe(12);
  expect(citedSource("https://example.com/#source-1")).toBeNull();
  expect(citedSource("#source-")).toBeNull();
  expect(citedSource(undefined)).toBeNull();
});
