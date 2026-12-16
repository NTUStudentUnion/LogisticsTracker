// Intentionally empty: this bot keeps no data in the database. Everything it remembers is in the two
// key-value stores, which need no schema: `kv` holds the gateway settings (lib/config.js) and `cache`
// holds the flood counters and the "once a minute" notices (lib/relay.js).
export {};
