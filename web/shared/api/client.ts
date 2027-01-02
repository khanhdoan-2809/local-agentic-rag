import createClient, { type Client } from "openapi-fetch";

import { fetchLoggedIn } from "./login";

/** The one error format of both APIs: `Problem` in docs/openapi.json. */
interface Problem {
  detail: string;
  code: string;
  request_id: string | null;
  errors: { field: string; message: string }[] | null;
}

export const createApi = <Paths extends object>(): Client<Paths> =>
  createClient<Paths>({ fetch: fetchLoggedIn });

/** A refused or failed call. `requestId` finds it in the API's logs. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  readonly requestId: string | undefined;
  readonly fields: { field: string; message: string }[];
  /** Seconds. */
  readonly retryAfter: number | undefined;

  constructor(status: number, problem: Partial<Problem>, retryAfter?: number) {
    super(problem.detail ?? `The server answered with an error (${status}).`);
    this.status = status;
    this.code = problem.code;
    this.requestId = problem.request_id ?? undefined;
    this.fields = problem.errors ?? [];
    this.retryAfter = retryAfter;
  }
}

function toError(response: Response, body: unknown): ApiError {
  const isProblem = typeof body === "object" && body !== null;
  const retryAfter = Number(response.headers.get("Retry-After")) || undefined;
  return new ApiError(response.status, isProblem ? body : {}, retryAfter);
}

/** The body of a good answer. Anything else is thrown as an ApiError. */
export async function read<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;

  if (!response.ok) throw toError(response, error);

  return data as T;
}

/** For the calls in login.ts, which return only a refusal. */
export async function done(call: Promise<Response | null>): Promise<void> {
  const refusal = await call;

  if (refusal) throw toError(refusal, await refusal.json().catch(() => null));
}
