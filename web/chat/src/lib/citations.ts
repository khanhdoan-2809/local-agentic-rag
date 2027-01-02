import type { Schemas } from "@/api/client";

const CITATION = /( ?)\[\[([A-Za-z0-9_-]+)\]\]/g;
const LINK = /^#source-(\d+)$/;

/**
 * The agent cites passages as [[chunk_id]]. Here: as a link to the source's place
 * in the list, or nothing when it isn't there (answers saved without sources).
 */
export function linkCitations(answer: string, sources: Schemas["SourceResponse"][]): string {
  const numbers = new Map(sources.map(({ chunk_id: id }, index) => [id, index + 1]));

  return answer.replace(CITATION, (_, space: string, id: string) => {
    const number = numbers.get(id);
    return number ? `${space}[\\[${number}\\]](#source-${number})` : "";
  });
}

/** The source's number, when the address is one of linkCitations. */
export const citedSource = (href: string | undefined) => Number(LINK.exec(href ?? "")?.[1]) || null;
