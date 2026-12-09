// JustPressDownload (JPD) Background Service Worker / Event Page (Chromium MV3 & Firefox MV3)
if (typeof globalThis !== "undefined" && !globalThis.jpdExt && typeof importScripts === "function") {
  try {
    importScripts("compat.js");
  } catch (e) {}
}

const _extRaw =
  (typeof globalThis !== "undefined" && globalThis.jpdExt && globalThis.jpdExt.raw) ||
  (typeof browser !== "undefined" ? browser : (typeof chrome !== "undefined" ? chrome : null));
const _jpdExt = (typeof globalThis !== "undefined" && globalThis.jpdExt) || null;

const LOCAL_SERVER_URL = "http://127.0.0.1:19900";
const NATIVE_HOST = "com.justpressdownload.host";
const NATIVE_TOKEN_TIMEOUT_MS = 3500;
const PING_PROOF_TIMEOUT_MS = 1500;
const RULES_FETCH_TIMEOUT_MS = 450;
const RULES_FRESH_TTL_MS = 250;
const RULES_OFFLINE_BACKOFF_MS = 2000;
const IPC_POST_TIMEOUT_MS = 3000;
const DISPATCH_FALLBACK_TIMEOUT_MS = 8500;

// === BEGIN_GENERATED_DEFAULT_FILE_TYPES ===
// Auto-generated from jpd_core/rules.py — DO NOT EDIT MANUALLY.
const DEFAULT_FILE_TYPE_PATTERNS = ["3gp", "7z", "aac", "ace", "aif", "arj", "asf", "avi", "bin", "bz2", "exe", "gz", "gzip", "img", "iso", "lzh", "m4a", "m4v", "mkv", "mov", "mp3", "mp4", "mpa", "mpe", "mpeg", "mpg", "msi", "msu", "ogg", "ogv", "pdf", "plj", "pps", "ppt", "pptx", "qt", "r0*", "r1*", "ra", "rar", "rpm", "sea", "sit", "sitx", "tar", "tif", "tiff", "txt", "wav", "wma", "wmv", "z", "zip"];
const DEFAULT_EXCEPTION_PATTERNS = ["*.speedtest.net", "*.fast.com"];
const INTERCEPT_EXTENSIONS = new Set(DEFAULT_FILE_TYPE_PATTERNS.filter((p) => !/[*?\[\]]/.test(p)));
// === END_GENERATED_DEFAULT_FILE_TYPES ===

// Cached per-browser HMAC IPC token, server-ownership proof key, and desktop rules obtained via Native Messaging / `/api/rules`
let cachedIpcToken = "";
let cachedProofKeyHex = "";
let inFlightTokenPromise = null;
let inFlightRulesPromise = null;
let lastRulesFetchedAt = 0;
let lastRulesOfflineAt = 0;
let lastRulesSkipReason = "";
let syncedFileTypePatterns = null;
let syncedExceptionPatterns = [...DEFAULT_EXCEPTION_PATTERNS];

function normalizeFileTypeToken(tok) {
  const raw = String(tok || "").trim();
  if (!raw || raw.includes("://") || raw.includes("/") || raw.includes("\\") || raw.includes(":")) return "";
  let t = raw.toLowerCase();
  if (t.startsWith("*.")) t = t.slice(2);
  else if (t.startsWith(".")) t = t.slice(1);
  if (!t || !/[a-z0-9]/i.test(t) || t.includes(".")) return "";
  return t;
}

function normalizeHostnameToPunycode(rawHost) {
  const s = String(rawHost || "").trim().replace(/\.+$/, "");
  if (!s || /[\s/\\@:?#]/.test(s)) return "";
  try {
    // WHATWG URL converts Unicode IDN domain labels to lowercase ASCII punycode
    return new URL(`http://${s}/`).hostname.replace(/\.+$/, "").toLowerCase();
  } catch (e) {
    return "";
  }
}

function normalizeExceptionToken(tok) {
  const raw = String(tok || "").trim();
  if (!raw || raw.includes("://") || raw.includes("/") || raw.includes("\\") || raw.includes("@") || raw.includes(":") || raw.includes("#")) {
    return "";
  }
  const trimmed = raw.replace(/\.+$/, "");
  if (!trimmed || trimmed === "*" || trimmed === "**" || trimmed === "*.*" || trimmed === "?") return "";
  const hasStar = trimmed.startsWith("*.");
  const body = hasStar ? trimmed.slice(2) : trimmed;
  if (!body || body.startsWith(".") || body.includes("..") || !/[a-z0-9\u00a0-\uffff]/i.test(body)) {
    return "";
  }
  const labels = body.split(".");
  const normLabels = [];
  for (const lbl of labels) {
    if (!lbl) return "";
    if (lbl.includes("*") || lbl.includes("?") || lbl.includes("[") || lbl.includes("]")) {
      normLabels.push(lbl.toLowerCase());
    } else {
      const asciiLbl = normalizeHostnameToPunycode(lbl);
      if (!asciiLbl) return "";
      normLabels.push(asciiLbl);
    }
  }
  const normBody = normLabels.join(".");
  return hasStar ? `*.${normBody}` : normBody;
}

function parsePatternTokens(raw, isFileType = false) {
  if (typeof raw !== "string") return [];
  const out = [];
  const seen = new Set();
  for (const tok of raw.split(/[\s,;]+/)) {
    const norm = isFileType ? normalizeFileTypeToken(tok) : normalizeExceptionToken(tok);
    if (norm && !seen.has(norm)) {
      seen.add(norm);
      out.push(norm);
    }
  }
  return out;
}

function wildcardMatch(text, pattern) {
  const s = String(text || "").toLowerCase();
  const p = String(pattern || "").toLowerCase();
  if (!p) return false;
  const escaped = p.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
  try {
    return new RegExp(`^${escaped}$`, "i").test(s);
  } catch (e) {
    return s === p;
  }
}

function syncDesktopRules(fileTypesRaw, exceptionsRaw, fileTypePatternsArr, exceptionPatternsArr) {
  const toStore = {};
  if (Array.isArray(fileTypePatternsArr)) {
    syncedFileTypePatterns = fileTypePatternsArr.map((t) => normalizeFileTypeToken(t)).filter(Boolean);
    if (typeof fileTypesRaw === "string") {
      toStore.jpd_file_types = fileTypesRaw;
    } else {
      toStore.jpd_file_types = syncedFileTypePatterns.join(" ");
    }
  } else if (typeof fileTypesRaw === "string") {
    syncedFileTypePatterns = parsePatternTokens(fileTypesRaw, true);
    toStore.jpd_file_types = fileTypesRaw;
  }
  if (Array.isArray(exceptionPatternsArr)) {
    syncedExceptionPatterns = exceptionPatternsArr.map((t) => normalizeExceptionToken(t)).filter(Boolean);
    if (typeof exceptionsRaw === "string") {
      toStore.jpd_exceptions = exceptionsRaw;
    } else {
      toStore.jpd_exceptions = syncedExceptionPatterns.join(" ");
    }
  } else if (typeof exceptionsRaw === "string") {
    syncedExceptionPatterns = parsePatternTokens(exceptionsRaw, false);
    toStore.jpd_exceptions = exceptionsRaw;
  }
  if (Object.keys(toStore).length > 0 && _jpdExt && typeof _jpdExt.sessionStorageSet === "function") {
    _jpdExt.sessionStorageSet(toStore);
  }
}

function saveSessionHandshake(token, proofKey) {
  cachedIpcToken = token || "";
  cachedProofKeyHex = proofKey || "";
  if (_jpdExt && typeof _jpdExt.sessionStorageSet === "function") {
    _jpdExt.sessionStorageSet({
      jpd_ipc_token: cachedIpcToken,
      jpd_proof_key: cachedProofKeyHex
    });
  }
}

function loadSessionHandshake() {
  return new Promise((resolve) => {
    if (cachedIpcToken && cachedProofKeyHex) {
      resolve({ token: cachedIpcToken, proofKey: cachedProofKeyHex });
      return;
    }
    if (!_jpdExt || typeof _jpdExt.sessionStorageGet !== "function") {
      resolve({ token: "", proofKey: "" });
      return;
    }
    _jpdExt.sessionStorageGet(["jpd_ipc_token", "jpd_proof_key", "jpd_file_types", "jpd_exceptions"], (res) => {
      const tok = res && typeof res.jpd_ipc_token === "string" ? res.jpd_ipc_token : "";
      const pk = res && typeof res.jpd_proof_key === "string" ? res.jpd_proof_key : "";
      if (tok && pk) {
        cachedIpcToken = tok;
        cachedProofKeyHex = pk;
      }
      if (res && (typeof res.jpd_file_types === "string" || typeof res.jpd_exceptions === "string")) {
        syncDesktopRules(res.jpd_file_types, res.jpd_exceptions);
      }
      resolve({ token: cachedIpcToken, proofKey: cachedProofKeyHex });
    });
  });
}

function generateRandomNonceHex(byteLen = 16) {
  const arr = new Uint8Array(byteLen);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(arr);
  } else {
    for (let i = 0; i < byteLen; i++) arr[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(arr).map((b) => b.toString(16).padStart(2, "0")).join("");
}

function hexToUint8Array(hexStr) {
  const clean = String(hexStr || "").trim();
  if (!clean || clean.length % 2 !== 0) return new Uint8Array(0);
  const out = new Uint8Array(clean.length / 2);
  for (let i = 0; i < clean.length; i += 2) {
    out[i / 2] = parseInt(clean.slice(i, i + 2), 16);
  }
  return out;
}

function constantTimeHexEquals(a, b) {
  const sa = String(a || "").toLowerCase();
  const sb = String(b || "").toLowerCase();
  if (sa.length !== 64 || sb.length !== 64) return false;
  let diff = 0;
  for (let i = 0; i < 64; i++) {
    diff |= sa.charCodeAt(i) ^ sb.charCodeAt(i);
  }
  return diff === 0;
}

async function computeExpectedServerProofHex(proofKeyHex, nonce) {
  if (
    !proofKeyHex ||
    typeof crypto === "undefined" ||
    !crypto.subtle ||
    typeof crypto.subtle.importKey !== "function"
  ) {
    return "";
  }
  const keyBytes = hexToUint8Array(proofKeyHex);
  if (keyBytes.length !== 32) return "";
  const cryptoKey = await crypto.subtle.importKey(
    "raw",
    keyBytes,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const msgBytes = new TextEncoder().encode(`jpd-pong-v1|${nonce}`);
  const sigBuf = await crypto.subtle.sign("HMAC", cryptoKey, msgBytes);
  return Array.from(new Uint8Array(sigBuf))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

// Challenges `/api/ping?nonce=<random>` WITHOUT sending X-JPD-Token, Cookie, or URL.
// Only if the server proves knowledge of `proofKeyHex` over our fresh nonce may any download/cookie be sent!
async function verifyServerOwnership(proofKeyHex, timeoutMs = PING_PROOF_TIMEOUT_MS) {
  if (!proofKeyHex) {
    return { verified: false, impostorDetected: false };
  }
  const nonce = generateRandomNonceHex(16);
  const controller = new AbortController();
  const t = setTimeout(() => controller.abort(), timeoutMs);
  let resp;
  try {
    resp = await fetch(`${LOCAL_SERVER_URL}/api/ping?nonce=${nonce}`, {
      method: "GET",
      signal: controller.signal
    });
  } catch (netErr) {
    clearTimeout(t);
    return { verified: false, impostorDetected: false };
  }
  clearTimeout(t);
  if (!resp || !resp.ok) {
    return { verified: false, impostorDetected: true };
  }
  try {
    const data = await resp.json();
    if (!data || data.status !== "ok" || String(data.nonce || "") !== nonce) {
      return { verified: false, impostorDetected: true };
    }
    const expectedHex = await computeExpectedServerProofHex(proofKeyHex, nonce);
    if (expectedHex && constantTimeHexEquals(data.proof, expectedHex)) {
      return { verified: true, impostorDetected: false };
    }
  } catch (e) {}
  return { verified: false, impostorDetected: true };
}

function requestNativeToken(timeoutMs = NATIVE_TOKEN_TIMEOUT_MS) {
  if (inFlightTokenPromise) {
    return inFlightTokenPromise;
  }
  const p = new Promise((resolve) => {
    const canSend =
      (_jpdExt && _extRaw && _extRaw.runtime && typeof _extRaw.runtime.sendNativeMessage === "function") ||
      (_extRaw && _extRaw.runtime && typeof _extRaw.runtime.sendNativeMessage === "function");
    if (!canSend) {
      resolve({ token: "", proofKey: "", disabled: false });
      return;
    }
    let settled = false;
    const finish = (val) => {
      if (!settled) {
        settled = true;
        resolve(val);
      }
    };
    const t = setTimeout(() => finish({ token: "", proofKey: "", disabled: false }), timeoutMs);
    const onReply = (resp, err) => {
      clearTimeout(t);
      if (err) {
        const errMsg = String((err && err.message) || err || "").toLowerCase();
        const hostMissing =
          errMsg.includes("not found") ||
          errMsg.includes("forbidden") ||
          errMsg.includes("no such native application");
        finish({ token: "", proofKey: "", disabled: false, hostMissing });
        return;
      }
      if (resp && resp.code === "browser_disabled") {
        saveSessionHandshake("", "");
        finish({ token: "", proofKey: "", disabled: true, error: resp.error || "Browser disabled in Settings" });
        return;
      }
      if (
        resp &&
        resp.status === "ok" &&
        typeof resp.token === "string" &&
        resp.token &&
        typeof resp.proofKey === "string" &&
        resp.proofKey
      ) {
        saveSessionHandshake(resp.token, resp.proofKey);
        syncDesktopRules(resp.fileTypes, resp.exceptions, resp.fileTypePatterns, resp.exceptionPatterns);
        finish({ token: resp.token, proofKey: resp.proofKey, disabled: false });
        return;
      }
      finish({ token: "", proofKey: "", disabled: false });
    };
    try {
      if (_jpdExt) {
        _jpdExt.sendNativeMessage(NATIVE_HOST, { action: "get_token" }, onReply);
      } else {
        _extRaw.runtime.sendNativeMessage(NATIVE_HOST, { action: "get_token" }, (resp) => {
          const le = _extRaw.runtime && _extRaw.runtime.lastError;
          onReply(resp, le || null);
        });
      }
    } catch (e) {
      clearTimeout(t);
      finish({ token: "", proofKey: "", disabled: false });
    }
  });
  const wrapped = p.finally(() => {
    if (inFlightTokenPromise === wrapped) {
      inFlightTokenPromise = null;
    }
  });
  inFlightTokenPromise = wrapped;
  return inFlightTokenPromise;
}

// Cached per-site / per-page download interception exclusions (synced via extension storage)
let blockedDomains = [];
let blockedPages = [];

function syncExclusions(data) {
  if (!data || typeof data !== "object") return;
  if (Array.isArray(data.jpd_blacklist_domains)) {
    blockedDomains = data.jpd_blacklist_domains.map((d) => String(d || "").toLowerCase()).filter(Boolean);
  }
  if (Array.isArray(data.jpd_blacklist_pages)) {
    blockedPages = data.jpd_blacklist_pages.map((p) => String(p || "").toLowerCase()).filter(Boolean);
  }
}

if (_jpdExt) {
  _jpdExt.storageGet(["jpd_blacklist_domains", "jpd_blacklist_pages"], (res) => {
    syncExclusions(res);
  });
} else if (_extRaw && _extRaw.storage && _extRaw.storage.local && _extRaw.storage.local.get) {
  _extRaw.storage.local.get(["jpd_blacklist_domains", "jpd_blacklist_pages"], (res) => {
    syncExclusions(res);
  });
}
if (_extRaw && _extRaw.storage && _extRaw.storage.onChanged && _extRaw.storage.onChanged.addListener) {
  _extRaw.storage.onChanged.addListener((changes, areaName) => {
    if (areaName && areaName !== "local") return;
    const patch = {};
    if (changes.jpd_blacklist_domains) patch.jpd_blacklist_domains = changes.jpd_blacklist_domains.newValue || [];
    if (changes.jpd_blacklist_pages) patch.jpd_blacklist_pages = changes.jpd_blacklist_pages.newValue || [];
    syncExclusions(patch);
  });
}

async function fetchAndCacheDesktopRules(opts = {}) {
  const force = Boolean(opts && opts.force);
  const timeoutMs = (opts && Number(opts.timeoutMs)) || RULES_FETCH_TIMEOUT_MS;
  const httpTimeoutMs = Math.max(600, timeoutMs);
  const now = Date.now();
  if (!force) {
    if (lastRulesFetchedAt > 0 && now - lastRulesFetchedAt < RULES_FRESH_TTL_MS) {
      return { ok: true, cached: true };
    }
    if (lastRulesOfflineAt > 0 && now - lastRulesOfflineAt < RULES_OFFLINE_BACKOFF_MS) {
      return {
        ok: false,
        offline: true,
        disabled: lastRulesSkipReason === "disabled",
        hostMissing: lastRulesSkipReason === "host_missing",
      };
    }
  }
  if (inFlightRulesPromise) {
    return inFlightRulesPromise;
  }
  const run = (async () => {
    await loadSessionHandshake();
    if (!cachedIpcToken || !cachedProofKeyHex) {
      // Cold Windows Native Messaging host startup can take 650-1500 ms; always allow full NATIVE_TOKEN_TIMEOUT_MS.
      const tokRes = await requestNativeToken(NATIVE_TOKEN_TIMEOUT_MS);
      if (tokRes.disabled) {
        lastRulesOfflineAt = Date.now();
        lastRulesSkipReason = "disabled";
        return { ok: false, disabled: true };
      }
      if (tokRes.hostMissing) {
        lastRulesOfflineAt = Date.now();
        lastRulesSkipReason = "host_missing";
        return { ok: false, hostMissing: true };
      }
      if (!tokRes.token || !tokRes.proofKey) {
        lastRulesOfflineAt = Date.now();
        lastRulesSkipReason = "";
        return { ok: false };
      }
    }
    // Always verify server ownership BEFORE sending X-JPD-Token to /api/rules!
    const own = await verifyServerOwnership(cachedProofKeyHex, Math.min(PING_PROOF_TIMEOUT_MS, httpTimeoutMs));
    if (!own.verified) {
      lastRulesOfflineAt = Date.now();
      lastRulesSkipReason = "";
      return { ok: false, impostor: Boolean(own.impostorDetected) };
    }

    const doGetRules = async () => {
      const controller = new AbortController();
      const t = setTimeout(() => controller.abort(), httpTimeoutMs);
      try {
        const resp = await fetch(`${LOCAL_SERVER_URL}/api/rules`, {
          method: "GET",
          headers: { "X-JPD-Token": cachedIpcToken },
          signal: controller.signal
        });
        clearTimeout(t);
        return resp;
      } catch (e) {
        clearTimeout(t);
        return null;
      }
    };

    let resp = await doGetRules();
    if (resp && resp.status === 401) {
      saveSessionHandshake("", "");
      const refreshed = await requestNativeToken(NATIVE_TOKEN_TIMEOUT_MS);
      if (refreshed.token && refreshed.proofKey) {
        const own2 = await verifyServerOwnership(cachedProofKeyHex, Math.min(PING_PROOF_TIMEOUT_MS, httpTimeoutMs));
        if (own2.verified) {
          resp = await doGetRules();
        }
      }
    }

    if (resp && resp.status === 403) {
      lastRulesOfflineAt = Date.now();
      lastRulesSkipReason = "disabled";
      return { ok: false, disabled: true };
    }

    if (resp && resp.ok) {
      try {
        const data = await resp.json();
        if (data && data.status === "ok") {
          syncDesktopRules(data.fileTypes, data.exceptions, data.fileTypePatterns, data.exceptionPatterns);
          lastRulesFetchedAt = Date.now();
          lastRulesOfflineAt = 0;
          lastRulesSkipReason = "";
          return { ok: true, rulesVersion: data.rulesVersion || "" };
        }
      } catch (e) {}
    }
    lastRulesOfflineAt = Date.now();
    lastRulesSkipReason = "";
    return { ok: false };
  })();

  const wrapped = run.finally(() => {
    if (inFlightRulesPromise === wrapped) {
      inFlightRulesPromise = null;
    }
  });
  inFlightRulesPromise = wrapped;
  return inFlightRulesPromise;
}

// Restore cached IPC handshake & desktop fileTypes/exceptions on service worker wake,
// then opportunistically refresh live rules from /api/rules (silent fallback to defaults if app is closed)
loadSessionHandshake()
  .then(() => fetchAndCacheDesktopRules({ timeoutMs: 800 }))
  .catch(() => {});

function isUrlOrRefererExcluded(downloadUrl, referrerUrl) {
  const candidates = [referrerUrl, downloadUrl].filter(Boolean);
  for (const raw of candidates) {
    try {
      const u = new URL(raw);
      const host = (u.hostname || "").replace(/\.+$/, "").toLowerCase();
      if (!host) continue;
      const cleanPage = `${u.origin}${u.pathname}`.toLowerCase();
      for (const dom of blockedDomains) {
        if (host === dom || host.endsWith("." + dom)) return true;
      }
      for (const page of blockedPages) {
        if (cleanPage === page) return true;
      }
      // Desktop `exceptions` are strictly hostname-only (ignoring scheme, userinfo, port, path, query)
      for (const rawPat of syncedExceptionPatterns) {
        const pat = normalizeExceptionToken(rawPat);
        if (!pat) continue;
        if (pat.startsWith("*.")) {
          const apex = pat.slice(2);
          if (!apex) continue;
          if (!apex.includes("*") && !apex.includes("?") && !apex.includes("[")) {
            if (host === apex || host.endsWith("." + apex)) return true;
          } else {
            if (wildcardMatch(host, apex) || wildcardMatch(host, pat)) return true;
          }
        } else if (!pat.includes("*") && !pat.includes("?") && !pat.includes("[")) {
          if (host === pat || host.endsWith("." + pat)) return true;
        } else {
          if (wildcardMatch(host, pat)) return true;
        }
      }
    } catch (e) {}
  }
  return false;
}

function getOriginPattern(rawUrl) {
  try {
    const u = new URL(rawUrl);
    if (u.protocol === "http:" || u.protocol === "https:") {
      return `${u.protocol}//${u.hostname}/*`;
    }
  } catch (e) {}
  return "";
}

// Read cookies ONLY if the user explicitly granted optional `cookies` (+ origin) permission for this site.
// When not granted, immediately invoke callback("") so downloads without cookies continue seamlessly.
function readAuthorizedCookiesForUrl(downloadUrl, callback) {
  const originPattern = getOriginPattern(downloadUrl);
  if (
    !originPattern ||
    !_extRaw ||
    !_extRaw.permissions ||
    typeof _extRaw.permissions.contains !== "function"
  ) {
    callback("");
    return;
  }

  const onPermChecked = (granted) => {
    if (!granted || !_extRaw.cookies || typeof _extRaw.cookies.getAll !== "function") {
      callback("");
      return;
    }
    const onCookies = (cookies) => {
      if (!Array.isArray(cookies) || cookies.length === 0) {
        callback("");
        return;
      }
      const cookieHeader = cookies.map((c) => `${c.name}=${c.value}`).join("; ");
      callback(cookieHeader);
    };
    try {
      if (_jpdExt) {
        _jpdExt.cookiesGetAll({ url: downloadUrl }, onCookies);
      } else {
        _extRaw.cookies.getAll({ url: downloadUrl }, (cookies) => {
          if (_extRaw.runtime && _extRaw.runtime.lastError) {
            callback("");
            return;
          }
          onCookies(cookies);
        });
      }
    } catch (err) {
      callback("");
    }
  };

  try {
    if (_jpdExt) {
      _jpdExt.permissionsContains({ permissions: ["cookies"], origins: [originPattern] }, onPermChecked);
    } else {
      _extRaw.permissions.contains(
        { permissions: ["cookies"], origins: [originPattern] },
        (granted) => {
          onPermChecked(Boolean(granted && !(_extRaw.runtime && _extRaw.runtime.lastError)));
        }
      );
    }
  } catch (err) {
    callback("");
  }
}

// Setup Context Menu on install (single functional item; clears prior IDs safely for Firefox Event Pages)
if (_extRaw && _extRaw.runtime && _extRaw.runtime.onInstalled) {
  _extRaw.runtime.onInstalled.addListener(() => {
    const spec = {
      id: "jpd_download_link",
      title: "Download dengan JPD",
      contexts: ["link", "video", "audio", "image"]
    };
    if (_jpdExt) {
      _jpdExt.resetContextMenu(spec);
    } else if (_extRaw.contextMenus && _extRaw.contextMenus.create) {
      _extRaw.contextMenus.create(spec);
    }
  });
}

// === BEGIN_FULL_EDITION_SNIFFER ===
// Per-tab detected media cache for floating video overlay (`content.js`)
const tabMedia = {};

if (_extRaw && _extRaw.tabs && _extRaw.tabs.onRemoved) {
  _extRaw.tabs.onRemoved.addListener((tabId) => {
    delete tabMedia[tabId];
  });
}

const STREAM_EXTS = [".m3u8", ".mpd", ".mp4", ".webm"];
const IGNORED_REQUEST_TYPES = new Set(["image", "stylesheet", "font", "script", "ping", "csp_report"]);

if (_extRaw && _extRaw.webRequest && _extRaw.webRequest.onResponseStarted) {
  _extRaw.webRequest.onResponseStarted.addListener(
    (details) => {
      if (details.tabId <= 0 || IGNORED_REQUEST_TYPES.has(details.type)) return;
      const url = details.url;
      const lowerUrl = url.toLowerCase();
      if (
        lowerUrl.includes("/analytics") ||
        lowerUrl.includes("/telemetry") ||
        lowerUrl.includes("segment") ||
        lowerUrl.includes(".ts") ||
        lowerUrl.includes(".m4s") ||
        lowerUrl.includes("init.mp4") ||
        lowerUrl.includes("range=")
      ) {
        return;
      }

      let pathname = "";
      try {
        pathname = new URL(url).pathname.toLowerCase();
      } catch (e) {
        pathname = lowerUrl.split("?")[0];
      }

      const isStreamManifest =
        STREAM_EXTS.some((ext) => pathname.endsWith(ext)) ||
        lowerUrl.includes("mime_type=video") ||
        lowerUrl.includes("tiktokcdn.com") ||
        lowerUrl.includes("byteoversea.com") ||
        lowerUrl.includes("ibytedtos.com");
      if (!isStreamManifest) return;

      if (!tabMedia[details.tabId]) tabMedia[details.tabId] = [];
      const list = tabMedia[details.tabId];
      if (list.length < 5 && !list.some((item) => item.url === url)) {
        list.push({ url, mediaType: lowerUrl.includes(".m3u8") ? "HLS" : "MP4", title: "Media Stream" });
        if (_jpdExt) {
          _jpdExt.sendTabMessage(details.tabId, { action: "media_detected", url });
        } else if (_extRaw.tabs && _extRaw.tabs.sendMessage) {
          try {
            const p = _extRaw.tabs.sendMessage(details.tabId, { action: "media_detected", url });
            if (p && typeof p.catch === "function") p.catch(() => {});
          } catch (e) {}
        }
      }
    },
    { urls: ["<all_urls>"] }
  );
}
// === END_FULL_EDITION_SNIFFER ===

// Whitelist of downloadable file extensions (generated from jpd_core/rules.py at top of file)
const INTERCEPT_MIME_TO_EXT = {
  "application/zip": "zip",
  "application/x-zip-compressed": "zip",
  "application/x-rar-compressed": "rar",
  "application/x-7z-compressed": "7z",
  "application/gzip": "gz",
  "application/x-iso9660-image": "iso",
  "application/pdf": "pdf",
  "application/x-msdownload": "exe",
  "application/vnd.microsoft.portable-executable": "exe",
  "application/x-msi": "msi",
  "application/vnd.android.package-archive": "apk",
  "video/mp4": "mp4",
  "video/x-matroska": "mkv",
  "video/webm": "webm",
  "audio/mpeg": "mp3",
  "audio/flac": "flac"
};

const SKIP_URL_PREFIXES = [
  "blob:",
  "data:",
  "chrome://",
  "chrome-extension://",
  "moz-extension://",
  "edge://",
  "brave://",
  "opera://",
  "vivaldi://",
  "about:",
  "view-source:"
];

function shouldSkipDownloadUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== "string") return true;
  const low = rawUrl.trim().toLowerCase();
  if (!low) return true;
  return SKIP_URL_PREFIXES.some((pfx) => low.startsWith(pfx));
}

function matchesInterceptExtension(ext) {
  const clean = String(ext || "").trim().toLowerCase();
  if (!clean) return false;
  const activePatterns = Array.isArray(syncedFileTypePatterns)
    ? syncedFileTypePatterns
    : DEFAULT_FILE_TYPE_PATTERNS;
  return activePatterns.some((pat) => wildcardMatch(clean, pat));
}

function extractFilenameAndExt(item, downloadUrl) {
  let filename = item && item.filename ? String(item.filename).split(/[\\/]/).pop() : "";
  if (!filename && downloadUrl) {
    try {
      const u = new URL(downloadUrl);
      const rawSeg = (u.pathname || "").split("/").filter(Boolean).pop() || "";
      if (rawSeg) {
        try {
          filename = decodeURIComponent(rawSeg);
        } catch (e) {
          filename = rawSeg;
        }
      }
    } catch (e) {}
  }
  let ext = filename && filename.includes(".") ? filename.split(".").pop().toLowerCase() : "";
  if ((!ext || !matchesInterceptExtension(ext)) && item && item.mime) {
    const mimeClean = String(item.mime).split(";")[0].trim().toLowerCase();
    const mapped = INTERCEPT_MIME_TO_EXT[mimeClean];
    if (mapped) {
      ext = mapped;
      if (!filename) filename = `download.${mapped}`;
    }
  }
  return { filename, ext };
}

function cancelAndEraseDownload(downloadId) {
  try {
    if (_jpdExt) {
      _jpdExt.downloadsCancel(downloadId, () => {
        _jpdExt.downloadsErase({ id: downloadId });
      });
    } else if (_extRaw && _extRaw.downloads) {
      _extRaw.downloads.cancel(downloadId, () => {
        _extRaw.downloads.erase({ id: downloadId });
      });
    }
  } catch (e) {}
}

// === BEGIN_GENERATED_SECURITY_RULES ===
// Auto-generated from security.py — DO NOT EDIT MANUALLY.
const JPD_SECURITY_RULES = {
  hardExtensions: new Set(["application", "appref-ms", "bat", "cmd", "com", "cpl", "hta", "inf", "js", "jse", "library-ms", "lnk", "msc", "pif", "ps1", "psm1", "reg", "scf", "scr", "sct", "settingcontent-ms", "shb", "url", "vbe", "vbs", "wsf", "wsh"]),
  infoExtensions: new Set(["appx", "appxbundle", "dll", "exe", "jar", "msi", "msix", "msixbundle", "msp"]),
  decoyExtensions: new Set(["7z", "csv", "doc", "docx", "gif", "jpeg", "jpg", "mkv", "mp3", "mp4", "pdf", "png", "ppt", "pptx", "rar", "rtf", "svg", "txt", "wav", "webp", "xls", "xlsx", "zip"]),
  knownSafeExtensions: new Set(["7z", "aac", "apk", "avi", "avif", "bin", "bmp", "bz2", "csv", "dmg", "doc", "docx", "epub", "flac", "flv", "gif", "gz", "ico", "iso", "jpeg", "jpg", "json", "m4a", "m4v", "mkv", "mov", "mp3", "mp4", "ogg", "opus", "pdf", "png", "ppt", "pptx", "rar", "rtf", "svg", "tar", "ts", "txt", "wav", "webm", "webp", "xls", "xlsx", "xml", "xz", "zip", "zst"])
};
// === END_GENERATED_SECURITY_RULES ===

const _BIDI_OR_CONTROL_RE = /[\u200e\u200f\u202a-\u202e\u2066-\u2069\x00-\x1f\x7f-\x9f]/;

function evaluateFilenameSecurity(filename) {
  if (!filename || typeof filename !== "string") {
    return { tier: "none", isSuspicious: false, reasonCode: "", warning: "" };
  }
  if (_BIDI_OR_CONTROL_RE.test(filename)) {
    return {
      tier: "hard",
      isSuspicious: true,
      reasonCode: "obfuscated_chars",
      warning: "Nama berkas mengandung karakter tersembunyi/RTLO yang dapat memalsukan ekstensi. Jangan buka jika ragu."
    };
  }
  const rawParts = filename.split(/[\\/]+/).filter((p) => p !== "");
  if (rawParts.length > 0) {
    const rawSeg = rawParts[rawParts.length - 1];
    if (rawSeg && rawSeg !== rawSeg.replace(/[. ]+$/, "")) {
      return {
        tier: "hard",
        isSuspicious: true,
        reasonCode: "trailing_dot_space",
        warning: "Nama berkas memiliki titik/spasi tersembunyi di akhir untuk menyamarkan jenis berkas. Jangan buka jika ragu."
      };
    }
  }

  const lower = filename.trim().toLowerCase();
  const parts = lower.split(".").filter(Boolean);
  if (parts.length < 2) {
    return { tier: "none", isSuspicious: false, reasonCode: "", warning: "" };
  }
  const lastExt = parts[parts.length - 1];
  const isHardExt = JPD_SECURITY_RULES.hardExtensions.has(lastExt);
  const isInfoExt = JPD_SECURITY_RULES.infoExtensions.has(lastExt);
  if (!isHardExt && !isInfoExt) {
    return { tier: "none", isSuspicious: false, reasonCode: "", warning: "" };
  }

  if (parts.length >= 3) {
    const prev = parts[parts.length - 2];
    const isPenultimateSuspicious =
      JPD_SECURITY_RULES.decoyExtensions.has(prev) ||
      JPD_SECURITY_RULES.knownSafeExtensions.has(prev) ||
      JPD_SECURITY_RULES.hardExtensions.has(prev) ||
      JPD_SECURITY_RULES.infoExtensions.has(prev) ||
      /^[a-z]{1,12}$/.test(prev);
    if (isPenultimateSuspicious) {
      return {
        tier: "hard",
        isSuspicious: true,
        reasonCode: "double_ext",
        warning: `Berkas ini memakai ekstensi ganda (.${prev}.${lastExt}) yang sering dipakai untuk menyamarkan malware. Jangan buka jika ragu.`
      };
    }
  }

  if (isHardExt) {
    return {
      tier: "hard",
      isSuspicious: true,
      reasonCode: "risky_ext",
      warning: `Berkas .${lastExt} adalah skrip/pintasan sistem berisiko tinggi yang dapat menjalankan perintah otomatis. Jangan buka jika ragu.`
    };
  }
  return {
    tier: "info",
    isSuspicious: true,
    reasonCode: "risky_ext",
    warning: "Ini berkas program. Jalankan hanya jika kamu percaya sumbernya."
  };
}

function checkDoubleExtension(filename) {
  return evaluateFilenameSecurity(filename);
}

function handleInterceptedDownloadItem(item) {
  const downloadUrl = (item && (item.finalUrl || item.url)) || "";
  if (shouldSkipDownloadUrl(downloadUrl)) {
    return false;
  }
  if (isUrlOrRefererExcluded(downloadUrl, (item && item.referrer) || "")) {
    return false;
  }
  const { filename, ext } = extractFilenameAndExt(item, downloadUrl);
  if (!ext || !matchesInterceptExtension(ext)) {
    return false;
  }

  cancelAndEraseDownload(item.id);
  const sec = evaluateFilenameSecurity(filename);
  const fileSize = (item.fileSize && item.fileSize > 0) ? item.fileSize : (item.totalBytes || 0);

  readAuthorizedCookiesForUrl(downloadUrl, (cookieStr) => {
    sendDownloadToHost(
      downloadUrl,
      filename,
      false,
      item.referrer || "",
      null,
      sec.isSuspicious,
      sec.warning,
      fileSize,
      cookieStr,
      true,
      sec.tier
    );
  });
  return true;
}

// Intercept direct file downloads automatically:
// - Chromium MV3: `downloads.onDeterminingFilename` (prevents Save-As prompt early; supports async `suggest()`)
// - Firefox MV3: `downloads.onCreated` (Firefox does not implement `onDeterminingFilename`)
if (_extRaw && _extRaw.downloads && _extRaw.downloads.onDeterminingFilename) {
  _extRaw.downloads.onDeterminingFilename.addListener((item, suggest) => {
    const downloadUrl = (item && (item.finalUrl || item.url)) || "";
    if (shouldSkipDownloadUrl(downloadUrl)) {
      if (typeof suggest === "function") suggest();
      return false;
    }
    let suggested = false;
    const safeSuggest = () => {
      if (!suggested) {
        suggested = true;
        try {
          if (typeof suggest === "function") suggest();
        } catch (e) {}
      }
    };
    fetchAndCacheDesktopRules({ timeoutMs: RULES_FETCH_TIMEOUT_MS })
      .catch(() => ({ ok: false }))
      .then((rulesRes) => {
        if (rulesRes && (rulesRes.disabled || rulesRes.hostMissing)) {
          return;
        }
        handleInterceptedDownloadItem(item);
      })
      .finally(() => {
        safeSuggest();
      });
    return true;
  });
} else if (_extRaw && _extRaw.downloads && _extRaw.downloads.onCreated) {
  const seenDownloadIds = new Set();
  _extRaw.downloads.onCreated.addListener((item) => {
    if (!item || typeof item.id === "undefined") return;
    if (seenDownloadIds.has(item.id)) return;
    seenDownloadIds.add(item.id);
    if (seenDownloadIds.size > 200) {
      const firstKey = seenDownloadIds.values().next().value;
      seenDownloadIds.delete(firstKey);
    }
    const downloadUrl = (item && (item.finalUrl || item.url)) || "";
    if (shouldSkipDownloadUrl(downloadUrl)) return;
    fetchAndCacheDesktopRules({ timeoutMs: RULES_FETCH_TIMEOUT_MS })
      .catch(() => ({ ok: false }))
      .then((rulesRes) => {
        if (rulesRes && (rulesRes.disabled || rulesRes.hostMissing)) {
          return;
        }
        handleInterceptedDownloadItem(item);
      });
  });
}

// Handle Context Menu clicks
if (_extRaw && _extRaw.contextMenus && _extRaw.contextMenus.onClicked) {
  _extRaw.contextMenus.onClicked.addListener((info, tab) => {
    let targetUrl = null;

    if (info.linkUrl && info.linkUrl.includes("imgurl=")) {
      try {
        const u = new URL(info.linkUrl);
        const imgurl = u.searchParams.get("imgurl");
        if (imgurl) targetUrl = decodeURIComponent(imgurl);
      } catch (e) {}
    }

    if (!targetUrl) {
      if (info.mediaType === "image" || info.mediaType === "video" || info.mediaType === "audio") {
        targetUrl = info.srcUrl || info.linkUrl;
      } else {
        targetUrl = info.linkUrl || info.srcUrl || info.pageUrl;
      }
    }

    if (targetUrl) {
      readAuthorizedCookiesForUrl(targetUrl, (cookieStr) => {
        sendDownloadToHost(targetUrl, tab ? tab.title : "download", false, tab ? tab.url : "", null, false, "", 0, cookieStr);
      });
    }
  });
}

function isValidHttpUrl(rawUrl) {
  if (!rawUrl || typeof rawUrl !== "string") return false;
  try {
    const u = new URL(rawUrl.trim());
    return u.protocol === "http:" || u.protocol === "https:";
  } catch (e) {
    return false;
  }
}

function sanitizeReplyForCaller(data) {
  if (!data || typeof data !== "object") return { status: "ok" };
  const safe = {};
  const allowedKeys = ["status", "taskId", "code", "error", "action", "uri", "message"];
  for (const k of allowedKeys) {
    if (Object.prototype.hasOwnProperty.call(data, k) && typeof data[k] !== "undefined") {
      safe[k] = data[k];
    }
  }
  return Object.keys(safe).length > 0 ? safe : { status: "ok" };
}

// Handle messages from content script or popup
if (_extRaw && _extRaw.runtime && _extRaw.runtime.onMessage) {
  _extRaw.runtime.onMessage.addListener((request, sender, sendResponse) => {
    const ownId = _extRaw && _extRaw.runtime && _extRaw.runtime.id;
    if (ownId && sender && sender.id && sender.id !== ownId) {
      if (sendResponse) sendResponse({ status: "error", code: "forbidden_sender", error: "Untrusted message sender" });
      return false;
    }

    if (request && request.action === "download") {
      const targetUrl = typeof request.url === "string" ? request.url.trim() : "";
      if (!isValidHttpUrl(targetUrl)) {
        if (sendResponse) sendResponse({ status: "error", code: "invalid_url", error: "Only http/https download URLs are permitted" });
        return false;
      }
      const rawRef = typeof request.referer === "string" ? request.referer.trim() : "";
      const safeReferer = isValidHttpUrl(rawRef) ? rawRef : "";
      // Messages originating from web-page content scripts (sender.tab present) are untrusted for security decisions:
      // NEVER let a content script force silent auto_start=true.
      const isFromContentScript = Boolean(sender && sender.tab);
      const safeAutoStart = isFromContentScript ? false : Boolean(request.auto_start);

      readAuthorizedCookiesForUrl(targetUrl, (cookieStr) => {
        sendDownloadToHost(
          targetUrl,
          typeof request.title === "string" ? request.title : "",
          safeAutoStart,
          safeReferer,
          (resp) => {
            if (sendResponse) sendResponse(sanitizeReplyForCaller(resp));
          },
          false,
          "",
          0,
          cookieStr,
          false,
          "none",
          Boolean(request.is_media_page)
        );
      });
      return true;
    }
    // === BEGIN_FULL_EDITION_MEDIA_MSG ===
    if (request && request.action === "get_media") {
      const tabId = sender && sender.tab ? sender.tab.id : null;
      sendResponse({ streams: tabId ? (tabMedia[tabId] || []) : [] });
      return false;
    }
    // === END_FULL_EDITION_MEDIA_MSG ===
  });
}

async function sendDownloadToHost(url, title, autoStart = false, referer = "", callback = null, isSuspicious = false, securityWarning = "", fileSize = 0, cookie = "", autoIntercept = false, securityTier = "none", isMediaPage = false) {
  if (typeof autoStart === "function") {
    callback = autoStart;
    autoStart = false;
  }
  if (typeof referer === "function") {
    callback = referer;
    referer = "";
  }
  const effectiveTier = securityTier && securityTier !== "none" ? securityTier : evaluateFilenameSecurity(title || "").tier;
  const effectiveAutoStart = effectiveTier === "hard" ? false : Boolean(autoStart);
  const payload = {
    url: url,
    title: title || "media_file",
    parts: 32,
    auto_start: effectiveAutoStart,
    auto_intercept: Boolean(autoIntercept),
    is_media_page: Boolean(isMediaPage),
    referer: referer || "",
    is_suspicious: Boolean(isSuspicious || effectiveTier !== "none"),
    security_tier: effectiveTier,
    security_warning: securityWarning || "",
    file_size: fileSize || 0,
    cookie: cookie || "",
    user_agent: typeof navigator !== "undefined" ? navigator.userAgent : ""
  };

  let responded = false;
  function reply(data) {
    if (!responded) {
      responded = true;
      if (callback) callback(sanitizeReplyForCaller(data));
    }
  }

  const timer = setTimeout(() => {
    reply({ status: "error", error: "Connection to Desktop App timed out. Pastikan JustPressDownload.exe terbuka!" });
  }, DISPATCH_FALLBACK_TIMEOUT_MS);

  if (!cachedIpcToken || !cachedProofKeyHex) {
    await loadSessionHandshake();
  }
  if (!cachedIpcToken || !cachedProofKeyHex) {
    const tokRes = await requestNativeToken(NATIVE_TOKEN_TIMEOUT_MS);
    if (tokRes.disabled) {
      clearTimeout(timer);
      showNotification("Just Press Download (JPD)", "Integrasi untuk browser ini dinonaktifkan di Pengaturan JPD.");
      reply({ status: "error", code: "browser_disabled", error: tokRes.error });
      return;
    }
    if (!tokRes.token || !tokRes.proofKey) {
      clearTimeout(timer);
      showNotification("Just Press Download (JPD)", "Handshake token Native Messaging gagal — menolak mengirim URL/Cookie.");
      reply({ status: "error", code: "handshake_failed", error: "Native token handshake failed" });
      return;
    }
  }

  for (let attempt = 0; attempt < 2; attempt++) {
    // Cryptographic server-ownership check BEFORE transmitting any Cookie, URL, or X-JPD-Token!
    const own = await verifyServerOwnership(cachedProofKeyHex, PING_PROOF_TIMEOUT_MS);
    if (own.impostorDetected) {
      if (attempt === 0) {
        saveSessionHandshake("", "");
        const refreshed = await requestNativeToken(NATIVE_TOKEN_TIMEOUT_MS);
        if (refreshed.token && refreshed.proofKey) {
          continue;
        }
      }
      clearTimeout(timer);
      showNotification(
        "Just Press Download (JPD)",
        "Port 19900 sedang dipakai program lain (verifikasi HMAC gagal) — pengiriman Cookie & URL diblokir!"
      );
      reply({
        status: "error",
        code: "port_in_use_untrusted",
        error: "Port 19900 is in use by another program (HMAC ownership verification failed)"
      });
      return;
    }
    if (!own.verified) {
      // Nothing listening on 19900 (desktop app closed) -> fall through to Native Messaging launch
      break;
    }

    try {
      const controller = new AbortController();
      const abortTimeout = setTimeout(() => controller.abort(), IPC_POST_TIMEOUT_MS);
      const reqHeaders = {
        "Content-Type": "application/json",
        "X-JPD-Token": cachedIpcToken
      };

      const resp = await fetch(`${LOCAL_SERVER_URL}/api/download`, {
        method: "POST",
        headers: reqHeaders,
        body: JSON.stringify(payload),
        signal: controller.signal
      });
      clearTimeout(abortTimeout);

      if (resp.ok) {
        clearTimeout(timer);
        const data = await resp.json();
        syncDesktopRules(data && data.fileTypes, data && data.exceptions, data && data.fileTypePatterns, data && data.exceptionPatterns);
        showNotification("Just Press Download (JPD)", `Unduhan dimulai: ${title || url.slice(0, 40)}`);
        reply({ status: "ok", taskId: data.taskId });
        return;
      }
      if (resp.status === 401 && attempt === 0) {
        saveSessionHandshake("", "");
        const refreshed = await requestNativeToken(NATIVE_TOKEN_TIMEOUT_MS);
        if (refreshed.token && refreshed.proofKey) continue;
        clearTimeout(timer);
        showNotification("Just Press Download (JPD)", "Token IPC ditolak — muat ulang atau perbarui ekstensi JPD.");
        reply({ status: "error", code: "unauthorized", error: "Update or reload the browser extension" });
        return;
      }
      if (resp.status === 403) {
        let errBody = {};
        try {
          errBody = await resp.json();
        } catch (e) {}
        if (errBody && (errBody.code === "site_excluded" || errBody.code === "file_type_not_matched")) {
          syncDesktopRules(errBody.fileTypes, errBody.exceptions, errBody.fileTypePatterns, errBody.exceptionPatterns);
          clearTimeout(timer);
          reply({ status: "ignored", code: errBody.code });
          return;
        }
        clearTimeout(timer);
        showNotification("Just Press Download (JPD)", "Permintaan ditolak (browser dinonaktifkan di Pengaturan atau ID ekstensi tidak diizinkan).");
        reply({ status: "error", code: "forbidden", error: "Forbidden by desktop app policy" });
        return;
      }
      break;
    } catch (err) {
      break;
    }
  }

  const pUrl = encodeURIComponent(url);
  const pTitle = encodeURIComponent(title || "");
  const pReferer = encodeURIComponent(referer || "");
  const customUri = `justpressdownload://download?url=${pUrl}&title=${pTitle}&referer=${pReferer}`;

  const tryNative = (hostName, onFail) => {
    const onNativeDone = (response, err) => {
      if (err) {
        if (onFail) onFail();
      } else {
        clearTimeout(timer);
        showNotification("Just Press Download (JPD)", `Membuka aplikasi & menyiapkan: ${title || "berkas"}`);
        reply(response || { status: "ok" });
      }
    };
    try {
      if (_jpdExt) {
        _jpdExt.sendNativeMessage(hostName, { action: "download", ...payload }, onNativeDone);
      } else if (_extRaw && _extRaw.runtime && _extRaw.runtime.sendNativeMessage) {
        _extRaw.runtime.sendNativeMessage(hostName, { action: "download", ...payload }, (response) => {
          onNativeDone(response, _extRaw.runtime.lastError || null);
        });
      } else if (onFail) {
        onFail();
      }
    } catch (err) {
      if (onFail) onFail();
    }
  };

  tryNative(NATIVE_HOST, () => {
    clearTimeout(timer);
    showNotification("Just Press Download (JPD)", "Membuka aplikasi Just Press Download...");
    reply({ status: "ok", action: "launch_protocol", uri: customUri });
  });
}

function showNotification(title, message) {
  try {
    if (_jpdExt) {
      _jpdExt.createNotification(title, message, "images/icon48.png");
      return;
    }
    if (_extRaw && _extRaw.notifications && _extRaw.notifications.create) {
      _extRaw.notifications.create({
        type: "basic",
        iconUrl: "images/icon48.png",
        title: title,
        message: message
      });
    }
  } catch (e) {}
}
