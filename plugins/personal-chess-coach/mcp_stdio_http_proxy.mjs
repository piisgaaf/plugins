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

// Persist session across requests (critical for Streamable HTTP)
let sessionId = null; // learned from upstream response header
let cookie = null; // optional fallback if upstream uses cookies
let currentHost = null; // the host of HOSTS chosen at initialize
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

function captureSessionFromResponse(resHeaders) {
  const sid = getHeader(resHeaders, "mcp-session-id");
  if (typeof sid === "string" && sid.length) {
    sessionId = sid;
    dlog("captured mcp-session-id:", sessionId);
  }

  // Some servers may set cookies; keep them if present
  // resHeaders["set-cookie"] can be string or array depending on Node version
  const setCookie = getHeader(resHeaders, "set-cookie");
  if (setCookie) {
    const raw = Array.isArray(setCookie) ? setCookie : [setCookie];
    cookie = raw.map((c) => String(c).split(";")[0].trim()).join("; ");
    dlog("captured cookie:", cookie);
  }
}

async function postJson(payload, host = currentHost) {
  const reqFn = USE_TLS ? httpsRequest : httpRequest;
  const body = JSON.stringify(payload);

  return await new Promise((resolve, reject) => {
    const headers = {
      "content-type": "application/json",
      "accept": "application/json",
      "content-length": Buffer.byteLength(body, "utf8"),
      "user-agent": "mcp-stdio-http-proxy/0.3",
      // Some frameworks behave better with explicit connection semantics
      "connection": "keep-alive",
    };

    // Streamable HTTP session continuity
    if (sessionId) headers["mcp-session-id"] = sessionId;
    if (cookie) headers["cookie"] = cookie;

    dlog("POST", `${USE_TLS ? "https" : "http"}://${host}:${PORT}${PATH}`, {
      hasSession: Boolean(sessionId),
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

        // The session comes with the initialize reply. Only that one sets it:
        // with requests running concurrently, a late reply of an old session
        // must not overwrite the one set up after it.
        if (payload?.method === "initialize") captureSessionFromResponse(res.headers);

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

function resetSession() {
  sessionId = null;
  cookie = null;
  currentHost = null;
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
  resetSession();
  const failures = [];

  for (const host of HOSTS) {
    let reason;
    try {
      const reply = await postJson(initMsg, host);
      let parsed = null;
      try {
        parsed = JSON.parse(reply.body);
      } catch {
        // reported below
      }

      if (reply.status < 200 || reply.status >= 300) reason = `HTTP ${reply.status}`;
      else if (!isJsonRpcResponse(parsed)) reason = "not a JSON-RPC response";
      else if (parsed.error) reason = `initialize error: ${parsed.error.message || "unknown"}`;
      else {
        currentHost = host;
        generation += 1;
        dlog("using host", host, "session", generation);
        return reply;
      }
    } catch (e) {
      reason = errorMessage(e);
    }

    dlog("host", host, "failed:", reason);
    failures.push({ host, error: reason });
    sessionId = null;
    cookie = null;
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
        await postJson({ jsonrpc: "2.0", method: "notifications/initialized" });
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

  try {
    let status, body;
    let seen = generation; // the session the last post used

    if (msg?.method === "initialize") {
      // Choose the host: the first in MCP_HTTP_HOST that answers.
      ({ status, body } = await initializeOnce(msg, false));
    } else {
      if (!currentHost || initializing) await reinitializeUpstream();

      seen = generation;
      try {
        ({ status, body } = await postJson(msg));
      } catch (e) {
        if (!isConnectionError(e)) throw e;
        // The chosen host went away: choose again, initialize there, retry once.
        dlog("Host", currentHost, "unreachable:", errorMessage(e), "- choosing a host again");
        await reinitializeUpstream(seen);
        seen = generation;
        ({ status, body } = await postJson(msg));
      }
    }

    // If session expired, reinitialize + retry once
    // Streamable HTTP often uses 404 for unknown/expired session.
    if (status === 404 && msg?.method !== "initialize") {
      dlog("Upstream returned 404; assuming expired session. Reinitializing...");
      await reinitializeUpstream(seen);
      seen = generation;
      ({ status, body } = await postJson(msg));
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
    if (isNotInitializedError(resp) && msg?.method !== "initialize") {
      dlog("Upstream reports not_initialized; reinitializing...");
      await reinitializeUpstream(seen);

      const retry = await postJson(msg);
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
  }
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

rl.on("close", () => process.exit(0));
