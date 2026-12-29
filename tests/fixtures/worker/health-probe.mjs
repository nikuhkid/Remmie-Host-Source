// Offline test fixture. Addresses are reserved for examples.
// Fixed, read-only connectivity probe. This is not a remote desktop gateway.
const HOME_HEALTH = 'https://host.example.invalid/api/health';
const BUILD = 'fixture-probe-1';
const MAX_BYTES = 8192;

function reply(text, status = 200, extra = {}) {
  return new Response(`${text}\n\nProbe: ${BUILD}\nChecked: ${new Date().toISOString()}\n`, {
    status,
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Cache-Control': 'no-store, max-age=0',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      ...extra,
    },
  });
}

async function readHealth(response) {
  if (!response.body) throw Error('missing body');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let bytes = 0, text = '';
  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      bytes += part.value.byteLength;
      if (bytes > MAX_BYTES) throw Error('body limit');
      text += decoder.decode(part.value, {stream: true});
    }
    return JSON.parse(text + decoder.decode());
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function handleRequest(request, {fetcher = fetch, timeoutMs = 8000} = {}) {
  const path = new URL(request.url).pathname;
  if (request.method !== 'GET') return reply('METHOD NOT ALLOWED', 405, {Allow: 'GET'});
  if (path === '/') {
    return reply('GATEWAY OK\n\nYour browser reached the Cloudflare probe.\nOpen /health on this same address to test the connection from Cloudflare to home.');
  }
  if (path !== '/health') return reply('NOT FOUND', 404);

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const upstream = new URL(HOME_HEALTH);
  // A unique origin request and no-store response avoid cached health results.
  // Incoming URLs, headers, cookies and credentials are never forwarded.
  upstream.searchParams.set('probe', crypto.randomUUID());
  try {
    const response = await fetcher(upstream.href, {
      method: 'GET', headers: {Accept: 'application/json'},
      redirect: 'manual', signal: controller.signal, cache: 'no-store',
    });
    if (response.status !== 200) {
      await response.body?.cancel().catch(() => {});
      return reply(`HOME FAILED\n\nThe gateway is reachable, but home returned HTTP ${response.status}.`, 502);
    }
    let value;
    try { value = await readHealth(response); }
    catch (error) {
      if (controller.signal.aborted) throw error;
      return reply('HOME FAILED\n\nThe gateway received a response, but it was not the expected Remmie health response.', 502);
    }
    if (!value || value.service !== 'Remmie' || value.signaling !== 'ready') {
      return reply('HOME FAILED\n\nThe gateway received JSON, but Remmie did not report ready.', 502);
    }
    return reply('HOME OK\n\nYour browser reached Cloudflare, and Cloudflare received a fresh Remmie health response from home.\n\nThis confirms health-check access through the gateway. Desktop streaming is not part of this probe.');
  } catch {
    return controller.signal.aborted
      ? reply('HOME FAILED\n\nThe gateway is reachable, but its request to home timed out.', 504)
      : reply('HOME FAILED\n\nThe gateway is reachable, but it could not complete the HTTPS request to home.', 502);
  } finally {
    clearTimeout(timer);
  }
}

export default {fetch: request => handleRequest(request)};
