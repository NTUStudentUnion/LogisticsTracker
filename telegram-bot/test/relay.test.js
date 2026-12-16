import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  relay,
  minimise,
  validateActions,
  originOf,
  FLOOD_LIMIT,
  MAX_ACTIONS,
  OFF_TEXT,
  ERROR_TEXT,
} from '../tgcloud/lib/relay.js';
import {
  makeSdk,
  recordConsole,
  messageUpdate,
  callbackUpdate,
  memberUpdate,
  FakeBotApiError,
  GATEWAY_URL,
  SECRET,
  TEXT,
  USER,
  PRIVATE_CHAT,
} from '../testing/fakes.js';

const CHAT = PRIVATE_CHAT.id; // 4242
const CALLBACK_ID = callbackUpdate().callback_query.id;

const ORIGIN = 'https://tracker.example.org'; // the origin of GATEWAY_URL: where a link button may lead
// The public text Terraform stores in an empty secret (backend/config/settings.py reads it as "not set").
const PLACEHOLDER = 'placeholder-not-a-secret-add-the-real-value-with-gcloud-secrets-versions-add';

const say = (chat_id, text = 'hello') => ({ method: 'sendMessage', params: { chat_id, text } });

// One action of each method with the parameters the site really sends, and room to change them.
const send = (params = {}) => ({ method: 'sendMessage', params: { chat_id: CHAT, text: 'hello', ...params } });
const edit = (params = {}) => ({
  method: 'editMessageText',
  params: { chat_id: CHAT, message_id: 91, text: 'hello', ...params },
});
const answer = (params = {}) => ({
  method: 'answerCallbackQuery',
  params: { callback_query_id: CALLBACK_ID, ...params },
});
const keyboard = (...rows) => ({ inline_keyboard: rows });
const callbackButton = (data = 'ok:123') => ({ text: 'Confirm', callback_data: data });
const linkButton = (url) => ({ text: 'View', url });

// Would validateActions let this one action through (for a button press in CHAT, at the site's origin)?
const context = { chatId: CHAT, callbackQueryId: CALLBACK_ID, origin: ORIGIN };
const accepted = (action, over = {}) => validateActions([action], { ...context, ...over }).safe.length === 1;

// Runs one update through the relay with a gateway that answers `status` and `body`.
async function run(sdk, update, status = 200, body = { actions: [] }) {
  sdk.respond(status, body);
  await relay(sdk, update);
}

// ---- 1. What is forwarded at all ------------------------------------------------------------------------

describe('updates that are ignored silently', () => {
  const ignored = {
    'a message in a group': () => messageUpdate({ message: { chat: { id: -100123, type: 'group', title: 'G' } } }),
    'a message in a supergroup': () =>
      messageUpdate({ message: { chat: { id: -1001234567890, type: 'supergroup', title: 'S' } } }),
    'a message in a channel': () => messageUpdate({ message: { chat: { id: -100999, type: 'channel' } } }),
    // The type is what says "private", not the sign of the id: these have the id of a person.
    'a message in a "group" with a positive id': () => messageUpdate({ message: { chat: { ...PRIVATE_CHAT, type: 'group' } } }),
    'a message in a "supergroup" with a positive id': () =>
      messageUpdate({ message: { chat: { ...PRIVATE_CHAT, type: 'supergroup' } } }),
    'a message in a "channel" with a positive id': () => messageUpdate({ message: { chat: { ...PRIVATE_CHAT, type: 'channel' } } }),
    'a message in a "sender" chat': () => messageUpdate({ message: { chat: { ...PRIVATE_CHAT, type: 'sender' } } }),
    'a message in a chat with no type': () => messageUpdate({ message: { chat: { ...PRIVATE_CHAT, type: undefined } } }),
    'a message in a chat of type "Private"': () => messageUpdate({ message: { chat: { ...PRIVATE_CHAT, type: 'Private' } } }),
    'a button in a "group" with a positive id': () =>
      callbackUpdate({ callback_query: { message: { message_id: 1, chat: { ...PRIVATE_CHAT, type: 'group' } } } }),
    'a block in a "supergroup" with a positive id': () =>
      memberUpdate({ my_chat_member: { chat: { ...PRIVATE_CHAT, type: 'supergroup' } } }),
    'a message from a bot': () => messageUpdate({ message: { from: { ...USER, is_bot: true } } }),
    'a message without a sender': () => messageUpdate({ message: { from: undefined } }),
    'a message with no text (a photo)': () =>
      messageUpdate({ message: { text: undefined, photo: [{ file_id: 'x' }], caption: 'look' } }),
    'a message with no text (a sticker)': () =>
      messageUpdate({ message: { text: undefined, sticker: { file_id: 'y' } } }),
    'a message whose text is not a string': () => messageUpdate({ message: { text: 12345 } }),
    'a message without a message_id': () => messageUpdate({ message: { message_id: undefined } }),
    'an update without an update_id': () => ({ ...messageUpdate(), update_id: undefined }),
    'an edited message': () => ({ update_id: 5, edited_message: messageUpdate().message }),
    'a channel post': () => ({ update_id: 6, channel_post: messageUpdate().message }),
    'an inline query': () => ({ update_id: 7, inline_query: { id: '1', from: USER, query: 'q', offset: '' } }),
    'a button in a group': () =>
      callbackUpdate({
        callback_query: { message: { message_id: 1, chat: { id: -100123, type: 'group' } } },
      }),
    'a button pressed by a bot': () => callbackUpdate({ callback_query: { from: { ...USER, is_bot: true } } }),
    'a button without data (a game)': () => callbackUpdate({ callback_query: { data: undefined } }),
    'a button with empty data': () => callbackUpdate({ callback_query: { data: '' } }),
    'a button on an inline message': () => callbackUpdate({ callback_query: { message: undefined } }),
    'a button without an id': () => callbackUpdate({ callback_query: { id: undefined } }),
    'a block in a group': () => memberUpdate({ my_chat_member: { chat: { id: -100123, type: 'group' } } }),
    'a block seen by a channel': () => memberUpdate({ my_chat_member: { chat: { id: -100999, type: 'channel' } } }),
    'a status change made by a bot': () => memberUpdate({ my_chat_member: { from: { ...USER, is_bot: true } } }),
    'a status change with no status': () => memberUpdate({ my_chat_member: { new_chat_member: {} } }),
    'null': () => null,
    'undefined': () => undefined,
    'a string': () => 'update',
    'a number': () => 42,
    'an array': () => [messageUpdate()],
    'an empty object': () => ({}),
  };

  for (const [name, build] of Object.entries(ignored)) {
    test(`ignores ${name}`, async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      await relay(sdk, build());
      assert.deepEqual(sdk.fetchCalls, [], 'nothing is sent to the site');
      assert.deepEqual(sdk.apiCalls, [], 'nobody is answered');
      assert.deepEqual(sdk.cacheCalls, [], 'not even counted');
      assert.equal(output(), '', 'and nothing is logged');
    });
  }

  test('forwards the three update types it is meant to', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    for (const update of [messageUpdate(), callbackUpdate(), memberUpdate()]) await relay(sdk, update);
    assert.equal(sdk.fetchCalls.length, 3);
  });
});

// ---- 2. Minimisation -------------------------------------------------------------------------------------

describe('minimising an update', () => {
  const NAMES = /first_name|last_name|language_code|is_premium|is_bot|entities|reply_to_message|chat_instance|title|Alex|Tan|trestle/;

  test('a message keeps only the fields of the contract (no names, no extras)', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate());
    const sent = sdk.fetchCalls[0].options.body;
    assert.deepEqual(JSON.parse(sent), {
      update_id: 1001,
      message: {
        message_id: 77,
        date: 1_765_000_000,
        text: TEXT, // the text is the one thing a message is for; the site gets it and nothing about the sender but id and username
        from: { id: 4242, username: 'alex_t' },
        chat: { id: 4242, type: 'private' },
      },
    });
    assert.doesNotMatch(sent.replace(TEXT, ''), NAMES);
  });

  test('a message sent without a username has none in the body', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    const update = messageUpdate();
    delete update.message.from.username;
    await run(sdk, update);
    assert.deepEqual(JSON.parse(sdk.fetchCalls[0].options.body).message.from, { id: 4242 });
  });

  test('an empty username is left out too', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate({ message: { from: { ...USER, username: '' } } }));
    assert.deepEqual(JSON.parse(sdk.fetchCalls[0].options.body).message.from, { id: 4242 });
  });

  test('a text longer than Telegram allows is cut at 4096 characters', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate({ message: { text: 'x'.repeat(5000) } }));
    assert.equal(JSON.parse(sdk.fetchCalls[0].options.body).message.text.length, 4096);
  });

  test('a button press keeps only the fields of the contract', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, callbackUpdate());
    const sent = sdk.fetchCalls[0].options.body;
    assert.deepEqual(JSON.parse(sent), {
      update_id: 1002,
      callback_query: {
        id: CALLBACK_ID,
        data: 'confirm:abc123',
        from: { id: 4242, username: 'alex_t' },
        message: { message_id: 91, chat: { id: 4242, type: 'private' } },
      },
    });
    assert.doesNotMatch(sent, NAMES);
    assert.doesNotMatch(sent, /Confirm this request/); // the text of the bot's own message is not sent either
  });

  test('button data longer than Telegram allows is cut at 64 characters', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, callbackUpdate({ callback_query: { data: 'd'.repeat(100) } }));
    assert.equal(JSON.parse(sdk.fetchCalls[0].options.body).callback_query.data.length, 64);
  });

  test('a block keeps only who and what (not even a username)', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, memberUpdate());
    const sent = sdk.fetchCalls[0].options.body;
    assert.deepEqual(JSON.parse(sent), {
      update_id: 1003,
      my_chat_member: {
        from: { id: 4242 },
        chat: { id: 4242, type: 'private' },
        new_chat_member: { status: 'kicked' },
      },
    });
    assert.doesNotMatch(sent, NAMES);
    assert.doesNotMatch(sent, /alex_t/);
  });

  test('minimise() says what the update is and where a reply goes', () => {
    const message = minimise(messageUpdate());
    assert.equal(message.kind, 'message');
    assert.equal(message.chatId, CHAT);
    assert.equal(message.userId, 4242);
    assert.equal(message.callbackQueryId, null);

    const button = minimise(callbackUpdate());
    assert.equal(button.kind, 'callback_query');
    assert.equal(button.callbackQueryId, CALLBACK_ID);

    assert.equal(minimise(memberUpdate()).kind, 'my_chat_member');
    assert.equal(minimise({ update_id: 1, poll: {} }), null);
  });

  test('minimise() does not change the update it is given', () => {
    const update = messageUpdate();
    const before = structuredClone(update);
    minimise(update);
    assert.deepEqual(update, before);
  });
});

// ---- 3. Flood control ------------------------------------------------------------------------------------

describe('flood control', () => {
  test('counts each person under flood:<id> with a 60 second window', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate());
    assert.deepEqual(sdk.cacheCalls[0], { op: 'incr', key: 'flood:4242', args: [1, { ttl: 60 }] });
  });

  test('lets 40 updates a minute through and drops the rest silently', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    assert.equal(FLOOD_LIMIT, 40);
    for (let i = 0; i < 40; i += 1) await relay(sdk, messageUpdate({ update_id: 2000 + i }));
    assert.equal(sdk.fetchCalls.length, 40);

    await relay(sdk, messageUpdate({ update_id: 3000 }));
    await relay(sdk, messageUpdate({ update_id: 3001 }));
    assert.equal(sdk.fetchCalls.length, 40, 'the 41st and 42nd never reach the site');
    assert.deepEqual(sdk.apiCalls, [], 'and the person is not told');
    assert.equal(output(), '', 'nor is anything logged');
  });

  test('is counted per person, not for everyone', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    for (let i = 0; i < 45; i += 1) await relay(sdk, messageUpdate({ update_id: 2000 + i }));
    const other = { ...USER, id: 5151 };
    await relay(sdk, messageUpdate({ message: { from: other, chat: { ...PRIVATE_CHAT, id: 5151 } } }));
    assert.equal(sdk.fetchCalls.length, 41);
    assert.equal(JSON.parse(sdk.fetchCalls[40].options.body).message.from.id, 5151);
  });

  test('buttons and blocks count towards the same limit', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    for (let i = 0; i < 30; i += 1) await relay(sdk, callbackUpdate({ update_id: 2000 + i }));
    for (let i = 0; i < 20; i += 1) await relay(sdk, memberUpdate({ update_id: 3000 + i }));
    assert.equal(sdk.fetchCalls.length, 40);
  });

  test('counts before it calls the site, and an ignored update is not counted', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await relay(sdk, messageUpdate({ message: { text: undefined } }));
    assert.equal(sdk.cacheData.size, 0);
  });

  test('a broken counter lets the update through (the site has its own limit) and says so briefly', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    sdk.failCache('incr', new Error('cache down: ' + SECRET));
    await run(sdk, messageUpdate());
    assert.equal(sdk.fetchCalls.length, 1);
    assert.match(output(), /relay: flood counter unavailable Error/);
    assert.doesNotMatch(output(), /cache down/);
  });
});

// ---- 4. Configuration ------------------------------------------------------------------------------------

describe('configuration', () => {
  test('reads {url, secret} from kv under "gateway"', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate());
    assert.equal(sdk.fetchCalls[0].url, GATEWAY_URL);
  });

  test('without it, does nothing and logs one short line without the secret', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk({ config: undefined });
    await relay(sdk, messageUpdate());
    assert.deepEqual(sdk.fetchCalls, []);
    assert.deepEqual(sdk.apiCalls, []);
    assert.equal(output(), 'relay: gateway is not configured');
  });

  const unusable = {
    'a plain http address': { url: 'http://tracker.example.org/api/telegram/gateway', secret: SECRET },
    'an address with another path': { url: 'https://tracker.example.org/api/other', secret: SECRET },
    'an address with a query': { url: GATEWAY_URL + '?x=1', secret: SECRET },
    'an address with user info': { url: 'https://user@tracker.example.org/api/telegram/gateway', secret: SECRET },
    'a secret that is too short': { url: GATEWAY_URL, secret: 'short' },
    'a secret with a space': { url: GATEWAY_URL, secret: SECRET + ' extra' },
    'a secret with a line break': { url: GATEWAY_URL, secret: SECRET + '\r\nX-Evil: 1' },
    'a secret that is not a string': { url: GATEWAY_URL, secret: 12345678901234567890123456789012 },
    'an extra key': { url: GATEWAY_URL, secret: SECRET, extra: 1 },
    'a missing secret': { url: GATEWAY_URL },
    'a string instead of an object': SECRET,
    'an array': [GATEWAY_URL, SECRET],
    // A stored placeholder would make the bot send a secret that anyone can read in the repository.
    'the placeholder Terraform puts in an empty secret': { url: GATEWAY_URL, secret: PLACEHOLDER },
    'a secret that only starts like the placeholder': {
      url: GATEWAY_URL,
      secret: 'placeholder-not-a-secret-' + 'x'.repeat(30),
    },
  };
  for (const [name, config] of Object.entries(unusable)) {
    test(`refuses to use ${name}`, async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk({ config });
      await relay(sdk, messageUpdate());
      assert.deepEqual(sdk.fetchCalls, []);
      assert.deepEqual(sdk.apiCalls, []);
      assert.equal(output(), 'relay: gateway is not configured');
    });
  }

  test('a secret that merely contains the words of the placeholder is a secret like any other', async (t) => {
    recordConsole(t);
    const secret = 'Zq8-placeholder-not-a-secret-Rt4vLp0mXw2n';
    const sdk = makeSdk({ config: { url: GATEWAY_URL, secret } });
    await run(sdk, messageUpdate());
    assert.equal(sdk.fetchCalls.length, 1);
    assert.equal(sdk.fetchCalls[0].options.headers.Authorization, 'Bearer ' + secret);
  });

  test('an unreadable kv ends quietly with a short code', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    sdk.failKv(new Error('kv down'));
    await relay(sdk, messageUpdate());
    assert.deepEqual(sdk.fetchCalls, []);
    assert.equal(output(), 'relay: unexpected failure Error');
  });
});

// ---- 5. The request -------------------------------------------------------------------------------------

describe('the request to the site', () => {
  test('is one POST with exactly the two headers of the contract and the minimised update as JSON', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate());
    assert.equal(sdk.fetchCalls.length, 1);
    const { url, options } = sdk.fetchCalls[0];
    assert.equal(url, GATEWAY_URL);
    assert.deepEqual(Object.keys(options).sort(), ['body', 'headers', 'method']);
    assert.equal(options.method, 'POST');
    assert.deepEqual(options.headers, {
      Authorization: 'Bearer ' + SECRET,
      'Content-Type': 'application/json',
    });
    assert.equal(typeof options.body, 'string');
    assert.equal(options.body, JSON.stringify(minimise(messageUpdate()).body));
  });

  for (const status of [500, 503]) {
    test(`is not repeated after a ${status}`, async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), status);
      assert.equal(sdk.fetchCalls.length, 1);
    });
  }

  test('is not repeated after a network failure', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    sdk.fetchFails(new TypeError('network'));
    await relay(sdk, messageUpdate());
    assert.equal(sdk.fetchCalls.length, 1);
  });
});

// ---- 6. Running what the site asks ---------------------------------------------------------------------

describe('the actions the site asks for', () => {
  test('all three whitelisted methods run, in order, with the params the site gave', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    const actions = [
      answer({ text: 'Done', show_alert: false }),
      edit({
        text: 'Confirmed',
        parse_mode: 'HTML',
        link_preview_options: { is_disabled: true },
        reply_markup: keyboard([callbackButton('p:l:2:all'), linkButton(ORIGIN + '/loans/12')]),
      }),
      send({ text: 'Your request is in.', parse_mode: 'HTML', reply_markup: keyboard([callbackButton()]) }),
    ];
    await run(sdk, callbackUpdate(), 200, { actions });
    assert.deepEqual(sdk.apiCalls, actions);
    assert.equal(output(), '', 'and nothing was refused');
  });

  test('deleteMessage is not a method of the relay any more, even for this chat and a message of its own', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    const params = { chat_id: CHAT, message_id: 91 }; // exactly what a delete would carry
    await run(sdk, callbackUpdate(), 200, { actions: [{ method: 'deleteMessage', params }, say(CHAT, 'still here')] });
    assert.deepEqual(sdk.apiCalls, [say(CHAT, 'still here')]);
    assert.equal(output(), 'relay: actions refused 1');
  });

  test('no actions, no Bot API calls', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate(), 200, { actions: [] });
    assert.deepEqual(sdk.apiCalls, []);
  });

  describe('the whitelist', () => {
    const forbidden = [
      'deleteMessage', 'deleteMessages', 'banChatMember', 'sendDocument', 'sendPhoto', 'getMe', 'forwardMessage',
      'copyMessage', 'setWebhook', 'deleteWebhook', 'leaveChat', 'getUpdates', 'editMessageReplyMarkup',
      'editMessageCaption', 'SendMessage', ' sendMessage', 'sendMessage ', 'sendMessage\n', 'constructor',
      '__proto__', 'toString', 'hasOwnProperty', '',
    ];
    for (const method of forbidden) {
      test(`drops ${JSON.stringify(method)}`, async (t) => {
        const output = recordConsole(t);
        const sdk = makeSdk();
        // On a button press, with the right chat AND the right button in its params, so that nothing but
        // the name of the method can be what refuses it.
        const params = { chat_id: CHAT, message_id: 91, callback_query_id: CALLBACK_ID, text: 'x' };
        await run(sdk, callbackUpdate(), 200, { actions: [{ method, params }] });
        assert.deepEqual(sdk.apiCalls, []);
        assert.equal(output(), 'relay: actions refused 1');
      });
    }

    for (const method of [5, null, undefined, {}, ['sendMessage'], true]) {
      test(`drops a method that is ${JSON.stringify(method) ?? 'undefined'}`, async (t) => {
        recordConsole(t);
        const sdk = makeSdk();
        await run(sdk, messageUpdate(), 200, { actions: [{ method, params: { chat_id: CHAT, text: 'x' } }] });
        assert.deepEqual(sdk.apiCalls, []);
      });
    }

    test('drops entries that are not actions at all, and runs the good ones around them', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, { actions: [null, 'sendMessage', 7, [], say(CHAT, 'ok')] });
      assert.deepEqual(sdk.apiCalls, [say(CHAT, 'ok')]);
    });
  });

  describe('params', () => {
    for (const params of [null, undefined, 'text', 42, [CHAT], true]) {
      test(`drops an action whose params are ${JSON.stringify(params) ?? 'missing'}`, async (t) => {
        recordConsole(t);
        const sdk = makeSdk();
        await run(sdk, messageUpdate(), 200, { actions: [{ method: 'sendMessage', params }] });
        assert.deepEqual(sdk.apiCalls, []);
      });
    }

    test('drops an action with no params key', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, { actions: [{ method: 'sendMessage' }] });
      assert.deepEqual(sdk.apiCalls, []);
    });
  });

  describe('the chat', () => {
    // Each method with every other parameter in order, so that only the chat can be what refuses it.
    for (const [method, build] of [['sendMessage', send], ['editMessageText', edit]]) {
      for (const [label, chat_id] of [
        ['another person', 9999],
        ['a group', -100123],
        ['the right id as a string', String(CHAT)],
        ['the negative of the right id', -CHAT],
        ['nothing', undefined],
        ['null', null],
        ['an object', { id: CHAT }],
        ['a username', '@someone'],
      ]) {
        test(`drops ${method} for ${label}`, async (t) => {
          const output = recordConsole(t);
          const sdk = makeSdk();
          await run(sdk, messageUpdate(), 200, { actions: [build({ chat_id })] });
          assert.deepEqual(sdk.apiCalls, []);
          assert.equal(output(), 'relay: actions refused 1');
        });
      }

      test(`runs ${method} for the chat the update came from`, async (t) => {
        recordConsole(t);
        const sdk = makeSdk();
        const action = build();
        await run(sdk, messageUpdate(), 200, { actions: [action] });
        assert.deepEqual(sdk.apiCalls, [action]);
      });
    }

    test('keeps judging every action on its own: one for another chat does not stop the next', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, { actions: [say(9999, 'leak'), say(CHAT, 'fine')] });
      assert.deepEqual(sdk.apiCalls, [say(CHAT, 'fine')]);
    });

    // The parameter whitelist refuses inline_message_id before the chat check is reached, so this holds
    // either way; it is here because an edit of someone else's inline message is the case that matters.
    test('drops an edit of an inline message, whatever chat it names', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, { actions: [edit({ inline_message_id: 'abc' })] });
      assert.deepEqual(sdk.apiCalls, []);
    });

    test('the chat is the one of a button press too', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, callbackUpdate(), 200, { actions: [say(9999, 'leak'), say(CHAT, 'fine')] });
      assert.deepEqual(sdk.apiCalls, [say(CHAT, 'fine')]);
    });
  });

  describe('the button press that is answered', () => {
    test('drops an answer to another press', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      const wrong = { method: 'answerCallbackQuery', params: { callback_query_id: 'someone-elses' } };
      await run(sdk, callbackUpdate(), 200, { actions: [wrong] });
      assert.deepEqual(sdk.apiCalls, []);
      assert.equal(output(), 'relay: actions refused 1');
    });

    for (const id of [undefined, null, 8472910384710293, '', CALLBACK_ID + ' ', CALLBACK_ID.toUpperCase() + 'x']) {
      test(`drops an answer whose id is ${JSON.stringify(id) ?? 'missing'}`, async (t) => {
        recordConsole(t);
        const sdk = makeSdk();
        await run(sdk, callbackUpdate(), 200, {
          actions: [{ method: 'answerCallbackQuery', params: { callback_query_id: id } }],
        });
        assert.deepEqual(sdk.apiCalls, []);
      });
    }

    test('drops any answer to a button press when the update was a message', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      for (const id of [CALLBACK_ID, 'x', null, undefined]) {
        await run(sdk, messageUpdate(), 200, {
          actions: [{ method: 'answerCallbackQuery', params: { callback_query_id: id } }],
        });
      }
      assert.deepEqual(sdk.apiCalls, []);
    });

    test('runs the answer to this press', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      const ok = { method: 'answerCallbackQuery', params: { callback_query_id: CALLBACK_ID } };
      await run(sdk, callbackUpdate(), 200, { actions: [ok] });
      assert.deepEqual(sdk.apiCalls, [ok]);
    });
  });

  // Only the parameters each method needs, each of the right kind. Every case first checks that the same
  // action without the fault is let through, so that it is the fault that refuses it.
  describe('parameters', () => {
    const refused = (build, change) => {
      assert.ok(accepted(build()), 'the control action must be accepted');
      const action = build();
      change(action.params);
      assert.equal(accepted(action), false);
    };

    describe('a key the method does not take refuses the whole action', () => {
      const extra = {
        sendMessage: [send, [
          'message_id', 'inline_message_id', 'reply_to_message_id', 'reply_parameters', 'entities',
          'protect_content', 'disable_notification', 'disable_web_page_preview', 'message_thread_id',
          'business_connection_id', 'allow_sending_without_reply', 'message_effect_id', 'chat', 'method', 'url',
        ]],
        editMessageText: [edit, [
          'inline_message_id', 'entities', 'reply_to_message_id', 'disable_web_page_preview',
          'business_connection_id', 'chat', 'callback_query_id',
        ]],
        answerCallbackQuery: [answer, ['url', 'cache_time', 'chat_id', 'message_id', 'parse_mode', 'inline_message_id']],
      };
      for (const [method, [build, keys]] of Object.entries(extra)) {
        for (const key of keys) {
          test(`${method} with ${key}`, () => refused(build, (params) => { params[key] = 'x'; }));
        }
        test(`${method} with a key called __proto__ of its own`, () => {
          assert.ok(accepted(build()));
          const action = build();
          action.params = JSON.parse(JSON.stringify(action.params).replace(/^\{/, '{"__proto__":{},'));
          assert.ok(Object.hasOwn(action.params, '__proto__'), 'the test must really have that key');
          assert.equal(accepted(action), false);
        });
      }

      test('and the rest of the answer still runs', async (t) => {
        const output = recordConsole(t);
        const sdk = makeSdk();
        await run(sdk, callbackUpdate(), 200, {
          actions: [send({ reply_to_message_id: 7 }), answer({ cache_time: 0 }), say(CHAT, 'fine')],
        });
        assert.deepEqual(sdk.apiCalls, [say(CHAT, 'fine')]);
        assert.equal(output(), 'relay: actions refused 2');
      });
    });

    describe('text', () => {
      for (const [method, build] of [['sendMessage', send], ['editMessageText', edit]]) {
        test(`${method} must have one`, () => refused(build, (params) => { delete params.text; }));
        for (const text of [5, null, undefined, ['x'], { text: 'x' }, true]) {
          test(`${method} refuses text that is ${JSON.stringify(text) ?? 'undefined'}`, () =>
            refused(build, (params) => { params.text = text; }));
        }
      }
      test('answerCallbackQuery may have none, but not one that is not a string', () => {
        assert.ok(accepted(answer()));
        assert.ok(accepted(answer({ text: 'Done' })));
        for (const text of [5, null, ['x'], { text: 'x' }, true]) {
          assert.equal(accepted(answer({ text })), false, JSON.stringify(text));
        }
      });
    });

    describe('parse_mode', () => {
      for (const [method, build] of [['sendMessage', send], ['editMessageText', edit]]) {
        test(`${method} takes HTML`, () => assert.ok(accepted(build({ parse_mode: 'HTML' }))));
        for (const mode of ['Markdown', 'MarkdownV2', 'html', 'HTML ', '', null, undefined, ['HTML'], true]) {
          test(`${method} refuses ${JSON.stringify(mode) ?? 'undefined'}`, () =>
            refused(build, (params) => { params.parse_mode = mode; }));
        }
      }
    });

    describe('link_preview_options', () => {
      for (const [method, build] of [['sendMessage', send], ['editMessageText', edit]]) {
        for (const options of [{ is_disabled: true }, { is_disabled: false }, {}]) {
          test(`${method} takes ${JSON.stringify(options)}`, () =>
            assert.ok(accepted(build({ link_preview_options: options }))));
        }
        for (const options of [
          { url: ORIGIN }, { show_above_text: true }, { prefer_large_media: true }, { is_disabled: true, url: 'https://evil.example' },
          { is_disabled: 'yes' }, { is_disabled: 1 }, { is_disabled: null }, null, 'disabled', true, [],
        ]) {
          test(`${method} refuses ${JSON.stringify(options)}`, () =>
            refused(build, (params) => { params.link_preview_options = options; }));
        }
      }
    });

    describe('message_id of an edit', () => {
      test('is the id of a message: a positive safe integer', () => {
        assert.ok(accepted(edit({ message_id: 1 })));
        assert.ok(accepted(edit({ message_id: Number.MAX_SAFE_INTEGER })));
      });
      for (const id of [undefined, 0, -1, 1.5, '91', null, [91], NaN, Number.MAX_SAFE_INTEGER + 1]) {
        test(`refuses ${String(id)}`, () => refused(edit, (params) => { params.message_id = id; }));
      }
      test('refuses an edit with none', () => refused(edit, (params) => { delete params.message_id; }));
    });

    describe('show_alert', () => {
      test('is a boolean', () => {
        assert.ok(accepted(answer({ text: 'Done', show_alert: true })));
        assert.ok(accepted(answer({ text: 'Done', show_alert: false })));
        for (const value of ['true', 1, 0, null, [true]]) {
          assert.equal(accepted(answer({ text: 'Done', show_alert: value })), false, JSON.stringify(value));
        }
      });
    });

    describe('reply_markup is only an inline keyboard', () => {
      for (const [method, build] of [['sendMessage', send], ['editMessageText', edit]]) {
        for (const [label, markup] of [
          ['a reply keyboard', { keyboard: [[{ text: 'a' }]] }],
          ['a request to remove the keyboard', { remove_keyboard: true }],
          ['a forced reply', { force_reply: true }],
          ['an inline keyboard with another key beside it', { inline_keyboard: [], keyboard: [] }],
          ['null', null],
          ['a string', 'inline_keyboard'],
          ['a list', [[callbackButton()]]],
          ['an empty object', {}],
        ]) {
          test(`${method} refuses ${label}`, () => refused(build, (params) => { params.reply_markup = markup; }));
        }
      }
    });
  });

  // A button is its text and exactly one of callback_data or a link to the site's own address.
  describe('buttons', () => {
    const withButtons = (...rows) => send({ reply_markup: keyboard(...rows) });

    describe('the shapes that are let through', () => {
      const good = {
        'a callback button': [[callbackButton()]],
        'a callback button of exactly 64 characters': [[callbackButton('d'.repeat(64))]],
        'a link to a page of the site': [[linkButton(ORIGIN + '/loans/12')]],
        'a link to the site itself': [[linkButton(ORIGIN)]],
        'a link to the front page': [[linkButton(ORIGIN + '/')]],
        'a link with a query and a fragment': [[linkButton(ORIGIN + '/loans?status=on_loan&page=2#top')]],
        'a callback button and a link in one row': [[callbackButton(), linkButton(ORIGIN + '/loans/12')]],
        'several rows': [[callbackButton('a:l:1:approve'), callbackButton('a:l:1:reject')], [linkButton(ORIGIN + '/loans/1')]],
        'no rows': [],
        'twenty rows': Array.from({ length: 20 }, () => [callbackButton()]),
        'eight buttons in a row': [Array.from({ length: 8 }, () => callbackButton())],
      };
      for (const [name, rows] of Object.entries(good)) {
        test(`${name}, in a message and in an edit`, () => {
          assert.ok(accepted(send({ reply_markup: keyboard(...rows) })));
          assert.ok(accepted(edit({ reply_markup: keyboard(...rows) })));
        });
      }

      test('a site with a port: only links to that port', () => {
        const origin = 'https://tracker.example.org:8443';
        assert.ok(accepted(withButtons([linkButton(origin + '/loans')]), { origin }));
        assert.equal(accepted(withButtons([linkButton(ORIGIN + '/loans')]), { origin }), false);
        assert.equal(accepted(withButtons([linkButton(origin + '/loans')])), false, 'and not the other way about');
      });
    });

    describe('the shapes that refuse the whole action', () => {
      const bad = {
        'a web_app button': [[{ text: 'Open', web_app: { url: ORIGIN + '/app' } }]],
        'a login_url button': [[{ text: 'Log in', login_url: { url: ORIGIN + '/login' } }]],
        'a switch_inline_query button': [[{ text: 'Share', switch_inline_query: 'x' }]],
        'a switch_inline_query_current_chat button': [[{ text: 'Share', switch_inline_query_current_chat: 'x' }]],
        'a pay button': [[{ text: 'Pay', pay: true }]],
        'a callback_game button': [[{ text: 'Play', callback_game: {} }]],
        'a copy_text button': [[{ text: 'Copy', copy_text: { text: 'x' } }]],
        'a button with both callback_data and url': [[{ text: 'Both', callback_data: 'ok:1', url: ORIGIN + '/loans' }]],
        'a callback button with another key beside it': [[{ text: 'View', callback_data: 'ok:1', pay: true }]],
        'a link with another key beside it': [[{ text: 'View', url: ORIGIN + '/loans', web_app: { url: ORIGIN } }]],
        'a button with only a text': [[{ text: 'Nothing' }]],
        'a button without a text': [[{ callback_data: 'ok:1' }]],
        'a button without a text but two other keys': [[{ callback_data: 'ok:1', url: ORIGIN + '/loans' }]],
        'a button whose text is not a string': [[{ text: 5, callback_data: 'ok:1' }]],
        'a callback_data that is not a string': [[{ text: 'View', callback_data: 5 }]],
        'a callback_data over 64 characters': [[callbackButton('d'.repeat(65))]],
        'a url that is not a string': [[{ text: 'View', url: 5 }]],
        'a link to another host': [[linkButton('https://evil.example/loans/12')]],
        'a link to a look-alike host (the site as a prefix)': [[linkButton('https://tracker.example.org.evil.example/x')]],
        'a link to a look-alike host with no dot': [[linkButton('https://tracker.example.orgevil/x')]],
        'a link whose user info is the site': [[linkButton('https://tracker.example.org@evil.example/x')]],
        'a link whose user info follows the site': [[linkButton('https://tracker.example.org:443@evil.example/x')]],
        'a link that only mentions the site': [[linkButton('https://evil.example/?next=https://tracker.example.org/')]],
        'a link on another port': [[linkButton('https://tracker.example.org:8443/x')]],
        'a link with http instead of https': [[linkButton('http://tracker.example.org/loans/12')]],
        'a link with the scheme in capitals': [[linkButton('HTTPS://tracker.example.org/loans/12')]],
        'a tg:// link': [[linkButton('tg://resolve?domain=someone')]],
        'a javascript: link': [[linkButton('javascript:alert(1)')]],
        'a relative link': [[linkButton('/loans/12')]],
        'an empty link': [[linkButton('')]],
        // (a value that is not a list of rows is the whole reply_markup, not the rows of one)
        'a keyboard that is a string': { inline_keyboard: 'rows' },
        'a keyboard that is an object': { inline_keyboard: { 0: [callbackButton()] } },
        'a keyboard that is missing': {},
        'a row that is not a list': { inline_keyboard: [callbackButton()] },
        'a row that is a string': { inline_keyboard: ['ok:1'] },
        'a row that is a number': { inline_keyboard: [5] },
        'a row that is null': { inline_keyboard: [null] },
        'a button that is not an object': [[null]],
        'a button that is a string': [['ok:1']],
        'twenty-one rows': Array.from({ length: 21 }, () => [callbackButton()]),
        'nine buttons in a row': [Array.from({ length: 9 }, () => callbackButton())],
        'a bad button after good ones': [[callbackButton(), callbackButton()], [callbackButton(), { text: 'x', web_app: {} }]],
      };
      for (const [name, rows] of Object.entries(bad)) {
        test(`${name}, in a message and in an edit`, () => {
          const markup = Array.isArray(rows) ? keyboard(...rows) : rows;
          assert.equal(accepted(send({ reply_markup: markup })), false);
          assert.equal(accepted(edit({ reply_markup: markup })), false);
          // ... and the same action with a good keyboard is fine, so it is the keyboard that refused it
          assert.ok(accepted(send({ reply_markup: keyboard([callbackButton()]) })));
        });
      }

      test('a link refused as the site address is a link that is not given when no address is known', () => {
        const link = withButtons([linkButton(ORIGIN + '/loans/12')]);
        assert.ok(accepted(link), 'with the address');
        assert.equal(accepted(link, { origin: '' }), false, 'with an empty one');
        assert.equal(validateActions([link], { chatId: CHAT, callbackQueryId: CALLBACK_ID }).safe.length, 0, 'with none');
        assert.ok(accepted(withButtons([callbackButton()]), { origin: '' }), 'a callback button needs no address');
      });

      test('a link is refused when the origin is empty, even for a url that is empty too', () => {
        assert.equal(accepted(withButtons([linkButton('')]), { origin: '' }), false);
      });
    });
  });

  describe('how many', () => {
    test('at most five run, the first five', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      assert.equal(MAX_ACTIONS, 5);
      const actions = Array.from({ length: 8 }, (_, i) => say(CHAT, 'a' + i));
      await run(sdk, messageUpdate(), 200, { actions });
      assert.deepEqual(sdk.apiCalls.map((c) => c.params.text), ['a0', 'a1', 'a2', 'a3', 'a4']);
      assert.equal(output(), 'relay: actions refused 3');
    });

    test('the limit counts what is asked, not what is allowed: a good sixth action never runs', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      const junk = Array.from({ length: 5 }, () => ({ method: 'banChatMember', params: { chat_id: CHAT } }));
      await run(sdk, messageUpdate(), 200, { actions: [...junk, say(CHAT, 'sixth')] });
      assert.deepEqual(sdk.apiCalls, []);
    });

    test('exactly five all run', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, { actions: Array.from({ length: 5 }, (_, i) => say(CHAT, 'b' + i)) });
      assert.equal(sdk.apiCalls.length, 5);
    });
  });

  describe('when Telegram refuses', () => {
    test('a BotApiError on one action does not stop the others, and is logged as a code', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      sdk.failApi('editMessageText', new FakeBotApiError(400, "Bad Request: message can't be edited " + TEXT));
      const actions = [
        say(CHAT, 'one'),
        { method: 'editMessageText', params: { chat_id: CHAT, message_id: 1, text: 'two' } },
        say(CHAT, 'three'),
      ];
      await run(sdk, callbackUpdate(), 200, { actions });
      assert.deepEqual(sdk.apiCalls.map((c) => c.method), ['sendMessage', 'editMessageText', 'sendMessage']);
      assert.equal(output(), 'relay: action failed editMessageText BotApiError 400');
    });

    test('so does the person having blocked the bot (403)', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      sdk.failApi('sendMessage', new FakeBotApiError(403, 'Forbidden: bot was blocked by the user'));
      await run(sdk, messageUpdate(), 200, { actions: [say(CHAT, 'one'), say(CHAT, 'two')] });
      assert.equal(sdk.apiCalls.length, 2);
    });

    test('and any other error, even one that is not an Error', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      sdk.failApi('sendMessage', 'a string');
      await run(sdk, messageUpdate(), 200, { actions: [say(CHAT, 'one'), say(CHAT, 'two')] });
      assert.equal(sdk.apiCalls.length, 2);
      assert.match(output(), /relay: action failed sendMessage error/);
    });
  });

  describe('validateActions()', () => {
    test('splits what may run from what is refused', () => {
      const good = say(CHAT);
      const result = validateActions([good, say(1), { method: 'getMe', params: {} }], context);
      assert.deepEqual(result, { safe: [good], dropped: 2 });
    });

    test('a refused action does not stop the others of the same answer', () => {
      const keep = [send({ text: 'one' }), answer({ text: 'two' }), edit({ text: 'three', reply_markup: keyboard([callbackButton()]) })];
      const refusedOnes = [
        send({ reply_markup: keyboard([{ text: 'x', web_app: { url: ORIGIN } }]) }),
        { method: 'deleteMessage', params: { chat_id: CHAT, message_id: 91 } },
      ];
      // The refused ones first, last and between, and every method refused somewhere.
      const result = validateActions([refusedOnes[0], keep[0], refusedOnes[1], keep[1]], context);
      assert.deepEqual(result, { safe: [keep[0], keep[1]], dropped: 2 });
      const withOneMore = validateActions([keep[2], refusedOnes[0]], context);
      assert.deepEqual(withOneMore, { safe: [keep[2]], dropped: 1 });
    });

    test('the origin defaults to none: no link button passes without it, a callback button does', () => {
      const bare = { chatId: CHAT, callbackQueryId: CALLBACK_ID };
      assert.equal(validateActions([send({ reply_markup: keyboard([linkButton(ORIGIN + '/x')]) })], bare).safe.length, 0);
      assert.equal(validateActions([send({ reply_markup: keyboard([callbackButton()]) })], bare).safe.length, 1);
    });

    test('hands back the very params it was given, unchanged', () => {
      const action = send({ parse_mode: 'HTML', reply_markup: keyboard([callbackButton(), linkButton(ORIGIN + '/x')]) });
      const before = structuredClone(action);
      const { safe } = validateActions([action], context);
      assert.deepEqual(safe, [before]);
      assert.deepEqual(action, before);
    });

    test('returns only method and params, nothing else the site attached', () => {
      const { safe } = validateActions([{ ...say(CHAT), extra: 'x', callback: () => {} }], context);
      assert.deepEqual(Object.keys(safe[0]), ['method', 'params']);
    });

    test('is empty for anything that is not a list', () => {
      for (const value of [undefined, null, {}, 'sendMessage', 5]) {
        assert.deepEqual(validateActions(value, context), { safe: [], dropped: 0 });
      }
    });
  });

  describe('originOf()', () => {
    const good = {
      [GATEWAY_URL]: ORIGIN,
      'https://tracker.example.org:8443/api/telegram/gateway': 'https://tracker.example.org:8443',
      'https://tracker.example.org/prefix/api/telegram/gateway': ORIGIN,
      'https://logistics.ntusu.org/api/telegram/gateway': 'https://logistics.ntusu.org',
      'https://tracker-123.a.run.app/api/telegram/gateway': 'https://tracker-123.a.run.app',
      'https://localhost/api/telegram/gateway': 'https://localhost',
    };
    for (const [url, origin] of Object.entries(good)) {
      test(`${url} is ${origin}`, () => assert.equal(originOf(url), origin));
    }

    for (const [name, value] of Object.entries({
      'plain http': 'http://tracker.example.org/api/telegram/gateway',
      'a capital scheme': 'HTTPS://tracker.example.org/api/telegram/gateway',
      'no scheme': 'tracker.example.org/api/telegram/gateway',
      'a path only': '/api/telegram/gateway',
      'another scheme': 'ftp://tracker.example.org/api/telegram/gateway',
      'https with no host': 'https:///api/telegram/gateway',
      'nothing but https://': 'https://',
      'an empty string': '',
      'undefined': undefined,
      'null': null,
      'a number': 5,
      'an object': { url: GATEWAY_URL },
      'a list': [GATEWAY_URL],
    })) {
      test(`is empty for ${name}`, () => assert.equal(originOf(value), ''));
    }
  });

  // Through relay(): the origin is the stored gateway address's, not a setting of its own.
  describe('links, end to end', () => {
    const page = (path = '/loans/12') => linkButton(ORIGIN + path);

    test('a message with a button that opens a page of the site is sent as it is', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      const action = send({ text: 'LN-00012', parse_mode: 'HTML', reply_markup: keyboard([callbackButton('p:l:2:all'), page()]) });
      await run(sdk, messageUpdate(), 200, { actions: [action] });
      assert.deepEqual(sdk.apiCalls, [action]);
      assert.equal(output(), '');
    });

    test('a button that opens another site is not, and the refusal is counted in the log line', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      const foreign = send({ text: 'Log in again', reply_markup: keyboard([linkButton('https://tracker.example.org.evil.example/login')]) });
      const fine = send({ text: 'Here is your loan', reply_markup: keyboard([page()]) });
      await run(sdk, messageUpdate(), 200, { actions: [foreign, fine] });
      assert.deepEqual(sdk.apiCalls, [fine], 'the other action of the answer still ran');
      assert.equal(output(), 'relay: actions refused 1');
      assert.ok(!output().includes('evil'), 'what was refused is not logged');
    });

    test('a link is judged against the address the bot was configured with', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk({ config: { url: 'https://other.example.org/api/telegram/gateway', secret: SECRET } });
      const mine = send({ reply_markup: keyboard([linkButton('https://other.example.org/loans/12')]) });
      const yours = send({ reply_markup: keyboard([page()]) });
      await run(sdk, messageUpdate(), 200, { actions: [yours, mine] });
      assert.deepEqual(sdk.apiCalls, [mine]);
      assert.equal(output(), 'relay: actions refused 1');
    });

    test('and its port is part of it', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk({ config: { url: 'https://tracker.example.org:8443/api/telegram/gateway', secret: SECRET } });
      const withPort = send({ reply_markup: keyboard([linkButton('https://tracker.example.org:8443/loans')]) });
      const without = send({ reply_markup: keyboard([page('/loans')]) });
      await run(sdk, messageUpdate(), 200, { actions: [without, withPort] });
      assert.deepEqual(sdk.apiCalls, [withPort]);
      assert.equal(output(), 'relay: actions refused 1');
    });

    // A keyboard that is not even the right kind of thing must refuse its own action and nothing more: it
    // may not make the check throw, which would lose every other action of the answer.
    test('a keyboard of the wrong kind refuses its own action only', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      const fine = send({ text: 'fine' });
      const actions = [
        send({ reply_markup: { inline_keyboard: ['ok:1'] } }),
        send({ reply_markup: { inline_keyboard: 'rows' } }),
        send({ reply_markup: { inline_keyboard: [[null]] } }),
        fine,
      ];
      await run(sdk, messageUpdate(), 200, { actions });
      assert.deepEqual(sdk.apiCalls, [fine]);
      assert.equal(output(), 'relay: actions refused 3', 'refused, not an "unexpected failure"');
    });

    test('an edit and a button press are judged the same way', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      const fine = edit({ reply_markup: keyboard([page()]) });
      const bad = edit({ reply_markup: keyboard([{ text: 'Open', web_app: { url: ORIGIN + '/app' } }]) });
      await run(sdk, callbackUpdate(), 200, { actions: [bad, fine, answer({ text: 'Done' })] });
      assert.deepEqual(sdk.apiCalls, [fine, answer({ text: 'Done' })]);
      assert.equal(output(), 'relay: actions refused 1');
    });
  });
});

// ---- 7. What the site answers instead ----------------------------------------------------------------------

describe('statuses other than 200', () => {
  test('401 (the secret is wrong): silence, only the status in the log', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate(), 401, { detail: 'nope' });
    assert.deepEqual(sdk.apiCalls, []);
    assert.equal(output(), 'relay: gateway status 401');
  });

  // 411 and 413 are the site refusing the request's size: with the status in the log an operator can see why.
  for (const status of [400, 403, 411, 413, 429, 204, 302]) {
    test(`${status}: silence`, async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), status);
      assert.deepEqual(sdk.apiCalls, []);
      assert.equal(output(), `relay: gateway status ${status}`);
    });
  }

  describe('404 (the bot is switched off on the site)', () => {
    test('tells the person, in the words agreed', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 404);
      assert.equal(OFF_TEXT, 'The Logistics Tracker bot is switched off at the moment.');
      assert.deepEqual(sdk.apiCalls, [{ method: 'sendMessage', params: { chat_id: CHAT, text: OFF_TEXT } }]);
      assert.equal(output(), 'relay: gateway status 404');
    });

    test('but only once a minute per chat', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      for (let i = 0; i < 5; i += 1) await run(sdk, messageUpdate({ update_id: 10 + i }), 404);
      assert.equal(sdk.apiCalls.length, 1);
      const adds = sdk.cacheCalls.filter((c) => c.op === 'add');
      assert.deepEqual(adds[0], { op: 'add', key: 'notice:off:4242', args: [1, { ttl: 60 }] });
    });

    test('and another chat is told as well', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 404);
      await run(sdk, messageUpdate({ message: { from: { ...USER, id: 5151 }, chat: { ...PRIVATE_CHAT, id: 5151 } } }), 404);
      assert.deepEqual(sdk.apiCalls.map((c) => c.params.chat_id), [4242, 5151]);
    });

    test('a button press is told too (the person is waiting for it)', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, callbackUpdate(), 404);
      assert.deepEqual(sdk.apiCalls, [{ method: 'sendMessage', params: { chat_id: CHAT, text: OFF_TEXT } }]);
    });

    test('a block is not answered', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, memberUpdate(), 404);
      assert.deepEqual(sdk.apiCalls, []);
    });
  });

  describe('5xx (the site is failing)', () => {
    for (const status of [500, 502, 503, 504, 599]) {
      test(`${status}: a message gets one apology, in the words agreed`, async (t) => {
        const output = recordConsole(t);
        const sdk = makeSdk();
        await run(sdk, messageUpdate(), status);
        assert.equal(ERROR_TEXT, 'Sorry, something went wrong. Please try again in a moment.');
        assert.deepEqual(sdk.apiCalls, [{ method: 'sendMessage', params: { chat_id: CHAT, text: ERROR_TEXT } }]);
        assert.equal(output(), `relay: gateway status ${status}`);
      });
    }

    test('at most once a minute per chat', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      for (let i = 0; i < 5; i += 1) await run(sdk, messageUpdate({ update_id: 10 + i }), 500);
      assert.equal(sdk.apiCalls.length, 1);
      const adds = sdk.cacheCalls.filter((c) => c.op === 'add');
      assert.deepEqual(adds[0], { op: 'add', key: 'notice:error:4242', args: [1, { ttl: 60 }] });
    });

    test('a button press or a block is not apologised to', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, callbackUpdate(), 500);
      await run(sdk, memberUpdate(), 500);
      assert.deepEqual(sdk.apiCalls, []);
    });

    test('switched-off and failing are two different notices', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 404);
      await run(sdk, messageUpdate(), 500);
      assert.deepEqual(sdk.apiCalls.map((c) => c.params.text), [OFF_TEXT, ERROR_TEXT]);
    });
  });

  describe('a 200 that is not the contract', () => {
    const broken = {
      'no actions': {},
      'actions that is not a list': { actions: 'sendMessage' },
      'actions that is an object': { actions: { method: 'sendMessage' } },
      'a list instead of an object': [say(CHAT)],
      'null': null,
    };
    for (const [name, body] of Object.entries(broken)) {
      test(`${name} is treated like a failure of the site`, async (t) => {
        const output = recordConsole(t);
        const sdk = makeSdk();
        await run(sdk, messageUpdate(), 200, body);
        assert.deepEqual(sdk.apiCalls, [{ method: 'sendMessage', params: { chat_id: CHAT, text: ERROR_TEXT } }]);
        assert.equal(output(), 'relay: gateway answer is not the contract');
      });
    }

    test('a body that is not JSON is too', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, new SyntaxError('Unexpected token < in JSON ' + TEXT));
      assert.deepEqual(sdk.apiCalls, [{ method: 'sendMessage', params: { chat_id: CHAT, text: ERROR_TEXT } }]);
      assert.equal(output(), 'relay: gateway answer unreadable SyntaxError');
    });
  });

  describe('no answer at all (a network failure)', () => {
    test('a message gets one apology, once a minute', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      sdk.fetchFails(new TypeError('fetch failed'));
      await relay(sdk, messageUpdate({ update_id: 1 }));
      await relay(sdk, messageUpdate({ update_id: 2 }));
      assert.deepEqual(sdk.apiCalls, [{ method: 'sendMessage', params: { chat_id: CHAT, text: ERROR_TEXT } }]);
      assert.equal(sdk.fetchCalls.length, 2, 'each update is one attempt');
      assert.equal(output(), 'relay: gateway unreachable TypeError\nrelay: gateway unreachable TypeError');
    });

    test('a button press or a block is not apologised to', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      sdk.fetchFails(new TypeError('fetch failed'));
      await relay(sdk, callbackUpdate());
      await relay(sdk, memberUpdate());
      assert.deepEqual(sdk.apiCalls, []);
    });
  });

  describe('the notice itself failing', () => {
    test('the person having blocked the bot is tolerated', async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk();
      sdk.failApi('sendMessage', new FakeBotApiError(403, 'Forbidden: bot was blocked by the user'));
      await run(sdk, messageUpdate(), 500);
      assert.equal(output(), 'relay: gateway status 500\nrelay: notice failed error BotApiError 403');
    });

    test('so is a notice counter that does not answer (no notice, no throw)', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      sdk.failCache('add', new Error('cache down'));
      await run(sdk, messageUpdate(), 500);
      assert.deepEqual(sdk.apiCalls, []);
    });
  });
});

// ---- 8. It never throws ---------------------------------------------------------------------------------

describe('relay() never throws', () => {
  test('whatever goes wrong inside it', async (t) => {
    const output = recordConsole(t);
    const breakers = [
      (sdk) => sdk.failKv(new Error('kv')),
      (sdk) => sdk.failCache('incr', 'a string'),
      (sdk) => sdk.failCache('add', null),
      (sdk) => sdk.failApi('sendMessage', undefined),
      (sdk) => sdk.fetchFails('rejected with a string'),
      (sdk) => {
        sdk.fetch = () => {
          throw new Error('synchronous');
        };
      },
      (sdk) => {
        sdk.fetch = async () => undefined;
      },
      (sdk) => {
        sdk.fetch = async () => ({ status: 200, json: async () => ({ actions: [{ get method() { throw new Error('getter'); } }] }) });
      },
    ];
    for (const breakIt of breakers) {
      const sdk = makeSdk();
      breakIt(sdk);
      for (const update of [messageUpdate(), callbackUpdate(), memberUpdate()]) await relay(sdk, update);
    }
    assert.notEqual(output(), '', 'what went wrong is logged, briefly');
  });
});

// ---- 9. What may never be logged ---------------------------------------------------------------------------

describe('what is written to the log', () => {
  test('never has the secret, the Authorization header, a message or a name, whatever fails', async (t) => {
    const output = recordConsole(t);
    const personal = messageUpdate();

    const scenarios = [
      (sdk) => sdk.respond(200, { actions: [say(CHAT, TEXT)] }),
      (sdk) => sdk.respond(200, { actions: [say(9999, TEXT), { method: 'banChatMember', params: { chat_id: CHAT, secret: SECRET } }] }),
      (sdk) => sdk.respond(401, { detail: SECRET }),
      (sdk) => sdk.respond(404),
      (sdk) => sdk.respond(500, { detail: TEXT }),
      (sdk) => sdk.respond(200, new SyntaxError(TEXT + SECRET)),
      (sdk) => sdk.respond(200, { actions: 'x' }),
      (sdk) => sdk.fetchFails(new Error(`connect failed to ${GATEWAY_URL} with Bearer ${SECRET} for ${TEXT}`)),
      (sdk) => {
        sdk.respond(200, { actions: [say(CHAT, TEXT)] });
        sdk.failApi('sendMessage', new FakeBotApiError(400, `Bad Request: ${TEXT} ${SECRET}`));
      },
      (sdk) => sdk.failCache('incr', new Error(TEXT + SECRET)),
      (sdk) => sdk.failKv(new Error(SECRET)),
    ];
    for (const scenario of scenarios) {
      const sdk = makeSdk();
      scenario(sdk);
      for (const update of [personal, callbackUpdate(), memberUpdate()]) await relay(sdk, update);
    }

    const log = output();
    assert.ok(log.length > 200, 'the recorder did record the failures');
    for (const secret of [SECRET, 'Bearer', 'Authorization', TEXT, '91234567', 'trestle', 'alex_t', 'Alex', 'Tan', GATEWAY_URL, 'tracker.example.org']) {
      assert.ok(!log.includes(secret), `the log must not contain ${JSON.stringify(secret)}`);
    }
  });

  test('every line is a short relay: code', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk();
    sdk.fetchFails(new Error('x'.repeat(5000)));
    await relay(sdk, messageUpdate());
    await relay(sdk, memberUpdate());
    for (const line of output().split('\n')) {
      assert.match(line, /^relay: [A-Za-z0-9 :?]{1,80}$/);
    }
  });
});
