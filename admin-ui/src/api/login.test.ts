import { beforeEach, expect, test, vi } from "vitest";

const BASE = "/api/v1/auth/browser";

/** An API that knows one access token and one refresh token at a time, as the real one. */
class FakeApi {
  calls: string[] = [];
  valid = 0;
  cookie = 0;
  refreshStatus = 200;
  ended = false;
  user = "an";

  token(): string {
    return `h.${btoa(JSON.stringify({ sub: this.user, n: this.valid }))}.s`;
  }

  fetch = async (input: string | Request): Promise<Response> => {
    const path = typeof input === "string" ? input : new URL(input.url).pathname;
    this.calls.push(path);
    await new Promise((resolve) => setTimeout(resolve, 1));

    if (path === `${BASE}/login`) return this.newPair();
    if (path === `${BASE}/logout`) return new Response(null, { status: 204 });

    if (path === `${BASE}/refresh`) {
      if (this.ended) return new Response("{}", { status: 401 });
      if (this.refreshStatus !== 200) return new Response("{}", { status: this.refreshStatus });
      return this.newPair();
    }

    const sent = (input as Request).headers.get("Authorization");
    return new Response("{}", { status: sent === `Bearer ${this.token()}` ? 200 : 401 });
  };

  newPair(): Response {
    this.valid += 1;
    return Response.json({ access_token: this.token(), expires_in: 900 });
  }
}

let api: FakeApi;
let login: typeof import("./login");
const reload = vi.fn();
const stored = new Map<string, string>();

function get(): Promise<Response> {
  return login.fetchLoggedIn(new Request("http://portal/api/v1/users/me"));
}

beforeEach(async () => {
  api = new FakeApi();
  reload.mockReset();
  vi.stubGlobal("fetch", api.fetch);
  vi.stubGlobal("location", { reload });
  stored.clear();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => stored.get(key) ?? null,
    setItem: (key: string, value: string) => stored.set(key, value),
    removeItem: (key: string) => stored.delete(key),
  });
  vi.resetModules();
  login = await import("./login");
});

test("a page that opens uses the cookie to log in", async () => {
  expect(login.loginStatus()).toBe("starting");
  expect(await login.refresh(null)).toBeNull();
  expect(login.loginStatus()).toBe("in");
  expect((await get()).status).toBe(200);
});

test("after a reload during a refresh, the next page waits for the new cookie", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "Date"] });

  try {
    stored.set("admin-portal-refreshing", String(Date.now() - 500));
    const refreshed = login.refresh(null);

    await vi.advanceTimersByTimeAsync(1400);
    expect(api.calls).toEqual([]);

    await vi.advanceTimersByTimeAsync(200);
    expect(await refreshed).toBeNull();
    expect(stored.size).toBe(0);
  } finally {
    vi.useRealTimers();
  }
});

test("without a login the page shows the form", async () => {
  api.ended = true;
  expect((await login.refresh(null))?.status).toBe(401);
  expect(login.loginStatus()).toBe("out");
});

test("an old access token is replaced once, for all calls that wait", async () => {
  await login.logIn("an@example.com", "right");
  api.valid += 1; // the token of this page is now an old one
  api.calls = [];

  const answers = await Promise.all([get(), get(), get()]);

  expect(answers.map((answer) => answer.status)).toEqual([200, 200, 200]);
  expect(api.calls.filter((path) => path === `${BASE}/refresh`)).toHaveLength(1);
});

test("a login that ended shows the form", async () => {
  await login.logIn("an@example.com", "right");
  const seen = vi.fn();
  login.onLoginChange(seen);
  api.valid += 1;
  api.ended = true;

  expect((await get()).status).toBe(401);
  expect(login.loginStatus()).toBe("out");
  expect(seen).toHaveBeenCalledOnce();
});

test("a server that is down does not end the login", async () => {
  await login.logIn("an@example.com", "right");
  api.valid += 1;
  api.refreshStatus = 503;

  expect((await get()).status).toBe(503);
  expect(login.loginStatus()).toBe("in");
});

test("another admin in another tab starts this page again", async () => {
  await login.logIn("an@example.com", "right");
  api.user = "binh";

  await get();

  expect(reload).toHaveBeenCalledOnce();
});

test("logging out ends it here too", async () => {
  await login.logIn("an@example.com", "right");
  expect(await login.logOut()).toBeNull();
  expect(login.loginStatus()).toBe("out");
});
