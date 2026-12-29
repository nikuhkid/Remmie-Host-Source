// Load the same connection module that the release viewer runs, with reserved origins.
import assert from 'node:assert/strict';
import fs from 'node:fs';

const read = path => fs.readFileSync(new URL('../' + path, import.meta.url), 'utf8');
const origins = JSON.parse(read('viewer-fallback.example.json'));
export const {homeOrigin, gatewayOrigin} = origins;

export function viewerSource(folder='viewer', configured=true) {
  const app = read(folder + '/app.js');
  const marker = '/* release fallback */ {}';
  assert.equal(app.split(marker).length, 2);
  return configured ? app.replace(marker, JSON.stringify(origins)) : app;
}

export function connections(app) {
  const start = app.indexOf('const RemmieConnections = (() => {');
  const end = app.indexOf('\n})();', start);
  assert(start >= 0 && end > start);
  return app.slice(start, end + 6);
}
