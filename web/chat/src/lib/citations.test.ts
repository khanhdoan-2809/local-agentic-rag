import { expect, test } from "vitest";

import { answerAsText, citedSources, linkCitations } from "./citations";

const source = (chunk_id: string, page = 1) => ({ chunk_id, source: "loan.pdf", page, score: 0.9 });

test("a citation becomes a link to its place in the list of sources", () => {
  const text = linkCitations("80% [[b-2]], nhưng [[a_1]] thì", [source("a_1"), source("b-2")]);

  expect(text).toBe("80% [,](#sources-2) nhưng [](#sources-1) thì");
});

test("citations next to each other are one link, with the punctuation after them", () => {
  const sources = [source("a"), source("b")];

  expect(linkCitations("80% [[a]][[b]].", sources)).toBe("80% [.](#sources-1-2)");
  expect(linkCitations("(80% [[a]] [[b]]).", sources)).toBe("(80% [\\).](#sources-1-2)");
});

test("a citation of an unknown passage is left out", () => {
  expect(linkCitations("80% [[c]].", [source("a")])).toBe("80%.");
  expect(linkCitations("80% [[c]][[a]].", [source("a")])).toBe("80% [.](#sources-1)");
});

test("only the addresses made here are sources", () => {
  expect(citedSources("#sources-12")).toEqual([12]);
  expect(citedSources("#sources-1-3")).toEqual([1, 3]);
  expect(citedSources("https://example.com/#sources-1")).toBeNull();
  expect(citedSources("#sources-")).toBeNull();
  expect(citedSources(undefined)).toBeNull();
});

test("a copied answer names its sources", () => {
  expect(answerAsText("80% [[a]][[b]].", [source("a", 4), source("b", 0)])).toBe(
    "80% [1][2].\n\nNguồn:\n[1] loan.pdf, trang 4\n[2] loan.pdf",
  );
  expect(answerAsText("Xin chào!", [])).toBe("Xin chào!");
});
