import { beforeEach, expect, test, vi } from "vitest";

const BASE = "/api/v1/auth/browser";

/** Accepts every login, and knows one access token at a time. */
class FakeApi {
  questions: { message: string; session_id: string | null }[] = [];
  token = "";
  tokens = 0;
  refreshStatus = 200;
  chatStatus = 200;
  hold: Promise<void> | undefined;
  old: Record<string, string[]> = {};
  deleteStatus = 204;

  newToken(user: string): Response {
    this.token = `h.${btoa(JSON.stringify({ sub: user, n: (this.tokens += 1) }))}.s`;
    return Response.json({ access_token: this.token });
  }

  fetch = async (input: string | Request, init?: RequestInit): Promise<Response> => {
    const path = typeof input === "string" ? input : new URL(input.url).pathname;

    if (path === `${BASE}/login`) return this.newToken(JSON.parse(String(init!.body)).email);
    if (path === `${BASE}/logout`) return new Response(null, { status: 204 });
    if (path === `${BASE}/refresh`) {
      return this.refreshStatus === 200
        ? this.newToken("an")
        : Response.json({}, { status: this.refreshStatus });
    }

    const request = input as Request;
    if (request.headers.get("Authorization") !== `Bearer ${this.token}`) {
      return Response.json({ code: "invalid_token" }, { status: 401 });
    }

    if (request.method === "DELETE") {
      if (this.deleteStatus !== 204) return Response.json({}, { status: this.deleteStatus });

      const id = path.split("/").at(-1)!;
      if (!this.old[id]) {
        return Response.json({ code: "conversation_not_found" }, { status: 404 });
      }

      delete this.old[id];
      return new Response(null, { status: 204 });
    }

    if (request.method === "GET") {
      const id = path.split("/").at(-1)!;
      const hold = this.hold;
      await hold;
      return this.old[id]
        ? Response.json({
            session_id: id,
            awaiting_reply: id === "waiting",
            turns: this.old[id].map((question) => ({ question, answer: "old", sources: [] })),
          })
        : Response.json({ code: "conversation_not_found" }, { status: 404 });
    }

    const body = await request.json();
    this.questions.push(body);
    await this.hold;
    if (this.chatStatus !== 200) return Response.json({}, { status: this.chatStatus });

    return Response.json(
      { answer: `Answer to: ${body.message}`, session_id: "chat-1", sources: [], activities: [] },
      { headers: { "X-Request-ID": "r-1" } },
    );
  };
}

// Outside a browser there is no page that a path could belong to.
const PageRequest = class extends Request {
  constructor(input: string | URL | Request, init?: RequestInit) {
    super(typeof input === "string" ? new URL(input, "http://app/") : input, init);
  }
};

let api: FakeApi;
let login: typeof import("@shared/api/login");
let chat: typeof import("./conversation");

const shown = () =>
  chat
    .getConversation()
    .turns.map((turn) => [
      turn.question,
      turn.status === "answered" ? turn.answer : turn.status,
    ]);

/** Until the last question isn't being answered any more. */
const answered = () =>
  vi.waitFor(() => expect(chat.getConversation().turns.at(-1)?.status).not.toBe("asking"));

function endLogin(): void {
  api.token = "another";
  api.refreshStatus = 401;
}

beforeEach(async () => {
  api = new FakeApi();
  vi.stubGlobal("fetch", api.fetch);
  vi.stubGlobal("Request", PageRequest);
  vi.stubGlobal("localStorage", { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() });
  vi.resetModules();
  login = await import("@shared/api/login");
  chat = await import("./conversation");
  await login.logIn("an", "right");
});

test("a second question continues the conversation", async () => {
  await chat.ask("one");
  await chat.ask("two");

  expect(shown()).toEqual([
    ["one", "Answer to: one"],
    ["two", "Answer to: two"],
  ]);
  expect(api.questions).toEqual([
    { message: "one", session_id: null },
    { message: "two", session_id: "chat-1" },
  ]);
  expect(chat.getConversation().turns[0]).toMatchObject({ run: { requestId: "r-1" } });
});

test("an old access token is replaced, and the question sent once", async () => {
  api.token = "another";
  await chat.ask("one");

  expect(shown()).toEqual([["one", "Answer to: one"]]);
  expect(api.questions).toHaveLength(1);
});

test("a question cut off by the end of the login is answered after the next one", async () => {
  await chat.ask("one");
  endLogin();
  await chat.ask("two");

  expect(login.loginStatus()).toBe("out");
  expect(shown()[1]).toEqual(["two", "cut off"]);

  await login.logIn("an", "right");
  await answered();

  expect(shown()[1]).toEqual(["two", "Answer to: two"]);
  expect(api.questions).toEqual([
    { message: "one", session_id: null },
    { message: "two", session_id: "chat-1" },
  ]);
});

test("someone else never sees the last chat, and its question is not sent for them", async () => {
  await chat.ask("my salary is 10");
  endLogin();
  await chat.ask("can I get a loan?");
  await login.logIn("binh", "right");

  expect(shown()).toEqual([]);

  await chat.ask("hello");

  expect(api.questions.at(-1)).toEqual({ message: "hello", session_id: null });
  expect(api.questions).toHaveLength(2);
});

test("a failed refresh does not end the login", async () => {
  api.token = "another";
  api.refreshStatus = 503;
  await chat.ask("one");

  expect(shown()).toEqual([["one", "failed"]]);
  expect(login.loginStatus()).toBe("in");

  api.refreshStatus = 200;
  await chat.askAgain(chat.getConversation().turns[0]!);

  expect(shown()).toEqual([["one", "Answer to: one"]]);
});

test("a question that failed is not sent again by itself", async () => {
  api.chatStatus = 502;
  await chat.ask("one");

  api.token = "another"; // a refresh also tells everyone that there is a login
  await login.refresh(null);
  await login.logIn("an", "right");

  expect(shown()).toEqual([["one", "failed"]]);
  expect(api.questions).toHaveLength(1);
});

test("a new conversation forgets the question that is being answered", async () => {
  let release = () => {};
  api.hold = new Promise((resolve) => (release = resolve));
  const asked = chat.ask("one");
  await vi.waitFor(() => expect(api.questions).toHaveLength(1));

  chat.startNewConversation();
  release();
  await asked;

  expect(shown()).toEqual([]);

  await chat.ask("two");

  expect(api.questions.at(-1)).toEqual({ message: "two", session_id: null });
});

test("an old conversation is shown, and the next question continues it", async () => {
  api.old = { "chat-9": ["one", "two"], waiting: ["house?"] };
  await chat.ask("something else");
  await chat.openConversation("chat-9");

  expect(shown()).toEqual([
    ["one", "old"],
    ["two", "old"],
  ]);

  await chat.ask("three");

  expect(api.questions.at(-1)).toEqual({ message: "three", session_id: "chat-9" });
  expect(new Set(chat.getConversation().turns.map(({ id }) => id)).size).toBe(3);

  await chat.openConversation("waiting");

  expect(chat.getConversation().turns).toMatchObject([{ awaitingReply: true }]);
});

test("a conversation that is gone leaves the page as it is", async () => {
  await chat.ask("one");

  await expect(chat.openConversation("gone")).rejects.toMatchObject({ status: 404 });
  expect(shown()).toEqual([["one", "Answer to: one"]]);
});

test("the answer to a question that was left goes to the list, not to the page", async () => {
  api.old = { "chat-9": ["old one"] };
  let release = () => {};
  api.hold = new Promise((resolve) => (release = resolve));
  const asked = chat.ask("slow");
  await vi.waitFor(() => expect(api.questions).toHaveLength(1));

  api.hold = undefined;
  await chat.openConversation("chat-9");
  expect(chat.getConversation().answers).toBe(0);
  release();
  await asked;

  expect(shown()).toEqual([["old one", "old"]]);
  expect(chat.getConversation()).toMatchObject({ sessionId: "chat-9", answers: 1 });
});

test("deleting a conversation clears the page only when it is the open one", async () => {
  api.old = { a: ["a"], b: ["b"] };
  await chat.openConversation("a");
  await chat.deleteConversation("b");

  expect(shown()).toEqual([["a", "old"]]);

  await chat.deleteConversation("a");

  expect(api.old).toEqual({});
  expect(shown()).toEqual([]);

  await chat.ask("next");

  expect(api.questions).toEqual([{ message: "next", session_id: null }]);
});

test("one that is already gone counts as deleted, a failure doesn't", async () => {
  api.old = { a: ["a"] };
  await chat.openConversation("a");
  api.deleteStatus = 503;

  await expect(chat.deleteConversation("a")).rejects.toMatchObject({ status: 503 });
  expect(shown()).toEqual([["a", "old"]]);

  api.deleteStatus = 204;
  api.old = {};
  await chat.deleteConversation("a");

  expect(shown()).toEqual([]);
});

test("a question that still runs in a deleted conversation doesn't come back", async () => {
  api.old = { a: ["a"] };
  await chat.openConversation("a");
  let release = () => {};
  api.hold = new Promise((resolve) => (release = resolve));
  const asked = chat.ask("slow");
  await vi.waitFor(() => expect(api.questions).toHaveLength(1));
  await chat.deleteConversation("a");
  release();
  await asked;

  expect(chat.getConversation()).toMatchObject({ sessionId: null, turns: [] });
});

test("only the last of two clicks counts, and not after a new question", async () => {
  api.old = { a: ["a"], b: ["b"] };
  await Promise.all([chat.openConversation("a"), chat.openConversation("b")]);

  expect(shown()).toEqual([["b", "old"]]);

  await Promise.all([chat.openConversation("a"), chat.ask("next")]);

  expect(shown()).toEqual([
    ["b", "old"],
    ["next", "Answer to: next"],
  ]);
});

test("nothing that runs for one person is sent or shown for the next", async () => {
  api.old = { "chat-9": ["my salary is 10"] };
  let release = () => {};
  api.hold = new Promise((resolve) => (release = resolve));
  const opened = chat.openConversation("chat-9");
  await login.logOut();
  chat.forgetConversation();
  await login.logIn("binh", "right");
  release();
  await opened;

  expect(shown()).toEqual([]);

  const stopped = vi.fn();
  vi.stubGlobal("fetch", (input: string | Request, init?: RequestInit) => {
    if (typeof input !== "string") input.signal.addEventListener("abort", stopped);
    return api.fetch(input, init);
  });
  api.hold = new Promise((resolve) => (release = resolve));
  const asked = chat.ask("slow");
  await vi.waitFor(() => expect(api.questions).toHaveLength(1));
  chat.startNewConversation();

  expect(stopped).not.toHaveBeenCalled();

  chat.forgetConversation();

  expect(stopped).toHaveBeenCalled();
  release();
  await asked;
});

test("logging out clears the chat, also for the same person", async () => {
  await chat.ask("one");
  await login.logOut();
  chat.forgetConversation();

  expect(chat.getConversation().user).toBeNull();

  await login.logIn("an", "right");

  expect(shown()).toEqual([]);
});
