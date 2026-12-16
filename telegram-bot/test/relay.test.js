import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  relay,
  minimise,
  validateActions,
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

const say = (chat_id, text = 'hello') => ({ method: 'sendMessage', params: { chat_id, text } });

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
  test('all four whitelisted methods run, in order, with the params the site gave', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    const actions = [
      { method: 'answerCallbackQuery', params: { callback_query_id: CALLBACK_ID, text: 'Done' } },
      { method: 'editMessageText', params: { chat_id: CHAT, message_id: 91, text: 'Confirmed', reply_markup: { inline_keyboard: [] } } },
      { method: 'sendMessage', params: { chat_id: CHAT, text: 'Your request is in.', parse_mode: 'HTML' } },
      { method: 'deleteMessage', params: { chat_id: CHAT, message_id: 91 } },
    ];
    await run(sdk, callbackUpdate(), 200, { actions });
    assert.deepEqual(sdk.apiCalls, actions);
  });

  test('no actions, no Bot API calls', async (t) => {
    recordConsole(t);
    const sdk = makeSdk();
    await run(sdk, messageUpdate(), 200, { actions: [] });
    assert.deepEqual(sdk.apiCalls, []);
  });

  describe('the whitelist', () => {
    const forbidden = [
      'banChatMember', 'sendDocument', 'sendPhoto', 'getMe', 'forwardMessage', 'copyMessage', 'setWebhook',
      'deleteWebhook', 'leaveChat', 'getUpdates', 'SendMessage', ' sendMessage', 'sendMessage ', 'sendMessage\n',
      'constructor', '__proto__', 'toString', 'hasOwnProperty', '',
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
    for (const method of ['sendMessage', 'editMessageText', 'deleteMessage']) {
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
          await run(sdk, messageUpdate(), 200, { actions: [{ method, params: { chat_id, message_id: 1, text: 'x' } }] });
          assert.deepEqual(sdk.apiCalls, []);
          assert.equal(output(), 'relay: actions refused 1');
        });
      }

      test(`runs ${method} for the chat the update came from`, async (t) => {
        recordConsole(t);
        const sdk = makeSdk();
        const action = { method, params: { chat_id: CHAT, message_id: 1, text: 'x' } };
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

    test('drops an edit of an inline message, whatever chat it names', async (t) => {
      recordConsole(t);
      const sdk = makeSdk();
      await run(sdk, messageUpdate(), 200, {
        actions: [{ method: 'editMessageText', params: { chat_id: CHAT, inline_message_id: 'abc', text: 'x' } }],
      });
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
    const context = { chatId: CHAT, callbackQueryId: CALLBACK_ID };

    test('splits what may run from what is refused', () => {
      const good = say(CHAT);
      const result = validateActions([good, say(1), { method: 'getMe', params: {} }], context);
      assert.deepEqual(result, { safe: [good], dropped: 2 });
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

  for (const status of [400, 403, 413, 429, 204, 302]) {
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
