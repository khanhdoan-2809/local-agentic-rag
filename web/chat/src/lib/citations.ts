import type { Schemas } from "@/api/client";

type Source = Schemas["SourceResponse"];

// One or more citations, and the punctuation after them.
const CITATIONS = /( ?)((?:\[\[[A-Za-z0-9_-]+\]\] ?)*\[\[[A-Za-z0-9_-]+\]\])([.,;:!?)]*)/g;
const ID = /\[\[([A-Za-z0-9_-]+)\]\]/g;
const LINK = /^#sources-(\d+(?:-\d+)*)$/;

/** The agent cites passages as [[chunk_id]]. Unknown ones are left out. */
function replaceCitations(
  answer: string,
  sources: Source[],
  write: (numbers: number[], punctuation: string) => string,
): string {
  const numbers = new Map(sources.map(({ chunk_id: id }, index) => [id, index + 1]));

  return answer.replace(CITATIONS, (_, space: string, cited: string, punctuation: string) => {
    const known = [...cited.matchAll(ID)].flatMap(([, id]) => numbers.get(id!) ?? []);
    return known.length > 0 ? space + write(known, punctuation) : punctuation;
  });
}

/**
 * Citations as one Markdown link, with the punctuation as its text, so that the
 * page can keep a full stop on the line of its citation.
 */
export const linkCitations = (answer: string, sources: Source[]): string =>
  replaceCitations(
    answer,
    sources,
    (numbers, punctuation) => `[${punctuation.replace(/[!)]/g, "\\$&")}](#sources-${numbers.join("-")})`,
  );

/** The sources' numbers, when the address is one of linkCitations. */
export const citedSources = (href: string | undefined): number[] | null =>
  LINK.exec(href ?? "")?.[1]?.split("-").map(Number) ?? null;

export const place = ({ source, page }: Source) => (page > 0 ? `${source}, trang ${page}` : source);

/** To paste somewhere else: the answer still says where it comes from. */
export function answerAsText(answer: string, sources: Source[]): string {
  const text = replaceCitations(
    answer,
    sources,
    (numbers, punctuation) => numbers.map((number) => `[${number}]`).join("") + punctuation,
  );
  const list = sources.map((source, index) => `[${index + 1}] ${place(source)}`);

  return list.length > 0 ? `${text}\n\nNguồn:\n${list.join("\n")}` : text;
}
