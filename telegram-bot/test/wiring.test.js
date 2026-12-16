// What relay.test.js cannot reach: the handlers and the task as the platform loads them. They import 'sdk',
// which Node does not have, so this copies tgcloud/ next to a stub 'sdk' module (in a temporary directory)
// and runs the real files. It also checks, from the source, the rules the platform sets for a module:
// nothing but 'sdk' and relative imports that end in .js and stay inside tgcloud/, and none of what the
// runtime lacks.

import test, { before, after, describe } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { makeSdk, recordConsole, messageUpdate, callbackUpdate, memberUpdate, GATEWAY_URL, SECRET } from '../testing/fakes.js';

const SOURCE = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'tgcloud');

// The stub hands every call to whatever fake the current test put in globalThis.__fakeSdk.
const STUB_SDK = `
const fake = () => globalThis.__fakeSdk;
export const fetch = (...args) => fake().fetch(...args);
export const api = new Proxy({}, { get: (_target, method) => (...args) => fake().api[method](...args) });
export const kv = { get: (...args) => fake().kv.get(...args), set: (...args) => fake().kv.set(...args) };
export const cache = { incr: (...args) => fake().cache.incr(...args), add: (...args) => fake().cache.add(...args) };
export class BotApiError extends Error {}
`;

let root;

before(() => {
  root = fs.mkdtempSync(path.join(os.tmpdir(), 'tgbot-wiring-'));
  fs.cpSync(SOURCE, path.join(root, 'tgcloud'), { recursive: true });
  fs.writeFileSync(path.join(root, 'package.json'), '{"type":"module"}');
  const stub = path.join(root, 'node_modules', 'sdk');
  fs.mkdirSync(stub, { recursive: true });
  fs.writeFileSync(path.join(stub, 'package.json'), '{"name":"sdk","type":"module","exports":"./index.js"}');
  fs.writeFileSync(path.join(stub, 'index.js'), STUB_SDK);
});

after(() => {
  delete globalThis.__fakeSdk;
  fs.rmSync(root, { recursive: true, force: true });
});

const load = (...parts) => import(pathToFileURL(path.join(root, 'tgcloud', ...parts)).href);

describe('the handlers, as the platform calls them', () => {
  const cases = {
    message: () => messageUpdate(),
    callback_query: () => callbackUpdate(),
    my_chat_member: () => memberUpdate(),
  };

  for (const [name, build] of Object.entries(cases)) {
    test(`handlers/${name} hands ctx.update to the relay and nothing else`, async (t) => {
      recordConsole(t);
      const fake = makeSdk();
      fake.respond(200, { actions: [{ method: 'sendMessage', params: { chat_id: 4242, text: 'hi' } }] });
      globalThis.__fakeSdk = fake;

      const handler = (await load('handlers', `${name}.js`)).default;
      const update = build();
      const payload = update[name]; // what the platform passes first; the handler must not need it
      assert.equal(await handler(payload, { update }), undefined);

      assert.equal(fake.fetchCalls.length, 1);
      assert.equal(fake.fetchCalls[0].url, GATEWAY_URL);
      assert.equal(JSON.parse(fake.fetchCalls[0].options.body).update_id, update.update_id);
      assert.equal(fake.fetchCalls[0].options.headers.Authorization, 'Bearer ' + SECRET);
      assert.deepEqual(fake.apiCalls, [{ method: 'sendMessage', params: { chat_id: 4242, text: 'hi' } }]);
    });

    test(`handlers/${name} ignores an update that is not for it, without a word`, async (t) => {
      const output = recordConsole(t);
      const fake = makeSdk();
      globalThis.__fakeSdk = fake;
      const handler = (await load('handlers', `${name}.js`)).default;
      await handler({}, { update: { update_id: 1, poll: {} } });
      await handler({}, { update: undefined });
      assert.deepEqual(fake.fetchCalls, []);
      assert.equal(output(), '');
    });
  }
});

describe('the configure task, as the platform calls it', () => {
  test('stores the settings and answers with the address only', async (t) => {
    const output = recordConsole(t);
    const fake = makeSdk({ config: undefined });
    globalThis.__fakeSdk = fake;
    const configure = (await load('tasks', 'configure.js')).default;
    const result = await configure({ url: GATEWAY_URL, secret: SECRET }, { task: { name: 'configure' } });
    assert.deepEqual(result, { stored: true, url: GATEWAY_URL });
    assert.deepEqual(fake.kvData.get('gateway'), { url: GATEWAY_URL, secret: SECRET });
    assert.equal(output(), '');
  });

  test('rejects a bad address, so that `tgcloud run` fails', async (t) => {
    recordConsole(t);
    const fake = makeSdk({ config: undefined });
    globalThis.__fakeSdk = fake;
    const configure = (await load('tasks', 'configure.js')).default;
    await assert.rejects(configure({ url: 'http://x', secret: SECRET }, {}), /Invalid gateway settings/);
    assert.equal(fake.kvData.size, 0);
  });
});

describe('the project files', () => {
  const PROJECT = path.join(SOURCE, '..');
  const read = (name) => fs.readFileSync(path.join(PROJECT, name), 'utf8');

  test('package.json is private and has the CLI as its only (dev) dependency', () => {
    const pkg = JSON.parse(read('package.json'));
    assert.equal(pkg.private, true);
    assert.equal(pkg.type, 'module');
    assert.equal(pkg.dependencies, undefined, 'nothing from npm runs on Telegram, so nothing ships');
    assert.deepEqual(Object.keys(pkg.devDependencies), ['@tgcloud/cli']);
    assert.match(pkg.devDependencies['@tgcloud/cli'], /^\^0\.\d+\.\d+$/);
    assert.match(pkg.engines.node, /^>=\d+$/);
    assert.equal(pkg.scripts.test, 'node --test');
    assert.equal(pkg.scripts.deploy, 'tgcloud push');
  });

  test('tgcloud.jsonc is valid JSON: no static site and an explicitly empty set of schedules', () => {
    const config = JSON.parse(read('tgcloud.jsonc'));
    assert.equal(config.$schema, './node_modules/@tgcloud/cli/schema/tgcloud.json');
    assert.deepEqual(config.schedules, {});
    assert.ok(!('static' in config));
  });

  test('.gitignore keeps the CLI state and node_modules out of Git', () => {
    const lines = read('.gitignore').split('\n');
    assert.ok(lines.includes('.tgcloud/') && lines.includes('node_modules/'));
  });

  test('the lock file names the CLI at a version package.json allows', () => {
    const lock = JSON.parse(read('package-lock.json'));
    assert.match(lock.packages['node_modules/@tgcloud/cli'].version, /^0\.\d+\.\d+$/);
    const wanted = JSON.parse(read('package.json')).devDependencies['@tgcloud/cli'];
    assert.equal(lock.packages[''].devDependencies['@tgcloud/cli'], wanted);
  });
});

describe('the source, against the platform rules', () => {
  const files = [];
  (function walk(dir) {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else files.push(full);
    }
  })(SOURCE);
  const relative = (file) => path.relative(SOURCE, file).split(path.sep).join('/');
  const code = (file) => fs.readFileSync(file, 'utf8').replace(/^\s*\/\/.*$/gm, '');

  test('only the expected modules are deployed (a new handler would widen what Telegram sends)', () => {
    assert.deepEqual(files.map(relative).sort(), [
      'handlers/callback_query.js',
      'handlers/message.js',
      'handlers/my_chat_member.js',
      'lib/config.js',
      'lib/relay.js',
      'lib/sdk.js',
      'schema.js',
      'tasks/configure.js',
    ]);
  });

  test('every import is "sdk" or a relative path with .js that stays inside tgcloud/', () => {
    for (const file of files) {
      for (const [, specifier] of code(file).matchAll(/^\s*(?:import|export)\b[^;]*?\bfrom\s+'([^']+)'/gm)) {
        if (specifier === 'sdk') continue;
        assert.match(specifier, /^\.{1,2}\/.*\.js$/, `${relative(file)} imports ${specifier}`);
        const target = path.resolve(path.dirname(file), specifier);
        assert.ok(target.startsWith(SOURCE + path.sep), `${relative(file)} imports outside tgcloud/`);
        assert.ok(fs.existsSync(target), `${relative(file)} imports ${specifier}, which does not exist`);
      }
    }
  });

  test('the logic (relay.js, config.js) does not import the SDK: only sdk.js and the task do', () => {
    const importing = files.filter((file) => /from\s+'sdk'/.test(code(file))).map(relative).sort();
    assert.deepEqual(importing, ['lib/sdk.js', 'tasks/configure.js']);
  });

  test('uses nothing the runtime lacks (timers, require, process, Buffer, URL, crypto)', () => {
    const forbidden = /\b(setTimeout|setInterval|setImmediate|require|process|Buffer|URL|URLSearchParams|crypto|fs)\b(?!['"])/;
    for (const file of files) {
      const text = code(file).replace(/'[^'\n]*'|`[^`]*`/g, "''"); // not what is inside a string
      assert.doesNotMatch(text, forbidden, relative(file));
    }
  });

  test('every handler and task default-exports one function', () => {
    for (const file of files.filter((f) => /[\\/](handlers|tasks)[\\/]/.test(f))) {
      assert.match(code(file), /export default async function \(/, relative(file));
    }
  });
});
