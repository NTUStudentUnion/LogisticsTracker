import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";

/** Fired when the API says the session is gone (401). The auth provider listens and sends the user to sign in. */
export const UNAUTHORISED_EVENT = "auth:unauthorised";

function csrfToken(): string {
  const match = document.cookie.split("; ").find((cookie) => cookie.startsWith("csrftoken="));
  return match ? decodeURIComponent(match.split("=")[1] ?? "") : "";
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

const middleware: Middleware = {
  onRequest({ request }) {
    // Django's session auth needs the CSRF token echoed back on every unsafe request.
    if (!SAFE_METHODS.has(request.method)) request.headers.set("X-CSRFToken", csrfToken());
    return request;
  },
  onResponse({ response }) {
    if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORISED_EVENT));
    return response;
  },
};

/** The typed client. Paths and bodies are checked against the backend's OpenAPI schema. */
export const api = createClient<paths>({ baseUrl: "", credentials: "same-origin" });
api.use(middleware);

/** An error from the API, with the message to show and any per-field messages. */
export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly fields: Record<string, string>;

  constructor(status: number, message: string, code?: string, fields: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

function describe(error: unknown, status: number): ApiError {
  if (error && typeof error === "object") {
    const body = error as Record<string, unknown>;
    // Domain errors and permission errors: { detail, code? }
    if (typeof body.detail === "string") {
      return new ApiError(status, body.detail, typeof body.code === "string" ? body.code : undefined);
    }
    // Validation errors: { field: ["message", ...], non_field_errors: [...] }
    const fields: Record<string, string> = {};
    for (const [key, value] of Object.entries(body)) {
      const text = Array.isArray(value)
        ? value.map(String).join(" ")
        : typeof value === "string"
          ? value
          : "";
      if (text) fields[key] = text;
    }
    if (Object.keys(fields).length > 0) {
      const summary = Object.entries(fields)
        .map(([key, text]) => (key === "non_field_errors" ? text : `${label(key)}: ${text}`))
        .join(" ");
      return new ApiError(status, summary, undefined, fields);
    }
  }
  if (status === 403) return new ApiError(status, "You do not have permission to do that.");
  if (status === 404) return new ApiError(status, "That could not be found.");
  // The web server refuses an oversized upload before the API sees it, with a page rather than JSON.
  if (status === 413) return new ApiError(status, "That file is too big to upload.");
  if (status >= 500) return new ApiError(status, "Something went wrong on the server. Please try again.");
  return new ApiError(status, "The request could not be completed.");
}

function label(key: string): string {
  const text = key.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Unwrap an openapi-fetch result: return the data, or throw an `ApiError`. */
export async function call<T>(
  request: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result;
  try {
    result = await request;
  } catch {
    throw new ApiError(0, "Could not reach the server. Check your connection and try again.");
  }
  if (result.error !== undefined || !result.response.ok) {
    throw describe(result.error, result.response.status);
  }
  return result.data as T;
}

/**
 * POST a `FormData` body (a file upload) and return the JSON reply, or throw an `ApiError`. The typed
 * client above sends JSON only, so uploads use `fetch` directly, with the same CSRF header and the same
 * 401 handling. Do not set `Content-Type`: the browser adds it, with the multipart boundary.
 */
export async function postForm<T>(url: string, body: FormData): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      body,
      credentials: "same-origin",
      headers: { Accept: "application/json", "X-CSRFToken": csrfToken() },
    });
  } catch {
    throw new ApiError(0, "Could not reach the server. Check your connection and try again.");
  }
  if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORISED_EVENT));
  if (!response.ok) {
    const error: unknown = await response.json().catch(() => undefined);
    throw describe(error, response.status);
  }
  return (await response.json()) as T;
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
