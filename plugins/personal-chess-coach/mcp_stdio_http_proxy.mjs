#!/usr/bin/env node
import readline from "node:readline";
import { request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";
import dns from "node:dns";

// Try IPv4 addresses first: on Windows, mDNS names like chesspi.local often
// also resolve to an IPv6 address that doesn't answer, and Node then hangs
// until the timeout instead of falling back to IPv4.
dns.setDefaultResultOrder("ipv4first");

// MCP_HTTP_HOST is one host or a comma-separated list, tried in order at
// initialize; the first that answers is used for the session. With
// "127.0.0.1,chesspi.local" a server on this machine wins and the Pis are the
// fallback. Port, TLS and path apply to every host.
const HOSTS = (process.env.MCP_HTTP_HOST ?? "")
  .split(",")
  .map((h) => h.trim())
  .filter(Boolean);
if (HOSTS.length === 0) HOSTS.push("127.0.0.1");
const PORT = Number(process.env.MCP_HTTP_PORT ?? "4000");
const PATH = process.env.MCP_HTTP_PATH ?? "/mcp"; // StreamableHTTP default endpoint is usually /mcp
const USE_TLS = process.env.MCP_HTTP_TLS === "1";
const TIMEOUT_MS = Number(process.env.MCP_HTTP_TIMEOUT_MS ?? "30000");
// The server handles one request per MCP session at a time and queues the
// rest (anubis_mcp; TD06 in docs/architecture.md). Requests sent together are
// spread over up to this many sessions on the chosen host, opened only when
// every open session is busy. 1 keeps a single session.
const MAX_SESSIONS = Math.max(1, Math.floor(Number(process.env.MCP_HTTP_SESSIONS ?? "4")) || 1);

// Optional: enable verbose proxy logging to stderr
const DEBUG = process.env.MCP_PROXY_DEBUG === "1";

function log(...args) {
  console.error("[mcp-proxy]", ...args);
}
function dlog(...args) {
  if (DEBUG) console.error("[mcp-proxy][debug]", ...args);
}

function writeJson(obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
}

function jsonRpcError(id, code, message, data) {
  const err = { code, message };
  if (data !== undefined) err.data = data;
  writeJson({ jsonrpc: "2.0", id, error: err });
}

// The sessions on the chosen host: { id, cookie, inFlight, renewing }, each
// set up with the client's initialize request. pool[0] is the one set up at
// the client's initialize (and after a new host is chosen); the others are
// opened when needed. Tasks live in the session that created them, so
// task-augmented tools/call and tasks/* always use pool[0].
let pool = [];
let currentHost = null; // the host of HOSTS chosen at initialize
let opening = null; // the promise of the extra session being opened, if any
const sessionOfRequest = new Map(); // request id -> session, while in flight
let bridgeInitId = 0;
// Messages are handled concurrently: Claude calls several tools at once, and
// each may be an engine search of seconds, so they must reach the server
// together, or its workers are used one at a time. Only choosing a host and
// (re)initializing happen once at a time: `initializing` is the promise of
// the one running, which every request that needs a session waits for, and
// `generation` counts the sessions set up, so that requests that fail at the
// same time because the host went away start one new session, not one each.
let initializing = null;
let generation = 0;

// Remember how the client initialized us so we can re-init upstream
let lastInitializeRequest = null;           // JSON-RPC "initialize" request from client
let sawClientInitializedNotification = false; // whether client already sent notifications/initialized

function getHeader(resHeaders, name) {
  // Node lowercases header keys, but be defensive
  const key = name.toLowerCase();
  return resHeaders[key] ?? resHeaders[name] ?? resHeaders[name.toUpperCase()];
}

// The session id (and cookies, if the server sets any) of an initialize reply.
function sessionFromHeaders(resHeaders) {
  const sid = getHeader(resHeaders, "mcp-session-id");
  const id = typeof sid === "string" && sid.length ? sid : null;

  // resHeaders["set-cookie"] can be string or array depending on Node version
  const setCookie = getHeader(resHeaders, "set-cookie");
  let cookie = null;
  if (setCookie) {
    const raw = Array.isArray(setCookie) ? setCookie : [setCookie];
    cookie = raw.map((c) => String(c).split(";")[0].trim()).join("; ");
  }
  dlog("captured mcp-session-id:", id);
  return { id, cookie };
}

// POSTs `payload` to `host` within `session` (null for an initialize, which
// starts one).
async function postJson(payload, session, host = currentHost) {
  const reqFn = USE_TLS ? httpsRequest : httpRequest;
  const body = JSON.stringify(payload);

  return await new Promise((resolve, reject) => {
    const headers = {
      "content-type": "application/json",
      "accept": "application/json",
      "content-length": Buffer.byteLength(body, "utf8"),
      "user-agent": "mcp-stdio-http-proxy/0.4",
      // Some frameworks behave better with explicit connection semantics
      "connection": "keep-alive",
    };

    // Streamable HTTP session continuity
    if (session?.id) headers["mcp-session-id"] = session.id;
    if (session?.cookie) headers["cookie"] = session.cookie;

    dlog("POST", `${USE_TLS ? "https" : "http"}://${host}:${PORT}${PATH}`, {
      session: session?.id,
      method: payload?.method,
      id: payload?.id,
    });

    // `timeout` here, not only req.setTimeout below: it replaces the default
    // agent's 5 s socket timeout (Node 20+), which otherwise fires while a slow
    // name lookup is still running (a .local name on macOS that nobody answers
    // over mDNS takes ~5 s) and aborts the request through the handler below.
    const req = reqFn(
      { method: "POST", hostname: host, port: PORT, path: PATH, headers, timeout: TIMEOUT_MS },
      (res) => {
        let data = "";
        res.setEncoding("utf8");

        res.on("data", (chunk) => (data += chunk));
        res.on("end", () => {
          const status = res.statusCode ?? 0;
          resolve({ status, body: data, headers: res.headers });
        });
      }
    );

    req.setTimeout(TIMEOUT_MS, () => {
      req.destroy(new Error(`HTTP timeout after ${TIMEOUT_MS}ms`));
    });

    req.on("error", reject);
    req.end(body);
  });
}

function isJsonRpcResponse(resp) {
  return resp && typeof resp === "object" && resp.jsonrpc === "2.0" && ("result" in resp || "error" in resp) && "id" in resp;
}

function isNotInitializedError(resp) {
  // Your Elixir server emits: message: "Server not initialized", reason: "not_initialized"
  return Boolean(
    resp &&
      resp.error &&
      (
        resp.error?.message?.includes("Server not initialized") ||
        resp.error?.data?.reason === "not_initialized" ||
        resp.error?.data?.message?.includes("Server not initialized")
      )
  );
}

function resetPool() {
  pool = [];
  currentHost = null;
}

// Whether `reply` (from postJson) is a successful JSON-RPC result; else why not.
function initializeFailure(reply) {
  let parsed = null;
  try {
    parsed = JSON.parse(reply.body);
  } catch {
    // reported below
  }
  if (reply.status < 200 || reply.status >= 300) return `HTTP ${reply.status}`;
  if (!isJsonRpcResponse(parsed)) return "not a JSON-RPC response";
  if (parsed.error) return `initialize error: ${parsed.error.message || "unknown"}`;
  return null;
}

// Errors that mean the host could not be reached (or dropped the
// connection), so another host may be tried. A timeout is not one of them:
// the request may still be running on the server.
const CONNECTION_ERRORS = new Set([
  "ECONNREFUSED",
  "ECONNRESET",
  "EHOSTUNREACH",
  "ENETUNREACH",
  "EHOSTDOWN",
  "EADDRNOTAVAIL",
  "ENOTFOUND",
  "EAI_AGAIN",
]);

function isConnectionError(e) {
  // With several addresses for one name, Node reports an AggregateError.
  const codes = [e?.code, ...(e?.errors ?? []).map((x) => x?.code)];
  return codes.some((code) => CONNECTION_ERRORS.has(code));
}

function errorMessage(e) {
  if (e?.message) return String(e.message);
  if (e?.errors?.length) return e.errors.map((x) => String(x?.message ?? x)).join(", ");
  return String(e?.code ?? e);
}

// Sends `initMsg` to each host in turn and keeps the first that answers it
// with a JSON-RPC result. Returns that host's reply; throws an error with
// `hosts` (each host and why it failed) when none does.
async function selectHost(initMsg) {
  resetPool();
  const failures = [];

  for (const host of HOSTS) {
    let reason;
    try {
      const reply = await postJson(initMsg, null, host);
      reason = initializeFailure(reply);
      if (!reason) {
        pool = [{ ...sessionFromHeaders(reply.headers), inFlight: 0, renewing: null }];
        currentHost = host;
        generation += 1;
        dlog("using host", host, "generation", generation);
        return reply;
      }
    } catch (e) {
      reason = errorMessage(e);
    }

    dlog("host", host, "failed:", reason);
    failures.push({ host, error: reason });
  }

  const err = new Error(
    "No host answered: " + failures.map((f) => `${f.host} (${f.error})`).join("; ")
  );
  err.hosts = failures;
  throw err;
}

// Chooses a host and initializes there with `initMsg`, unless that is
// already running: then it returns the running one's promise. With `notify`,
// notifications/initialized follows if the client sent it earlier (the
// client's lifecycle, replayed on a new session).
function initializeOnce(initMsg, notify) {
  if (!initializing) {
    initializing = (async () => {
      const reply = await selectHost(initMsg);
      if (notify && sawClientInitializedNotification) {
        await postJson({ jsonrpc: "2.0", method: "notifications/initialized" }, pool[0]);
      }
      return reply;
    })().finally(() => {
      initializing = null;
    });
  }
  return initializing;
}

// Sets up a new session with the client's cached initialize request. With
// `seenGeneration` (the session a failed request used), nothing is done when
// another request has already set up a newer one: the caller just retries.
async function reinitializeUpstream(seenGeneration) {
  if (seenGeneration !== undefined && seenGeneration !== generation) return;
  if (initializing) {
    await initializing;
    return;
  }
  if (!lastInitializeRequest) {
    throw new Error("Cannot reinitialize: no cached initialize request from client yet");
  }
  await initializeOnce(lastInitializeRequest, true);
}

// Initializes a new session on the current host with the client's cached
// initialize request (under an id of the bridge's own: the reply never
// reaches the client) and replays notifications/initialized. Returns its id
// and cookie; throws when the host refuses.
async function initializeSession() {
  if (!lastInitializeRequest) {
    throw new Error("Cannot open a session: no cached initialize request from client yet");
  }
  bridgeInitId += 1;
  const initMsg = { ...lastInitializeRequest, id: `bridge-init-${bridgeInitId}` };
  const reply = await postJson(initMsg, null);
  const failure = initializeFailure(reply);
  if (failure) throw new Error(`Cannot open a session: ${failure}`);
  const fresh = sessionFromHeaders(reply.headers);
  if (sawClientInitializedNotification) {
    await postJson({ jsonrpc: "2.0", method: "notifications/initialized" }, fresh);
  }
  return fresh;
}

// Opens one more session, unless that is already running; claims it for the
// caller (inFlight 1). Returns null when it cannot be opened, or when a new
// host was chosen meanwhile.
function openSession() {
  if (!opening) {
    const seen = generation;
    opening = (async () => {
      try {
        const fresh = await initializeSession();
        if (seen !== generation) return null;
        const session = { ...fresh, inFlight: 1, renewing: null };
        pool.push(session);
        dlog("opened session", pool.length, "of", MAX_SESSIONS);
        return session;
      } catch (e) {
        dlog("could not open a session:", errorMessage(e));
        return null;
      }
    })().finally(() => {
      opening = null;
    });
    return opening;
  }
  return null;
}

// Sets up `session` again in place, after the server forgot it (HTTP 404 or
// "not initialized"). `staleId` is the id the failed request used: when
// another request has already renewed the session, nothing is done.
async function renewSession(session, staleId) {
  if (session.id !== staleId) return;
  if (!session.renewing) {
    session.renewing = (async () => {
      const fresh = await initializeSession();
      session.id = fresh.id;
      session.cookie = fresh.cookie;
    })().finally(() => {
      session.renewing = null;
    });
  }
  await session.renewing;
}

function isPinned(msg) {
  return (
    msg?.method?.startsWith("tasks/") ||
    (msg?.method === "tools/call" && msg?.params?.task !== undefined)
  );
}

// Chooses the session for `msg` and counts it as in flight there (release it
// with releaseSession). Tasks: pool[0]. A cancellation: the session running
// that request. Other notifications: pool[0]. Requests: the least busy
// session, or a new one when all are busy and the pool may grow.
async function acquireSession(msg) {
  for (;;) {
    if (initializing) await initializing.catch(() => {});
    if (pool.length === 0) throw new Error("No session with the server");

    let session;
    const hasId = Object.prototype.hasOwnProperty.call(msg, "id");
    if (msg?.method === "notifications/cancelled") {
      session = sessionOfRequest.get(msg?.params?.requestId) ?? pool[0];
    } else if (isPinned(msg) || !hasId) {
      session = pool[0];
    } else {
      session = pool.reduce((best, s) => (s.inFlight < best.inFlight ? s : best), pool[0]);
      if (session.inFlight > 0 && pool.length < MAX_SESSIONS) {
        if (opening) {
          await opening.catch(() => {});
          continue;
        }
        const opened = await openSession();
        if (opened) {
          if (hasId) sessionOfRequest.set(msg.id, opened);
          return opened;
        }
        if (pool.length === 0) continue;
        session = pool.reduce((best, s) => (s.inFlight < best.inFlight ? s : best), pool[0]);
      }
    }

    session.inFlight += 1;
    if (hasId) sessionOfRequest.set(msg.id, session);
    return session;
  }
}

function releaseSession(msg, session) {
  session.inFlight -= 1;
  if (Object.prototype.hasOwnProperty.call(msg, "id") && sessionOfRequest.get(msg.id) === session) {
    sessionOfRequest.delete(msg.id);
  }
}

async function handleIncoming(msg) {
  // Cache lifecycle messages so we can re-init upstream later
  if (msg?.method === "initialize") {
    lastInitializeRequest = msg;
  }
  if (msg?.method === "notifications/initialized") {
    sawClientInitializedNotification = true;
  }

  const hasId = Object.prototype.hasOwnProperty.call(msg, "id");
  const id = msg.id;

  let session = null;
  try {
    let status, body;

    if (msg?.method === "initialize") {
      // Choose the host: the first in MCP_HTTP_HOST that answers.
      ({ status, body } = await initializeOnce(msg, false));
    } else {
      if (!currentHost || initializing) await reinitializeUpstream();

      session = await acquireSession(msg);
      const seen = generation;
      try {
        ({ status, body } = await postJson(msg, session));
      } catch (e) {
        if (!isConnectionError(e)) throw e;
        // The chosen host went away: choose again, initialize there, retry once.
        dlog("Host", currentHost, "unreachable:", errorMessage(e), "- choosing a host again");
        releaseSession(msg, session);
        session = null;
        await reinitializeUpstream(seen);
        session = await acquireSession(msg);
        ({ status, body } = await postJson(msg, session));
      }
    }

    // If session expired, set it up again + retry once
    // Streamable HTTP often uses 404 for unknown/expired session.
    if (status === 404 && session) {
      dlog("Upstream returned 404; assuming expired session. Setting it up again...");
      await renewSession(session, session.id);
      ({ status, body } = await postJson(msg, session));
    }

    // Notifications (no id): do not emit a response on stdout
    if (!hasId) return;

    if (status < 200 || status >= 300) {
      return jsonRpcError(id, -32603, "Upstream HTTP error", {
        status,
        snippet: (body || "").slice(0, 800),
      });
    }

    if (!body || !body.trim()) {
      return jsonRpcError(id, -32603, "Upstream returned empty body for request");
    }

    let resp;
    try {
      resp = JSON.parse(body);
    } catch {
      return jsonRpcError(id, -32603, "Upstream returned invalid JSON", {
        snippet: body.slice(0, 800),
      });
    }

    // If upstream reports not_initialized, reset + reinit + retry once
    if (isNotInitializedError(resp) && session) {
      dlog("Upstream reports not_initialized; setting the session up again...");
      await renewSession(session, session.id);

      const retry = await postJson(msg, session);
      status = retry.status;
      body = retry.body;

      if (status < 200 || status >= 300) {
        return jsonRpcError(id, -32603, "Upstream HTTP error after reinit", {
          status,
          snippet: (body || "").slice(0, 800),
        });
      }

      try {
        resp = JSON.parse(body);
      } catch {
        return jsonRpcError(id, -32603, "Upstream returned invalid JSON after reinit", {
          snippet: (body || "").slice(0, 800),
        });
      }
    }

    // Upstream might return an error object with a different id shape; force id to match request.
    // Claude expects the response id to match the request id.
    if (!isJsonRpcResponse(resp)) {
      return jsonRpcError(id, -32603, "Upstream returned non-JSON-RPC response", {
        snippet: JSON.stringify(resp).slice(0, 800),
      });
    }

    resp.id = id;
    resp.jsonrpc = "2.0";
    writeJson(resp);
  } catch (e) {
    if (hasId) {
      const data = { message: errorMessage(e) };
      if (e?.hosts) data.hosts = e.hosts;
      jsonRpcError(id, -32603, "Proxy/upstream error", data);
    } else {
      log("Notification forward failed:", errorMessage(e));
    }
  } finally {
    if (session) releaseSession(msg, session);
  }
}

// Ends every session (DELETE), so the server does not keep them until its
// idle timeout. Waits at most a second.
async function deleteSessions() {
  const reqFn = USE_TLS ? httpsRequest : httpRequest;
  const ends = pool
    .filter((s) => s.id)
    .map(
      (s) =>
        new Promise((resolve) => {
          const headers = { "mcp-session-id": s.id };
          if (s.cookie) headers["cookie"] = s.cookie;
          const req = reqFn(
            { method: "DELETE", hostname: currentHost, port: PORT, path: PATH, headers, timeout: 1000 },
            (res) => {
              res.resume();
              res.on("end", resolve);
            }
          );
          req.on("timeout", () => req.destroy());
          req.on("error", resolve);
          req.end();
        })
    );
  await Promise.race([Promise.allSettled(ends), new Promise((r) => setTimeout(r, 1000))]);
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });

rl.on("line", (line) => {
  const s = line.trim();
  if (!s) return;

  let msg;
  try {
    msg = JSON.parse(s);
  } catch {
    log("Bad JSON from client:", s.slice(0, 200));
    return;
  }

  // Not awaited: each message runs on its own (see `initializing` above).
  handleIncoming(msg).catch((e) => log("Error:", String(e?.message ?? e)));
});

rl.on("close", () => {
  deleteSessions().finally(() => process.exit(0));
});
