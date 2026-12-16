// The whole bot: forward a private-chat update to the site's gateway, then run the few reply actions the
// site sends back. It holds no rules, no user data and no secret of its own (the gateway settings are read
// from `kv`, see config.js).
//
// There is no import of 'sdk' here. The handlers pass the SDK in (`relay(sdk, update)`, see sdk.js) so that
// Node can run this file against fakes. What is used: sdk.fetch, sdk.api, sdk.kv, sdk.cache and
// sdk.BotApiError.
//
// Nothing in here may throw out of `relay`, and nothing may log a message's text, the secret or the
// Authorization header: `console.error` gets short codes and status numbers only.

import { GATEWAY_KEY, gatewayProblem } from './config.js';

export const FLOOD_LIMIT = 40; // updates a person may send in FLOOD_WINDOW seconds
export const FLOOD_WINDOW = 60;
export const NOTICE_WINDOW = 60; // seconds between two notices to the same chat
export const MAX_ACTIONS = 5;
export const MAX_TEXT = 4096; // Telegram's own limit for a message
export const MAX_DATA = 64; // ... and for a button's data

export const OFF_TEXT = 'The Logistics Tracker bot is switched off at the moment.';
export const ERROR_TEXT = 'Sorry, something went wrong. Please try again in a moment.';

// The only Bot API methods the site may ask for. The first two act on a chat, the third on a button press.
// There is no deleteMessage: the site never needs it, and a relay that can delete messages is one more
// thing a taken-over site could do.
const CHAT_METHODS = new Set(['sendMessage', 'editMessageText']);
const METHODS = new Set([...CHAT_METHODS, 'answerCallbackQuery']);

// ... and the only parameters of each. Anything else (a web_app or login_url button, reply_to_message_id,
// entities, protect_content, a second chat) is refused with the whole action.
const SEND_KEYS = ['chat_id', 'text', 'parse_mode', 'reply_markup', 'link_preview_options'];
const PARAM_KEYS = {
  sendMessage: new Set(SEND_KEYS),
  editMessageText: new Set([...SEND_KEYS, 'message_id']),
  answerCallbackQuery: new Set(['callback_query_id', 'text', 'show_alert']),
};
const MAX_BUTTON_ROWS = 20;
const MAX_BUTTONS_PER_ROW = 8;

// ---- Reading an update -------------------------------------------------------------------------------

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function isId(value) {
  return Number.isSafeInteger(value) && value > 0;
}

function isPrivate(chat) {
  return isRecord(chat) && chat.type === 'private' && isId(chat.id);
}

// The sender, cut down to what the site may see: the id and, when there is one, the username. Null for
// anything that is not a person.
function person(from) {
  if (!isRecord(from) || from.is_bot || !isId(from.id)) return null;
  const sender = { id: from.id };
  if (typeof from.username === 'string' && from.username !== '') sender.username = from.username.slice(0, 64);
  return sender;
}

function fromMessage(updateId, message) {
  const sender = person(message.from);
  if (!sender || !isPrivate(message.chat)) return null;
  if (typeof message.text !== 'string' || !isId(message.message_id)) return null;
  if (!Number.isSafeInteger(message.date) || message.date < 0) return null;
  return {
    kind: 'message',
    chatId: message.chat.id,
    userId: sender.id,
    callbackQueryId: null,
    body: {
      update_id: updateId,
      message: {
        message_id: message.message_id,
        date: message.date,
        text: message.text.slice(0, MAX_TEXT),
        from: sender,
        chat: { id: message.chat.id, type: 'private' },
      },
    },
  };
}

function fromCallbackQuery(updateId, query) {
  const sender = person(query.from);
  const message = query.message;
  if (!sender || !isRecord(message) || !isPrivate(message.chat) || !isId(message.message_id)) return null;
  if (typeof query.id !== 'string' || query.id === '') return null;
  if (typeof query.data !== 'string' || query.data === '') return null;
  return {
    kind: 'callback_query',
    chatId: message.chat.id,
    userId: sender.id,
    callbackQueryId: query.id,
    body: {
      update_id: updateId,
      callback_query: {
        id: query.id,
        data: query.data.slice(0, MAX_DATA),
        from: sender,
        message: { message_id: message.message_id, chat: { id: message.chat.id, type: 'private' } },
      },
    },
  };
}

// my_chat_member: the person blocked or unblocked the bot. The site only needs to know who and what.
function fromMyChatMember(updateId, change) {
  const sender = person(change.from);
  if (!sender || !isPrivate(change.chat)) return null;
  const member = change.new_chat_member;
  if (!isRecord(member) || typeof member.status !== 'string') return null;
  return {
    kind: 'my_chat_member',
    chatId: change.chat.id,
    userId: sender.id,
    callbackQueryId: null,
    body: {
      update_id: updateId,
      my_chat_member: {
        from: { id: sender.id },
        chat: { id: change.chat.id, type: 'private' },
        new_chat_member: { status: member.status.slice(0, 32) },
      },
    },
  };
}

// What to forward for `update`, or null when it is to be ignored silently (not a private chat, a bot, not
// text, an update type the site does not take, anything malformed). Otherwise:
//   { kind, chatId, userId, callbackQueryId, body }
// where `body` is the minimised Update that is sent to the site: only the fields of the gateway contract,
// never a name or anything else Telegram added.
export function minimise(update) {
  if (!isRecord(update) || !isId(update.update_id)) return null;
  if (isRecord(update.message)) return fromMessage(update.update_id, update.message);
  if (isRecord(update.callback_query)) return fromCallbackQuery(update.update_id, update.callback_query);
  if (isRecord(update.my_chat_member)) return fromMyChatMember(update.update_id, update.my_chat_member);
  return null;
}

// ---- Checking what the site asks for -----------------------------------------------------------------

// https://host[:port] of the gateway address: the one place a link button may lead to, because the site's
// own pages are the only thing a button needs to open. Empty when the address does not look like one.
export function originOf(url) {
  const match = typeof url === 'string' ? /^(https:\/\/[^/?#]+)/.exec(url) : null;
  return match ? match[1] : '';
}

// A button is its text and exactly one of callback_data (a request back to the site) or url (a page of
// the site itself). A web_app, a login_url, a switch_inline_query, a link to anywhere else is not one.
function validButton(button, origin) {
  if (!isRecord(button) || typeof button.text !== 'string' || Object.keys(button).length !== 2) return false;
  if (typeof button.callback_data === 'string') return button.callback_data.length <= MAX_DATA;
  if (typeof button.url === 'string') {
    return origin !== '' && (button.url === origin || button.url.startsWith(origin + '/'));
  }
  return false;
}

function validMarkup(markup, origin) {
  if (markup === undefined) return true;
  if (!isRecord(markup) || Object.keys(markup).some((key) => key !== 'inline_keyboard')) return false;
  const rows = markup.inline_keyboard;
  return (
    Array.isArray(rows) &&
    rows.length <= MAX_BUTTON_ROWS &&
    rows.every(
      (row) => Array.isArray(row) && row.length <= MAX_BUTTONS_PER_ROW && row.every((b) => validButton(b, origin)),
    )
  );
}

// The parameters of one action: only the keys of its method, each of the right kind.
function validParams(method, params, origin) {
  if (Object.keys(params).some((key) => !PARAM_KEYS[method].has(key))) return false;
  if ('text' in params && typeof params.text !== 'string') return false;
  if (method === 'answerCallbackQuery') return !('show_alert' in params) || typeof params.show_alert === 'boolean';
  if ('parse_mode' in params && params.parse_mode !== 'HTML') return false;
  if (method === 'editMessageText' && !isId(params.message_id)) return false;
  if (typeof params.text !== 'string') return false; // a message says something
  if ('link_preview_options' in params) {
    const options = params.link_preview_options;
    if (!isRecord(options) || Object.keys(options).some((key) => key !== 'is_disabled')) return false;
    if ('is_disabled' in options && typeof options.is_disabled !== 'boolean') return false;
  }
  return validMarkup(params.reply_markup, origin);
}

// The actions that may run, and how many were refused. Everything the site sent is checked again here, so
// that a site that was taken over (or a bug in it) can still only talk to the person who just wrote:
//   - at most MAX_ACTIONS actions, whatever else they are;
//   - only the three whitelisted methods, with `params` a plain object holding only that method's keys;
//   - sendMessage and editMessageText must name this very chat (chat_id), and no inline message; their
//     buttons are callback buttons or links to the site's own address, nothing else;
//   - answerCallbackQuery must answer this very button press.
export function validateActions(actions, { chatId, callbackQueryId, origin = '' }) {
  if (!Array.isArray(actions)) return { safe: [], dropped: 0 };
  const safe = [];
  for (const action of actions.slice(0, MAX_ACTIONS)) {
    if (!isRecord(action) || typeof action.method !== 'string' || !METHODS.has(action.method)) continue;
    const { method, params } = action;
    if (!isRecord(params) || !validParams(method, params, origin)) continue;
    if (method === 'answerCallbackQuery') {
      if (callbackQueryId === null || params.callback_query_id !== callbackQueryId) continue;
    } else if (CHAT_METHODS.has(method)) {
      if (params.chat_id !== chatId || 'inline_message_id' in params) continue;
    } else {
      continue; // not reachable while METHODS and the two branches agree; a new method must be given a rule
    }
    safe.push({ method, params });
  }
  return { safe, dropped: actions.length - safe.length };
}

// ---- Talking to Telegram and to the site -------------------------------------------------------------

// A short, safe description of a failure for the log: its class and a code, never its message (which can
// carry text, addresses or worse).
function describe(sdk, error) {
  if (typeof sdk.BotApiError === 'function' && error instanceof sdk.BotApiError) {
    return 'BotApiError ' + (Number.isInteger(error.code) ? error.code : '?');
  }
  const name = isRecord(error) && typeof error.name === 'string' ? error.name : '';
  return /^[A-Za-z]{1,40}$/.test(name) ? name : 'error';
}

async function runActions(sdk, actions) {
  for (const { method, params } of actions) {
    try {
      await sdk.api[method](params);
    } catch (error) {
      console.error('relay: action failed', method, describe(sdk, error)); // and carry on with the rest
    }
  }
}

// Says `text` to the chat, but at most once a minute per chat and kind ('off' or 'error').
async function notify(sdk, kind, chatId, text) {
  try {
    if (!(await sdk.cache.add('notice:' + kind + ':' + chatId, 1, { ttl: NOTICE_WINDOW }))) return;
    await sdk.api.sendMessage({ chat_id: chatId, text });
  } catch (error) {
    console.error('relay: notice failed', kind, describe(sdk, error));
  }
}

// Flood control. Fails open: if the counter cannot be read the update goes through, because the site has
// its own limit (it answers 429) and a broken cache must not silence the bot for everyone.
async function withinFloodLimit(sdk, userId) {
  try {
    const count = await sdk.cache.incr('flood:' + userId, 1, { ttl: FLOOD_WINDOW });
    return !(count > FLOOD_LIMIT);
  } catch (error) {
    console.error('relay: flood counter unavailable', describe(sdk, error));
    return true;
  }
}

async function readGateway(sdk) {
  const config = await sdk.kv.get(GATEWAY_KEY);
  if (gatewayProblem(config)) return null;
  return config;
}

// The site could not be used (5xx, no answer, an answer that is not the contract): a person who wrote is
// told so, but only for a message: a button press or a block gets no extra chatter.
async function failed(sdk, found) {
  if (found.kind === 'message') await notify(sdk, 'error', found.chatId, ERROR_TEXT);
}

async function forward(sdk, found) {
  if (!(await withinFloodLimit(sdk, found.userId))) return;

  const config = await readGateway(sdk);
  if (!config) {
    console.error('relay: gateway is not configured');
    return;
  }

  let response;
  try {
    response = await sdk.fetch(config.url, {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + config.secret, 'Content-Type': 'application/json' },
      body: JSON.stringify(found.body),
    });
  } catch (error) {
    console.error('relay: gateway unreachable', describe(sdk, error));
    await failed(sdk, found);
    return;
  }

  const status = response && response.status;
  if (status === 404) {
    // The bot is switched off on the site. A person who is waiting for an answer is told; a block is not.
    console.error('relay: gateway status 404');
    if (found.kind !== 'my_chat_member') await notify(sdk, 'off', found.chatId, OFF_TEXT);
    return;
  }
  if (typeof status === 'number' && status >= 500 && status < 600) {
    console.error('relay: gateway status', status);
    await failed(sdk, found);
    return;
  }
  if (status !== 200) {
    // 401 (wrong secret), 411 (the site was sent neither a Content-Length nor a chunked body), 413, 429
    // and anything unexpected: silence, so that nobody is told about a setting only an operator can fix
    // and a flood is not answered with more traffic. The status in the log is what says which it was.
    console.error('relay: gateway status', typeof status === 'number' ? status : '?');
    return;
  }

  let answer;
  try {
    answer = await response.json();
  } catch (error) {
    console.error('relay: gateway answer unreadable', describe(sdk, error));
    await failed(sdk, found);
    return;
  }
  if (!isRecord(answer) || !Array.isArray(answer.actions)) {
    console.error('relay: gateway answer is not the contract');
    await failed(sdk, found);
    return;
  }

  const { safe, dropped } = validateActions(answer.actions, { ...found, origin: originOf(config.url) });
  if (dropped > 0) console.error('relay: actions refused', dropped);
  await runActions(sdk, safe);
}

// The entry point of every handler. `sdk` is { fetch, api, kv, cache, BotApiError }; `update` is the raw
// Telegram Update. Never throws: a failure is logged as a short code and the update is let go (the site
// de-duplicates by update_id, but a handler that throws might be retried for all we know).
export async function relay(sdk, update) {
  try {
    const found = minimise(update);
    if (found) await forward(sdk, found);
  } catch (error) {
    console.error('relay: unexpected failure', describe(sdk, error));
  }
}
