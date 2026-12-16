import { sdk } from '../lib/sdk.js';
import { relay } from '../lib/relay.js';

// The person blocked or unblocked the bot. The whole handler: every rule is in lib/relay.js.
export default async function (_payload, ctx) {
  await relay(sdk, ctx.update);
}
