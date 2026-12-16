import test, { describe } from 'node:test';
import assert from 'node:assert/strict';

import { gatewayProblem, saveGateway, GATEWAY_KEY } from '../tgcloud/lib/config.js';
import { makeSdk, recordConsole, GATEWAY_URL, SECRET } from '../testing/fakes.js';

describe('the gateway settings', () => {
  test('are kept under "gateway"', () => {
    assert.equal(GATEWAY_KEY, 'gateway');
  });

  const good = [
    GATEWAY_URL,
    'https://logistics.ntusu.org/api/telegram/gateway',
    'https://tracker-123.a.run.app/api/telegram/gateway',
    'https://tracker.example.org:8443/api/telegram/gateway',
    'https://tracker.example.org/prefix/api/telegram/gateway',
    'https://localhost/api/telegram/gateway',
  ];
  for (const url of good) {
    test(`accept ${url}`, () => {
      assert.equal(gatewayProblem({ url, secret: SECRET }), null);
    });
  }

  const badUrls = {
    'a plain http address': 'http://tracker.example.org/api/telegram/gateway',
    'no scheme': 'tracker.example.org/api/telegram/gateway',
    'another scheme': 'ftp://tracker.example.org/api/telegram/gateway',
    'another path': 'https://tracker.example.org/api/telegram/other',
    'the path without the api prefix': 'https://tracker.example.org/telegram/gateway',
    'a trailing slash': GATEWAY_URL + '/',
    'a query': GATEWAY_URL + '?a=1',
    'a fragment': GATEWAY_URL + '#x',
    'user info': 'https://user:pass@tracker.example.org/api/telegram/gateway',
    'a missing host': 'https:///api/telegram/gateway',
    'a space': 'https://tracker.example.org /api/telegram/gateway',
    'a line break': 'https://tracker.example.org/api/telegram/gateway\n',
    'a path that only ends alike': 'https://tracker.example.org/evilapi/telegram/gateway',
    'a host that continues into the path': 'https://tracker.example.org.evil/x/api/telegram/gateway/..',
    'an empty string': '',
    'a very long host': 'https://' + 'a'.repeat(3000) + '.example.org/api/telegram/gateway',
    'a very long path': 'https://tracker.example.org/' + 'a/'.repeat(1500) + 'api/telegram/gateway',
    'a number': 5,
    'nothing': undefined,
    'null': null,
  };
  for (const [name, url] of Object.entries(badUrls)) {
    test(`refuse ${name}`, () => {
      assert.match(gatewayProblem({ url, secret: SECRET }), /^url must be https:\/\//);
    });
  }

  const badSecrets = {
    'too short (31 characters)': 'a'.repeat(31),
    'too long (513 characters)': 'a'.repeat(513),
    'with a space': 'a'.repeat(20) + ' ' + 'a'.repeat(20),
    'with a tab': 'a'.repeat(20) + '\t' + 'a'.repeat(20),
    'with a line break': 'a'.repeat(40) + '\n',
    'with a carriage return': 'a'.repeat(40) + '\r',
    'with a non-ASCII letter': 'a'.repeat(40) + '\u00e9',
    'empty': '',
    'a number': 12345,
    'nothing': undefined,
    'null': null,
  };
  for (const [name, secret] of Object.entries(badSecrets)) {
    test(`refuse a secret that is ${name}`, () => {
      assert.match(gatewayProblem({ url: GATEWAY_URL, secret }), /^secret must be /);
    });
  }

  test('accept a secret of exactly 32 and of 512 characters, and one with punctuation', () => {
    for (const secret of ['a'.repeat(32), 'b'.repeat(512), 'Ab3-_.~+/=Ab3-_.~+/=Ab3-_.~+/=Ab3-_.~+/=!']) {
      assert.equal(gatewayProblem({ url: GATEWAY_URL, secret }), null);
    }
  });

  for (const [name, value] of Object.entries({
    'a string': SECRET,
    'an array': [GATEWAY_URL, SECRET],
    'null': null,
    'undefined': undefined,
    'a number': 5,
  })) {
    test(`refuse ${name} instead of an object`, () => {
      assert.match(gatewayProblem(value), /^the settings must be an object/);
    });
  }

  test('refuse any key but url and secret', () => {
    assert.equal(gatewayProblem({ url: GATEWAY_URL, secret: SECRET, token: 'x' }), 'only url and secret are accepted');
  });

  test('never repeat the value in the reason', () => {
    const reasons = [
      gatewayProblem({ url: GATEWAY_URL, secret: 'short-secret' }),
      gatewayProblem({ url: 'http://x/' + SECRET, secret: SECRET }),
      gatewayProblem({ url: GATEWAY_URL, secret: SECRET, [SECRET]: 1 }),
      gatewayProblem(SECRET),
    ];
    for (const reason of reasons) {
      assert.ok(reason);
      assert.ok(!reason.includes(SECRET) && !reason.includes('short-secret'));
    }
  });
});

describe('the configure task (saveGateway)', () => {
  test('stores url and secret under "gateway" and returns only the address', async (t) => {
    const output = recordConsole(t);
    const sdk = makeSdk({ config: undefined });
    const result = await saveGateway(sdk.kv, { url: GATEWAY_URL, secret: SECRET });
    assert.deepEqual(sdk.kvData.get('gateway'), { url: GATEWAY_URL, secret: SECRET });
    assert.deepEqual(result, { stored: true, url: GATEWAY_URL });
    assert.ok(!JSON.stringify(result).includes(SECRET));
    assert.equal(output(), '', 'it logs nothing');
  });

  test('stores only the two settings, even when given more', async () => {
    const sdk = makeSdk({ config: undefined });
    await assert.rejects(saveGateway(sdk.kv, { url: GATEWAY_URL, secret: SECRET, extra: 'x' }));
    assert.equal(sdk.kvData.size, 0);
  });

  test('replaces what was stored (how a secret is rotated)', async () => {
    const sdk = makeSdk();
    const next = 'N'.repeat(40);
    await saveGateway(sdk.kv, { url: GATEWAY_URL, secret: next });
    assert.deepEqual(sdk.kvData.get('gateway'), { url: GATEWAY_URL, secret: next });
  });

  const invalid = {
    'a plain http address': { url: 'http://tracker.example.org/api/telegram/gateway', secret: SECRET },
    'a short secret': { url: GATEWAY_URL, secret: 'short' },
    'no secret': { url: GATEWAY_URL },
    'no url': { secret: SECRET },
    'a string': SECRET,
    'nothing': undefined,
  };
  for (const [name, input] of Object.entries(invalid)) {
    test(`refuses ${name}: it throws, stores nothing and never shows the secret`, async (t) => {
      const output = recordConsole(t);
      const sdk = makeSdk({ config: undefined });
      await assert.rejects(saveGateway(sdk.kv, input), (error) => {
        assert.match(error.message, /^Invalid gateway settings: /);
        assert.ok(!error.message.includes(SECRET));
        return true;
      });
      assert.equal(sdk.kvData.size, 0);
      assert.equal(output(), '');
    });
  }

  test('does not touch the settings that were stored when the new ones are refused', async () => {
    const sdk = makeSdk();
    await assert.rejects(saveGateway(sdk.kv, { url: 'http://x', secret: 'y' }));
    assert.deepEqual(sdk.kvData.get('gateway'), { url: GATEWAY_URL, secret: SECRET });
  });
});
