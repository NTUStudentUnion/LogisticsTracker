// The one place that imports the platform's SDK. relay.js takes it as an argument instead, so that Node,
// which has no 'sdk' module, can test the relay with fakes. Named imports, because they are the form the
// documentation shows for 'sdk'.
import { api, fetch, kv, cache, BotApiError } from 'sdk';

export const sdk = { api, fetch, kv, cache, BotApiError };
