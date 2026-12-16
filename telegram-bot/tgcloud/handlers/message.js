import { sdk } from '../lib/sdk.js';
import { relay } from '../lib/relay.js';

// The whole handler: every rule is in lib/relay.js. `ctx.update` is the raw Telegram Update.
export default async function (_payload, ctx) {
  await relay(sdk, ctx.update);
}
