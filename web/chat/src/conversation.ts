/**
 * The conversation on this page. It is kept outside the components, so it
 * outlives the login form: a question that the end of a login cut off is asked
 * again when the same person is back.
 */
import { loggedInUser, loginStatus, onLoginChange } from "@shared/api/login";

import { ApiError, type Schemas, api, read } from "./api/client";

export interface Answered {
  status: "answered";
  answer: string;
  sources: Schemas["SourceResponse"][];
  /** The answer is a question to the user, who hasn't replied yet. */
  awaitingReply: boolean;
  /** How it was made. The API doesn't keep this, so an old answer has none. */
  run?: {
    seconds: number;
    requestId: string | null;
    activities: Schemas["ActivityResponse"][];
  };
}

export type Turn = { id: number; question: string } & (
  | { status: "asking" }
  | { status: "cut off" }
  | { status: "failed"; error: Error }
  | Answered
);

interface Conversation {
  /** Whose it is. Null until a login, and after logging out. */
  user: string | null;
  /** Null until the first answer. */
  sessionId: string | null;
  turns: Turn[];
  /** Answers since the page was opened, also to questions the user left. */
  answers: number;
}

// A bit longer than the API's REQUEST_TIMEOUT_SECONDS (180), so that the page
// shows the API's own answer instead of giving up first.
const TIMEOUT_MS = 200_000;

let conversation: Conversation = { user: null, sessionId: null, turns: [], answers: 0 };
let lastId = 0;
let asking: object | undefined; // the last question, unless the user left it
let opening: AbortController | undefined;
let person = new AbortController(); // stops what runs for someone who is gone
const listeners = new Set<() => void>();

export const getConversation = () => conversation;

export function onConversationChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function set(next: Conversation): void {
  conversation = next;
  listeners.forEach((listener) => listener());
}

function setTurn(turn: Turn): void {
  const others = conversation.turns.filter(({ id }) => id !== turn.id);
  set({ ...conversation, turns: [...others, turn] });
}

/** A question that is still being answered is left: its answer goes to the old conversations. */
function startAs(user: string | null): void {
  opening?.abort();
  asking = undefined;

  if (user !== conversation.user) {
    person.abort();
    person = new AbortController();
  }

  set({ ...conversation, user, sessionId: null, turns: [] });
}

export const startNewConversation = () => startAs(conversation.user);

/** After logging out. The next person must not see it. */
export const forgetConversation = () => startAs(null);

/** An old one. The next question continues it. */
export async function openConversation(sessionId: string): Promise<void> {
  opening?.abort();
  const mine = (opening = new AbortController());

  try {
    const old = await read(
      api.GET("/api/v1/conversations/{session_id}", {
        params: { path: { session_id: sessionId } },
        signal: mine.signal,
      }),
    );

    if (mine.signal.aborted) return;

    startAs(conversation.user);
    set({
      ...conversation,
      sessionId,
      turns: old.turns.map((turn, index) => ({
        ...turn,
        id: (lastId += 1),
        status: "answered",
        awaitingReply: old.awaiting_reply && index === old.turns.length - 1,
      })),
    });
  } catch (error) {
    if (!mine.signal.aborted) throw error;
  }
}

/** For good. Also fine when it is already gone. */
export async function deleteConversation(sessionId: string): Promise<void> {
  try {
    await read(
      api.DELETE("/api/v1/conversations/{session_id}", {
        params: { path: { session_id: sessionId } },
      }),
    );
  } catch (error) {
    if (!(error instanceof ApiError && error.code === "conversation_not_found")) throw error;
  }

  if (conversation.sessionId === sessionId) startAs(conversation.user);
}

export const ask = (question: string) => send({ id: (lastId += 1), question });

/** Only ever because someone asked for it, or the API refused the login before doing anything. */
export const askAgain = ({ id, question }: Turn) => send({ id, question });

async function send(turn: { id: number; question: string }): Promise<void> {
  const mine = (asking = {});
  opening?.abort();
  setTurn({ ...turn, status: "asking" });

  const started = performance.now();

  try {
    const call = api.POST("/api/v1/chat", {
      body: { message: turn.question, session_id: conversation.sessionId },
      signal: AbortSignal.any([person.signal, AbortSignal.timeout(TIMEOUT_MS)]),
    });
    const { answer, sources, activities, ...rest } = await read(call);
    const requestId = (await call).response.headers.get("X-Request-ID");
    const seconds = (performance.now() - started) / 1000;

    set({ ...conversation, answers: conversation.answers + 1 });

    if (asking !== mine) return;

    set({ ...conversation, sessionId: rest.session_id });
    setTurn({
      ...turn,
      status: "answered",
      answer,
      sources,
      awaitingReply: rest.awaiting_reply,
      run: { seconds, requestId, activities },
    });
  } catch (error) {
    if (asking !== mine) return;

    const loginEnded =
      error instanceof ApiError && error.status === 401 && loginStatus() === "out";

    setTurn(
      loginEnded
        ? { ...turn, status: "cut off" }
        : { ...turn, status: "failed", error: error as Error },
    );
  }
}

onLoginChange(() => {
  const user = loggedInUser();

  if (!user) return; // it waits for the same person

  if (user !== conversation.user) startAs(user);

  const last = conversation.turns.at(-1);

  if (last?.status === "cut off") void askAgain(last);
});
