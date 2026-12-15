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
  /** The JSON the API sent, for the few errors that carry more than a message (the consent page's `return_url`). */
  readonly body?: Record<string, unknown>;

  constructor(
    status: number,
    message: string,
    code?: string,
    fields: Record<string, string> = {},
    body?: Record<string, unknown>,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields;
    this.body = body;
  }
}

function describe(error: unknown, status: number): ApiError {
  if (error && typeof error === "object") {
    const body = error as Record<string, unknown>;
    // Domain errors and permission errors: { detail, code? }
    if (typeof body.detail === "string") {
      return new ApiError(
        status,
        body.detail,
        typeof body.code === "string" ? body.code : undefined,
        {},
        body,
      );
    }
    // Validation errors: { field: ["message", ...], non_field_errors: [...] }
    const fields: Record<string, string> = {};
    for (const [key, value] of Object.entries(body)) {
      const text = Array.isArray(value)
        ? value.filter((item) => typeof item === "string").join(" ")
        : typeof value === "string"
          ? value
          : "";
      if (text) fields[key] = text;
    }
    // A field that holds problems of its own, such as one per row of a list (`{ users: { "1": { email: [...] } } }`),
    // has no single message. Its caller reads it from `body`, which is kept only for such errors.
    const nested = Object.values(body).some(
      (value) => value !== null && typeof value === "object" && !isMessages(value),
    );
    if (Object.keys(fields).length > 0 || nested) {
      const summary =
        Object.keys(fields).length > 0
          ? Object.entries(fields)
              .map(([key, text]) => (key === "non_field_errors" ? text : `${label(key)}: ${text}`))
              .join(" ")
          : "Some of the details need fixing.";
      return new ApiError(status, summary, undefined, fields, nested ? body : undefined);
    }
  }
  if (status === 403) return new ApiError(status, "You do not have permission to do that.");
  if (status === 404) return new ApiError(status, "That could not be found.");
  // The web server refuses an oversized upload before the API sees it, with a page rather than JSON.
  if (status === 413) return new ApiError(status, "That file is too big to upload.");
  if (status >= 500) return new ApiError(status, "Something went wrong on the server. Please try again.");
  return new ApiError(status, "The request could not be completed.");
}

/** A list of plain messages, which is how a single field's problems arrive. */
function isMessages(value: unknown): boolean {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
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

/** How much of an upload has gone: bytes sent so far, and the size of the whole request body. */
export interface UploadProgress {
  loaded: number;
  total: number;
}

export interface PostFormOptions {
  /** Called as the body is sent, a few times a second at most. Not called if the size is not known. */
  onProgress?: (progress: UploadProgress) => void;
}

const UNREACHABLE = "Could not reach the server. Check your connection and try again.";

/** The parsed JSON of a reply, or `undefined` when it is not JSON (a web server's error page, say). */
function parseJson(text: string): { value: unknown } | undefined {
  try {
    return { value: JSON.parse(text) as unknown };
  } catch {
    return undefined;
  }
}

/**
 * POST a `FormData` body (a file upload) and return the JSON reply, or throw an `ApiError`. The typed
 * client above sends JSON only, and `fetch` cannot report how much of an upload has gone, so uploads use
 * `XMLHttpRequest`, whose `upload.onprogress` can (`onProgress`). Everything else is as it was with
 * `fetch`: the same CSRF header, the same 401 handling and the same `ApiError`s (a refusal from the API,
 * or a web server's `413` page). Do not set `Content-Type`: the browser adds it, with the multipart
 * boundary. Cookies go with it for the same origin only (the request's default, as `fetch`'s
 * `credentials: "same-origin"`), so `withCredentials` is left alone.
 */
export function postForm<T>(url: string, body: FormData, options: PostFormOptions = {}): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", url);
    request.setRequestHeader("Accept", "application/json");
    request.setRequestHeader("X-CSRFToken", csrfToken());
    request.responseType = "text";

    const { onProgress } = options;
    if (onProgress) {
      request.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress({ loaded: event.loaded, total: event.total });
      };
    }

    const unreachable = () => reject(new ApiError(0, UNREACHABLE));
    request.onerror = unreachable;
    request.ontimeout = unreachable;
    request.onabort = unreachable;
    request.onload = () => {
      const { status } = request;
      if (status === 0) return unreachable();
      if (status === 401) window.dispatchEvent(new Event(UNAUTHORISED_EVENT));
      const reply = parseJson(request.responseText);
      if (status < 200 || status > 299) return reject(describe(reply?.value, status));
      if (!reply) return reject(new ApiError(status, "The reply from the server could not be read."));
      resolve(reply.value as T);
    };

    request.send(body);
  });
}

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}
