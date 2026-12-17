// Rate limits. Claude reaches this server from Anthropic's cloud, so many people share a few IP
// addresses: a per-IP limit alone would block everyone at once. So each connection gets its own
// session ID, signed with a secret key (SESSION_KEY), and is limited by that ID. A request with no
// valid session ID (in practice only the first "initialize" of each connection) is limited by IP.
// An overall cap stops one person who opens many sessions from taking the whole server.
// Cloudflare's limits are counted per Cloudflare location and are approximate (see their docs).

export interface Limits {
  SESSION_KEY?: string;      // secret: `wrangler secret put SESSION_KEY`; .dev.vars when local
  SESSION_LIMIT?: RateLimit; // per session: 60 requests a minute
  IP_LIMIT?: RateLimit;      // requests without a session, per IP: 60 a minute
  ALL_LIMIT?: RateLimit;     // everyone together: 600 a minute (per location)
}

const enc = new TextEncoder();
const b64url = (buf: ArrayBuffer | Uint8Array) =>
  btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64url = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

let keyCache: { secret: string; key: CryptoKey } | undefined;
async function hmacKey(secret: string): Promise<CryptoKey> {
  if (keyCache?.secret !== secret) {
    const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
    keyCache = { secret, key };
  }
  return keyCache.key;
}

/** How long a session ID stays valid. After that the connection is limited by IP, like a new one,
 *  until the client connects again. Long enough for any real chat. */
export const SESSION_MAX_AGE_S = 7 * 24 * 3600;

/** A new session ID: 16 random bytes, the time it was made, and a signature over both, so nobody
 *  can make up valid IDs or change the time. */
export async function newSessionId(secret: string, now = Date.now()): Promise<string> {
  const rand = b64url(crypto.getRandomValues(new Uint8Array(16)));
  const body = `${rand}.${Math.floor(now / 1000).toString(36)}`;
  const sig = await crypto.subtle.sign("HMAC", await hmacKey(secret), enc.encode(body));
  return `${body}.${b64url(sig)}`;
}

/** The ID if this server signed it and it hasn't expired, else undefined. */
export async function checkSessionId(secret: string, id: string | null, now = Date.now()): Promise<string | undefined> {
  if (!id || id.length > 120) return undefined;
  const m = /^([A-Za-z0-9_-]{22}\.([0-9a-z]{1,8}))\.([A-Za-z0-9_-]{43})$/.exec(id);
  if (!m) return undefined;
  const age = now / 1000 - parseInt(m[2], 36);
  if (age > SESSION_MAX_AGE_S || age < -300) return undefined; // expired, or made in the future
  const ok = await crypto.subtle.verify("HMAC", await hmacKey(secret), unb64url(m[3]), enc.encode(m[1]));
  return ok ? id : undefined;
}

/** Which limit was hit, if any. A missing binding (an older config) means no limit of that kind. */
export async function overLimit(env: Limits, session: string | undefined, ip: string): Promise<string | undefined> {
  if (env.ALL_LIMIT && !(await env.ALL_LIMIT.limit({ key: "all" })).success) return "the server is busy";
  if (session) {
    if (env.SESSION_LIMIT && !(await env.SESSION_LIMIT.limit({ key: session })).success) return "too many requests in this chat";
  } else if (env.IP_LIMIT && !(await env.IP_LIMIT.limit({ key: ip })).success) {
    return "too many new connections from your network";
  }
  return undefined;
}

export function tooMany(reason: string): Response {
  const body = { jsonrpc: "2.0", id: null,
    error: { code: -32000, message: `Rate limit: ${reason}. Please wait a minute and try again.` } };
  return new Response(JSON.stringify(body), { status: 429, headers: { "content-type": "application/json", "retry-after": "60" } });
}
