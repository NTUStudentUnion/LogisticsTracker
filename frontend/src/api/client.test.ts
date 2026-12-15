import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, UNAUTHORISED_EVENT, call, postForm } from "./client";

/**
 * A stand-in for the browser's `XMLHttpRequest` (the tests run in Node, which has none) that records
 * what `postForm` does to it and lets a test play the reply. `last` is the request just made.
 */
class FakeXhr {
  static last: FakeXhr;
  method = "";
  url = "";
  headers: Record<string, string> = {};
  responseType = "";
  withCredentials = false;
  body: unknown;
  status = 0;
  responseText = "";
  upload: { onprogress: ((event: unknown) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;

  constructor() {
    FakeXhr.last = this;
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }
  send(body: unknown) {
    this.body = body;
  }

  /** Play the server's reply. */
  reply(status: number, text: string) {
    this.status = status;
    this.responseText = text;
    this.onload?.();
  }
  progress(loaded: number, total: number, lengthComputable = true) {
    this.upload.onprogress?.({ loaded, total, lengthComputable });
  }
}

const dispatched: string[] = [];

beforeEach(() => {
  dispatched.length = 0;
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
  vi.stubGlobal("document", { cookie: "theme=dark; csrftoken=tok%2Fen%20x; other=1" });
  vi.stubGlobal("window", { dispatchEvent: (event: Event) => dispatched.push(event.type) });
});
afterEach(() => vi.unstubAllGlobals());

const form = () => {
  const body = new FormData();
  body.append("file", new Blob(["x"]), "a.jpg");
  return body;
};

/** What `postForm` throws, as an `ApiError`. */
async function failure(reply: () => void): Promise<ApiError> {
  const promise = postForm("/api/v1/items/1/images/", form());
  reply();
  const error = await promise.then(
    () => undefined,
    (caught: unknown) => caught,
  );
  expect(error).toBeInstanceOf(ApiError);
  return error as ApiError;
}

describe("postForm: the request", () => {
  it("POSTs the form to the address with the CSRF token and a JSON Accept, and no Content-Type", () => {
    const body = form();
    void postForm("/api/v1/items/7/images/", body);
    const request = FakeXhr.last;
    expect(request.method).toBe("POST");
    expect(request.url).toBe("/api/v1/items/7/images/");
    expect(request.body).toBe(body);
    // The token is read from the cookie and decoded; the browser adds the multipart Content-Type itself.
    expect(request.headers).toEqual({ Accept: "application/json", "X-CSRFToken": "tok/en x" });
    expect(Object.keys(request.headers).map((name) => name.toLowerCase())).not.toContain("content-type");
  });

  it("sends an empty token, not a crash, when there is no cookie", () => {
    vi.stubGlobal("document", { cookie: "" });
    void postForm("/x", form());
    expect(FakeXhr.last.headers["X-CSRFToken"]).toBe("");
  });

  it("keeps cookies to the same origin, as fetch's same-origin did (withCredentials stays off)", () => {
    void postForm("/x", form());
    expect(FakeXhr.last.withCredentials).toBe(false);
  });

  it("reads the reply as text, so a web server's error page is not mistaken for JSON", () => {
    void postForm("/x", form());
    expect(FakeXhr.last.responseType).toBe("text");
  });
});

describe("postForm: a successful reply", () => {
  it("resolves with the parsed JSON", async () => {
    const promise = postForm<{ id: number }>("/x", form());
    FakeXhr.last.reply(201, '{"id": 12}');
    await expect(promise).resolves.toEqual({ id: 12 });
    expect(dispatched).toEqual([]);
  });

  it("is an ApiError, not a crash, when a 2xx reply is not JSON", async () => {
    const error = await failure(() => FakeXhr.last.reply(200, "<html>"));
    expect(error.status).toBe(200);
    expect(error.message).toBe("The reply from the server could not be read.");
  });
});

describe("postForm: progress", () => {
  it("reports the bytes sent so far and the size of the whole body", () => {
    const seen: [number, number][] = [];
    void postForm("/x", form(), { onProgress: ({ loaded, total }) => seen.push([loaded, total]) });
    FakeXhr.last.progress(0, 1000);
    FakeXhr.last.progress(400, 1000);
    FakeXhr.last.progress(1000, 1000);
    expect(seen).toEqual([
      [0, 1000],
      [400, 1000],
      [1000, 1000],
    ]);
  });

  it("says nothing when the browser cannot tell how big the body is", () => {
    const onProgress = vi.fn();
    void postForm("/x", form(), { onProgress });
    FakeXhr.last.progress(400, 0, false);
    expect(onProgress).not.toHaveBeenCalled();
  });

  it("needs no listener: a caller that does not ask for progress gets none and no error", async () => {
    const promise = postForm("/x", form());
    expect(FakeXhr.last.upload.onprogress).toBeNull();
    FakeXhr.last.reply(201, "{}");
    await expect(promise).resolves.toEqual({});
  });
});

describe("postForm: errors keep the shapes fetch gave them", () => {
  it("a domain error carries its message and code", async () => {
    const error = await failure(() =>
      FakeXhr.last.reply(409, '{"detail": "Folding table already has 8 photos.", "code": "image_limit"}'),
    );
    expect(error.status).toBe(409);
    expect(error.message).toBe("Folding table already has 8 photos.");
    expect(error.code).toBe("image_limit");
    expect(error.fields).toEqual({});
  });

  it("a validation error carries its field messages", async () => {
    const error = await failure(() => FakeXhr.last.reply(400, '{"file": ["No file was submitted."]}'));
    expect(error.status).toBe(400);
    expect(error.fields).toEqual({ file: "No file was submitted." });
    expect(error.message).toBe("File: No file was submitted.");
  });

  it("a 413 from the web server, which sends a page, says the file is too big", async () => {
    const error = await failure(() => FakeXhr.last.reply(413, "<html>Request Entity Too Large</html>"));
    expect(error.status).toBe(413);
    expect(error.message).toBe("That file is too big to upload.");
  });

  it("a 403 without a body says the person may not do it", async () => {
    const error = await failure(() => FakeXhr.last.reply(403, ""));
    expect(error.message).toBe("You do not have permission to do that.");
  });

  it("a server error says to try again", async () => {
    const error = await failure(() => FakeXhr.last.reply(502, "<html>Bad Gateway</html>"));
    expect(error.status).toBe(502);
    expect(error.message).toBe("Something went wrong on the server. Please try again.");
  });

  it("a 401 sends the person to sign in, and is still an ApiError", async () => {
    const error = await failure(() =>
      FakeXhr.last.reply(401, '{"detail": "Authentication credentials were not provided."}'),
    );
    expect(dispatched).toEqual([UNAUTHORISED_EVENT]);
    expect(error.status).toBe(401);
    expect(error.message).toBe("Authentication credentials were not provided.");
  });

  it.each(["onerror", "ontimeout", "onabort"] as const)(
    "a request that never got an answer (%s) is the could-not-reach-the-server error",
    async (event) => {
      const error = await failure(() => FakeXhr.last[event]?.());
      expect(error.status).toBe(0);
      expect(error.message).toBe("Could not reach the server. Check your connection and try again.");
      expect(dispatched).toEqual([]);
    },
  );

  it("a reply with status 0 is also could-not-reach-the-server", async () => {
    const error = await failure(() => FakeXhr.last.reply(0, ""));
    expect(error.status).toBe(0);
  });
});

describe("call", () => {
  /** What `call` throws for a request the API refused, as an `ApiError`. */
  const refused = async (error: unknown, status = 400): Promise<ApiError> => {
    try {
      await call(Promise.resolve({ error, response: new Response(null, { status }) }));
    } catch (caught) {
      expect(caught).toBeInstanceOf(ApiError);
      return caught as ApiError;
    }
    throw new Error("call should have thrown");
  };

  it("keeps the JSON of a domain error, for the few that carry more than a message", async () => {
    const error = await refused({
      detail: "That link is out of date.",
      code: "bad_request",
      return_url: "https://claude.ai/callback?error=invalid_request",
    });
    expect(error.message).toBe("That link is out of date.");
    expect(error.code).toBe("bad_request");
    expect(error.body?.return_url).toBe("https://claude.ai/callback?error=invalid_request");
  });

  it("has no body for a validation error, which keeps its fields instead", async () => {
    const error = await refused({ name: ["This field is required."] });
    expect(error.body).toBeUndefined();
    expect(error.fields.name).toBe("This field is required.");
  });

  it("keeps the body of an error that nests problems, such as one per row of a list", async () => {
    const body = { users: { "1": { email: ["This email has already been registered."] } } };
    const error = await refused(body);
    expect(error.message).toBe("Some of the details need fixing.");
    expect(error.body).toEqual(body);
    expect(error.fields).toEqual({});
  });

  it("still gives the messages of the flat fields beside nested ones", async () => {
    const error = await refused({
      send_invitations: ["Must be a valid boolean."],
      users: [{ email: ["Enter a valid email address."] }],
    });
    expect(error.message).toBe("Send invitations: Must be a valid boolean.");
    expect(error.fields).toEqual({ send_invitations: "Must be a valid boolean." });
    expect(error.body?.users).toEqual([{ email: ["Enter a valid email address."] }]);
  });

  it("returns the data when the request worked", async () => {
    await expect(call(Promise.resolve({ data: { ok: 1 }, response: new Response("{}") }))).resolves.toEqual({
      ok: 1,
    });
  });
});
