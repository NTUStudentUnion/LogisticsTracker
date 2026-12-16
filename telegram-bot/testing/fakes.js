// Fakes for the tests: a fake `sdk`, builders for Telegram updates, and a console recorder. Not a test file
// itself (that is why it is not under test/: `node --test` would run it).

export const GATEWAY_URL = 'https://tracker.example.org/api/telegram/gateway';
export const SECRET = 'S3cretS3cretS3cretS3cretS3cretS3cret-do-not-log';
export const GOOD_CONFIG = { url: GATEWAY_URL, secret: SECRET };

// What the real SDK throws when the Bot API says { ok: false }.
export class FakeBotApiError extends Error {
  constructor(code = 400, description = 'Bad Request: something') {
    super(description);
    this.name = 'BotApiError';
    this.code = code;
    this.description = description;
    this.method = 'sendMessage';
    this.parameters = {};
  }
}

// A fake of { fetch, api, kv, cache, BotApiError } that records everything it is asked to do.
//
//   sdk.respond(status, body)  what the next fetches answer (default: 200 with no actions)
//   sdk.fetchFails(error)      make fetch reject
//   sdk.failApi(method, err)   make that Bot API method throw (every time)
//   sdk.fetchCalls             [{ url, options }]
//   sdk.apiCalls               [{ method, params }]  (every Bot API call, whatever its name)
//   sdk.cacheCalls             [{ op, key, args }]
//   sdk.kvData / sdk.cacheData Maps
// `makeSdk({ config: undefined })` is a bot that was never configured (a default would hide that).
export function makeSdk(options = {}) {
  const config = 'config' in options ? options.config : GOOD_CONFIG;
  const sdk = {
    fetchCalls: [],
    apiCalls: [],
    cacheCalls: [],
    kvData: new Map(),
    cacheData: new Map(),
    BotApiError: FakeBotApiError,
  };
  if (config !== undefined) sdk.kvData.set('gateway', config);

  let answer = { status: 200, body: { actions: [] } };
  let fetchError = null;
  const apiFailures = new Map();

  sdk.respond = (status, body = { actions: [] }) => {
    answer = { status, body };
  };
  sdk.fetchFails = (error) => {
    fetchError = error;
  };
  sdk.failApi = (method, error) => apiFailures.set(method, error);
  sdk.failCache = (op, error) => apiFailures.set('cache.' + op, error);
  sdk.failKv = (error) => apiFailures.set('kv.get', error);

  sdk.fetch = async (url, options) => {
    sdk.fetchCalls.push({ url, options });
    if (fetchError) throw fetchError;
    const { status, body } = answer;
    return {
      status,
      ok: status >= 200 && status < 300,
      json: async () => {
        if (body instanceof Error) throw body;
        return structuredClone(body);
      },
    };
  };

  // Like the real one, any method name works.
  sdk.api = new Proxy(
    {},
    {
      get: (_target, method) => async (params) => {
        sdk.apiCalls.push({ method, params });
        if (apiFailures.has(method)) throw apiFailures.get(method);
        return true;
      },
    },
  );

  sdk.kv = {
    get: async (key) => {
      if (apiFailures.has('kv.get')) throw apiFailures.get('kv.get');
      return sdk.kvData.has(key) ? structuredClone(sdk.kvData.get(key)) : null;
    },
    set: async (key, value) => {
      sdk.kvData.set(key, structuredClone(value));
      return true;
    },
  };

  // Counters and notices never expire here: tests that want a new window start from a new sdk.
  sdk.cache = {
    incr: async (key, delta = 1, options = {}) => {
      sdk.cacheCalls.push({ op: 'incr', key, args: [delta, options] });
      if (apiFailures.has('cache.incr')) throw apiFailures.get('cache.incr');
      const next = (sdk.cacheData.get(key) ?? 0) + delta;
      sdk.cacheData.set(key, next);
      return next;
    },
    add: async (key, value, options = {}) => {
      sdk.cacheCalls.push({ op: 'add', key, args: [value, options] });
      if (apiFailures.has('cache.add')) throw apiFailures.get('cache.add');
      if (sdk.cacheData.has(key)) return false;
      sdk.cacheData.set(key, value);
      return true;
    },
  };

  return sdk;
}

// ---- Telegram updates, as Telegram sends them: with far more than the relay may pass on ----------------

export const USER = {
  id: 4242,
  is_bot: false,
  first_name: 'Alex',
  last_name: 'Tan',
  username: 'alex_t',
  language_code: 'en',
  is_premium: true,
};

export const PRIVATE_CHAT = {
  id: 4242,
  type: 'private',
  first_name: 'Alex',
  last_name: 'Tan',
  username: 'alex_t',
};

export const TEXT = 'I need the big trestle tables for Saturday, my phone is 91234567';

export function messageUpdate({ update_id = 1001, message = {} } = {}) {
  return {
    update_id,
    message: {
      message_id: 77,
      date: 1_765_000_000,
      text: TEXT,
      from: { ...USER },
      chat: { ...PRIVATE_CHAT },
      entities: [{ type: 'bot_command', offset: 0, length: 5 }],
      reply_to_message: { message_id: 70, text: 'earlier' },
      ...message,
    },
  };
}

export function callbackUpdate({ update_id = 1002, callback_query = {} } = {}) {
  return {
    update_id,
    callback_query: {
      id: '8472910384710293',
      chat_instance: '-1234567890',
      data: 'confirm:abc123',
      from: { ...USER },
      message: {
        message_id: 91,
        date: 1_765_000_100,
        text: 'Confirm this request?',
        chat: { ...PRIVATE_CHAT },
        from: { id: 999, is_bot: true, first_name: 'Logistics Tracker' },
      },
      ...callback_query,
    },
  };
}

export function memberUpdate({ update_id = 1003, my_chat_member = {} } = {}) {
  return {
    update_id,
    my_chat_member: {
      from: { ...USER },
      chat: { ...PRIVATE_CHAT },
      date: 1_765_000_200,
      old_chat_member: { user: { id: 999, is_bot: true }, status: 'member' },
      new_chat_member: { user: { id: 999, is_bot: true }, status: 'kicked', until_date: 0 },
      ...my_chat_member,
    },
  };
}

// ---- The console -----------------------------------------------------------------------------------

// Replaces every console method for the length of the test and returns a function that gives all that was
// written, as one string (to assert that a secret or a message's text never got there).
export function recordConsole(t) {
  const written = [];
  for (const level of ['log', 'info', 'warn', 'error', 'debug', 'trace']) {
    t.mock.method(console, level, (...args) => {
      written.push(args.map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' '));
    });
  }
  return () => written.join('\n');
}
