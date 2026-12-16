// The gateway settings: where the site's gateway is and the secret that proves this bot to it.
//
// They live in `kv` under GATEWAY_KEY, never in the repository. An operator stores them once with the
// `configure` task; the relay reads them on every update. This module imports nothing from 'sdk' (the
// store is passed in), so Node can test it.

export const GATEWAY_KEY = 'gateway';

// https://<host>[:port][/prefix]/api/telegram/gateway. No user info, no query, no fragment, no trailing slash.
const GATEWAY_URL =
  /^https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(?::\d{1,5})?(?:\/[A-Za-z0-9._~-]+)*\/api\/telegram\/gateway$/;

// Visible ASCII only: a space, a newline or any other control character in a secret would end up in an
// Authorization header.
const SECRET = /^[\x21-\x7e]{32,512}$/;

// What backend/config/settings.py (`_SECRET_PLACEHOLDER`) treats as "not set".
const PLACEHOLDER = 'placeholder-not-a-secret';

function isRecord(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// Why `value` is not a usable setting, or null when it is. The reasons are fixed texts: they never repeat
// any part of the value (it holds the secret).
export function gatewayProblem(value) {
  if (!isRecord(value)) return 'the settings must be an object with url and secret';
  if (Object.keys(value).some((key) => key !== 'url' && key !== 'secret')) {
    return 'only url and secret are accepted';
  }
  if (typeof value.url !== 'string' || value.url.length > 2048 || !GATEWAY_URL.test(value.url)) {
    return 'url must be https://<site>/api/telegram/gateway';
  }
  if (typeof value.secret !== 'string' || !SECRET.test(value.secret)) {
    return 'secret must be 32 to 512 visible characters without spaces';
  }
  // Terraform fills the site's empty secret with a public placeholder so that a Cloud Run revision can start,
  // and the site reads anything starting like that as "not set". Storing it here would make the bot send a
  // secret every sender can read in the repository.
  if (value.secret.startsWith(PLACEHOLDER)) {
    return 'secret is the deployment placeholder, not a secret: use the value generated for the site';
  }
  return null;
}

// What the `configure` task does. Returns the address it stored, never the secret.
export async function saveGateway(kv, input) {
  const problem = gatewayProblem(input);
  if (problem) throw new Error('Invalid gateway settings: ' + problem);
  await kv.set(GATEWAY_KEY, { url: input.url, secret: input.secret });
  return { stored: true, url: input.url };
}
