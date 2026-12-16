import { kv } from 'sdk';
import { saveGateway } from '../lib/config.js';

// Run once by an operator, never by the bot or a schedule:
//   npx tgcloud run tasks/configure '{ url: "https://<site>/api/telegram/gateway", secret: "..." }'
// It checks the settings and stores them in `kv` under "gateway". It returns the address, never the secret,
// and logs nothing. An invalid setting throws, so `tgcloud run` exits non-zero.
export default async function (input, _ctx) {
  return saveGateway(kv, input);
}
