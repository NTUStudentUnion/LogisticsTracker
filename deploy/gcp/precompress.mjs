// Writes a brotli (.br) and a gzip (.gz) copy beside every compressible file under a directory,
// keeping a copy only if it is smaller than the original. The Cloud Run image runs this over the
// built single-page app (`node precompress.mjs dist`); Django finds the copies and sends the best one
// the browser accepts (backend/apps/core/spa.py), so nothing is compressed while a request waits.
// Images and fonts (png, jpg, webp, woff2) are already compressed and are left alone.
//
// Plain Node, no dependencies: it runs in the image's node stage, after `yarn build`.

import { brotliCompressSync, constants, gzipSync } from "node:zlib";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { extname, join } from "node:path";

const COMPRESSIBLE = new Set([
  ".html", ".js", ".mjs", ".css", ".svg", ".json", ".map", ".txt", ".xml", ".webmanifest", ".ico",
]);
// Below this a copy saves nothing worth a second file.
const MIN_BYTES = 256;

const root = process.argv[2];
if (!root) {
  console.error("usage: node precompress.mjs <directory>");
  process.exit(2);
}

function* files(directory) {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) yield* files(path);
    else if (entry.isFile()) yield path;
  }
}

let originals = 0;
let written = 0;
let before = 0;
let best = 0;
for (const path of files(root)) {
  if (!COMPRESSIBLE.has(extname(path).toLowerCase())) continue;
  const data = readFileSync(path);
  if (data.length < MIN_BYTES) continue;
  originals += 1;
  before += data.length;
  const copies = [
    [".br", brotliCompressSync(data, {
      params: {
        [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
        [constants.BROTLI_PARAM_SIZE_HINT]: data.length,
      },
    })],
    [".gz", gzipSync(data, { level: 9 })],
  ];
  let smallest = data.length;
  for (const [suffix, packed] of copies) {
    if (packed.length >= data.length) continue;
    writeFileSync(path + suffix, packed);
    written += 1;
    if (suffix === ".br") smallest = packed.length;
  }
  best += smallest;
}

console.log(
  `precompress: ${originals} files, ${written} copies written; ` +
    `${before} bytes became ${best} as brotli`,
);
