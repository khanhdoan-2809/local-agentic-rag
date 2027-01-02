/**
 * Who is logged in. The access token lives only in this module's memory. The
 * refresh token is in a cookie that scripts can't read, shared by all tabs.
 */

export type LoginStatus = "starting" | "in" | "out";

const BASE = "/api/v1/auth/browser";
const LOCK = "login";
const REFRESHING = "refreshing";
const LAST_WAIT_MS = 2000;

let accessToken: string | null = null;
let status: LoginStatus = "starting";
const listeners = new Set<() => void>();

export const loginStatus = () => status;

export function onLoginChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function set(token: string | null): void {
  accessToken = token;
  status = token ? "in" : "out";
  listeners.forEach((listener) => listener());
}

/** The ID of the user who is logged in. */
export const loggedInUser = () => accessToken && subject(accessToken);

/** The user ID in the token. The API checks the token; this only reads it. */
function subject(token: string): string {
  const payload = token.split(".")[1] ?? "";
  return JSON.parse(atob(payload.replaceAll("-", "+").replaceAll("_", "/"))).sub;
}

function post(path: string, body?: object): Promise<Response> {
  return fetch(`${BASE}/${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
    keepalive: true, // finish when the page closes, or the new cookie is lost
  });
}

/** One at a time, over all tabs. */
async function alone<T>(work: () => Promise<T>): Promise<T> {
  return await navigator.locks.request(LOCK, work);
}

/**
 * A page that is reloaded or closed during its refresh lets go of the lock, but
 * its request goes on. Give the new cookie time to arrive, or the old one is
 * sent a second time.
 */
async function refreshAfterTheLast(): Promise<Response> {
  const left = Number(localStorage.getItem(REFRESHING)) + LAST_WAIT_MS - Date.now();

  if (left > 0) await new Promise((resolve) => setTimeout(resolve, Math.min(left, LAST_WAIT_MS)));

  localStorage.setItem(REFRESHING, String(Date.now()));

  const response = await post("refresh");
  localStorage.removeItem(REFRESHING); // not when it fails: a reload also looks like that
  return response;
}

/**
 * Get a new access token, unless `used` was already replaced. Returns the
 * refusal, or null when there is a token.
 *
 * A refresh token works once: a second tab using it too would look like theft
 * and end the login.
 */
export function refresh(used: string | null): Promise<Response | null> {
  return alone(async () => {
    if (accessToken !== used) return null;

    const response = await refreshAfterTheLast();

    if (response.status === 401) set(null);
    if (!response.ok) return response;

    const { access_token: token } = await response.json();

    // Someone else logged in, in another tab. Start again as that person.
    if (used && subject(used) !== subject(token)) location.reload();

    set(token);
    return null;
  });
}

/** Returns the refusal, or null when logged in. */
export function logIn(email: string, password: string): Promise<Response | null> {
  return alone(async () => {
    const response = await post("login", { email, password });

    if (!response.ok) return response;

    set((await response.json()).access_token);
    return null;
  });
}

/** Returns the refusal, or null. Logged out means that the API ended the login. */
export function logOut(): Promise<Response | null> {
  return alone(async () => {
    const response = await post("logout");

    if (!response.ok) return response;

    set(null);
    return null;
  });
}

/** For every other call: sends the token, and refreshes it when the API refuses it. */
export async function fetchLoggedIn(request: Request): Promise<Response> {
  const again = request.clone();
  const token = accessToken;
  const response = await send(request, token);

  if (response.status !== 401 || token === null) return response;

  const refusal = await refresh(token);

  // Also null when this tab logged out in the meantime.
  return refusal ?? (accessToken ? send(again, accessToken) : response);
}

function send(request: Request, token: string | null): Promise<Response> {
  if (token) request.headers.set("Authorization", `Bearer ${token}`);
  return fetch(request);
}
