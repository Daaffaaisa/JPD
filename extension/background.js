// JustPressDownload (JPD) Background Service Worker — Minimal File-Download Companion
const LOCAL_SERVER_URL = "http://127.0.0.1:19900";
const NATIVE_HOST = "com.justpressdownload.host";

// Cached per-browser HMAC IPC token & server-ownership proof key obtained via Native Messaging handshake
let cachedIpcToken = "";
let cachedProofKeyHex = "";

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
async function verifyServerOwnership(proofKeyHex, timeoutMs = 200) {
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

function requestNativeToken(timeoutMs = 200) {
  return new Promise((resolve) => {
    if (
      typeof chrome === "undefined" ||
      !chrome.runtime ||
      typeof chrome.runtime.sendNativeMessage !== "function"
    ) {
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
    try {
      chrome.runtime.sendNativeMessage(NATIVE_HOST, { action: "get_token" }, (resp) => {
        clearTimeout(t);
        if (chrome.runtime && chrome.runtime.lastError) {
          finish({ token: "", proofKey: "", disabled: false });
          return;
        }
        if (resp && resp.code === "browser_disabled") {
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
          cachedIpcToken = resp.token;
          cachedProofKeyHex = resp.proofKey;
          finish({ token: resp.token, proofKey: resp.proofKey, disabled: false });
          return;
        }
        finish({ token: "", proofKey: "", disabled: false });
      });
    } catch (e) {
      clearTimeout(t);
      finish({ token: "", proofKey: "", disabled: false });
    }
  });
}

// Cached per-site / per-page download interception exclusions (synced via chrome.storage)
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

if (typeof chrome !== "undefined" && chrome.storage) {
  if (chrome.storage.local && chrome.storage.local.get) {
    chrome.storage.local.get(["jpd_blacklist_domains", "jpd_blacklist_pages"], (res) => {
      syncExclusions(res);
    });
  }
  if (chrome.storage.onChanged && chrome.storage.onChanged.addListener) {
    chrome.storage.onChanged.addListener((changes, areaName) => {
      if (areaName && areaName !== "local") return;
      const patch = {};
      if (changes.jpd_blacklist_domains) patch.jpd_blacklist_domains = changes.jpd_blacklist_domains.newValue || [];
      if (changes.jpd_blacklist_pages) patch.jpd_blacklist_pages = changes.jpd_blacklist_pages.newValue || [];
      syncExclusions(patch);
    });
  }
}

function isUrlOrRefererExcluded(downloadUrl, referrerUrl) {
  const candidates = [referrerUrl, downloadUrl].filter(Boolean);
  for (const raw of candidates) {
    try {
      const u = new URL(raw);
      const host = (u.hostname || "").toLowerCase();
      const cleanPage = `${u.origin}${u.pathname}`.toLowerCase();
      for (const dom of blockedDomains) {
        if (host === dom || host.endsWith("." + dom)) return true;
      }
      for (const page of blockedPages) {
        if (cleanPage === page) return true;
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

// Read cookies ONLY if the user explicitly granted optional `cookies` + origin permission for this site.
// When not granted, immediately invoke callback("") so downloads without cookies continue seamlessly.
function readAuthorizedCookiesForUrl(downloadUrl, callback) {
  const originPattern = getOriginPattern(downloadUrl);
  if (
    !originPattern ||
    typeof chrome === "undefined" ||
    !chrome.permissions ||
    typeof chrome.permissions.contains !== "function"
  ) {
    callback("");
    return;
  }

  try {
    chrome.permissions.contains(
      { permissions: ["cookies"], origins: [originPattern] },
      (granted) => {
        if (
          (chrome.runtime && chrome.runtime.lastError) ||
          !granted ||
          !chrome.cookies ||
          typeof chrome.cookies.getAll !== "function"
        ) {
          callback("");
          return;
        }
        try {
          chrome.cookies.getAll({ url: downloadUrl }, (cookies) => {
            if ((chrome.runtime && chrome.runtime.lastError) || !Array.isArray(cookies) || cookies.length === 0) {
              callback("");
              return;
            }
            const cookieHeader = cookies.map((c) => `${c.name}=${c.value}`).join("; ");
            callback(cookieHeader);
          });
        } catch (err) {
          callback("");
        }
      }
    );
  } catch (err) {
    callback("");
  }
}

// Setup Context Menu on install (single functional item; no broken page-scraper entry)
if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onInstalled) {
  chrome.runtime.onInstalled.addListener(() => {
    chrome.contextMenus.create({
      id: "jpd_download_link",
      title: "Download dengan JPD",
      contexts: ["link", "video", "audio", "image"]
    });
  });
}

// === BEGIN_FULL_EDITION_SNIFFER ===
// Per-tab detected media cache for floating video overlay (`content.js`)
const tabMedia = {};

if (typeof chrome !== "undefined" && chrome.tabs && chrome.tabs.onRemoved) {
  chrome.tabs.onRemoved.addListener((tabId) => {
    delete tabMedia[tabId];
  });
}

const STREAM_EXTS = [".m3u8", ".mpd", ".mp4", ".webm"];
const IGNORED_REQUEST_TYPES = new Set(["image", "stylesheet", "font", "script", "ping", "csp_report"]);

if (typeof chrome !== "undefined" && chrome.webRequest && chrome.webRequest.onResponseStarted) {
  chrome.webRequest.onResponseStarted.addListener(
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
        if (chrome.tabs && chrome.tabs.sendMessage) {
          chrome.tabs.sendMessage(details.tabId, { action: "media_detected", url }).catch(() => {});
        }
      }
    },
    { urls: ["<all_urls>"] }
  );
}
// === END_FULL_EDITION_SNIFFER ===

// Whitelist of downloadable file extensions to intercept automatically
const INTERCEPT_EXTENSIONS = new Set([
  "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "img", "bin",
  "exe", "msi", "apk", "dmg", "pkg", "deb", "rpm",
  "mp4", "mkv", "webm", "avi", "mov", "flv", "wmv", "mp3", "m4a", "wav", "flac", "aac", "ogg",
  "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "epub", "csv",
  "jpg", "jpeg", "png", "webp", "gif", "svg", "bmp", "ico", "tif", "tiff", "psd"
]);

function checkDoubleExtension(filename) {
  if (!filename) return { isSuspicious: false, warning: "" };
  const parts = filename.toLowerCase().split(".");
  if (parts.length >= 3) {
    const last = parts[parts.length - 1];
    const prev = parts[parts.length - 2];
    const execs = ["exe", "scr", "vbs", "bat", "cmd", "pif", "hta", "jar", "ps1"];
    const docImgs = ["pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "jpg", "jpeg", "png", "mp4", "mp3", "zip"];
    if (execs.includes(last) && docImgs.includes(prev)) {
      return {
        isSuspicious: true,
        warning: `Peringatan: Berkas memiliki ekstensi ganda (.${prev}.${last}) yang umum dipakai adware/malware!`
      };
    }
  }
  const dangerousScripts = ["vbs", "scr", "pif", "hta"];
  if (parts.length >= 2 && dangerousScripts.includes(parts[parts.length - 1])) {
    return {
      isSuspicious: true,
      warning: `Peringatan: Berkas .${parts[parts.length - 1]} merupakan skrip berisiko tinggi!`
    };
  }
  return { isSuspicious: false, warning: "" };
}

// Intercept direct file downloads automatically
if (typeof chrome !== "undefined" && chrome.downloads && chrome.downloads.onDeterminingFilename) {
  chrome.downloads.onDeterminingFilename.addListener((item, suggest) => {
    if (!item.url || item.url.startsWith("blob:") || item.url.startsWith("data:") || item.url.startsWith("chrome://")) {
      suggest();
      return;
    }

    const downloadUrl = item.finalUrl || item.url;
    if (isUrlOrRefererExcluded(downloadUrl, item.referrer || "")) {
      suggest();
      return;
    }

    const filename = item.filename ? item.filename.split(/[\\/]/).pop() : "";
    const ext = filename.includes(".") ? filename.split(".").pop().toLowerCase() : "";

    if (ext && INTERCEPT_EXTENSIONS.has(ext)) {
      try {
        chrome.downloads.cancel(item.id, () => {
          chrome.downloads.erase({ id: item.id });
        });
      } catch (e) {}

      const sec = checkDoubleExtension(filename);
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
          cookieStr
        );
      });
      suggest();
      return true;
    }

    suggest();
  });
}

// Handle Context Menu clicks
if (typeof chrome !== "undefined" && chrome.contextMenus && chrome.contextMenus.onClicked) {
  chrome.contextMenus.onClicked.addListener((info, tab) => {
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

// Handle messages from content script or popup
if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
  chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    if (request && request.action === "download") {
      const targetUrl = request.url || "";
      readAuthorizedCookiesForUrl(targetUrl, (cookieStr) => {
        sendDownloadToHost(
          targetUrl,
          request.title,
          request.auto_start,
          request.referer || "",
          sendResponse,
          false,
          "",
          0,
          cookieStr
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

async function sendDownloadToHost(url, title, autoStart = false, referer = "", callback = null, isSuspicious = false, securityWarning = "", fileSize = 0, cookie = "") {
  if (typeof autoStart === "function") {
    callback = autoStart;
    autoStart = false;
  }
  if (typeof referer === "function") {
    callback = referer;
    referer = "";
  }
  const payload = {
    url: url,
    title: title || "media_file",
    parts: 32,
    auto_start: autoStart || false,
    referer: referer || "",
    is_suspicious: isSuspicious,
    security_warning: securityWarning || "",
    file_size: fileSize || 0,
    cookie: cookie || "",
    user_agent: typeof navigator !== "undefined" ? navigator.userAgent : ""
  };

  let responded = false;
  function reply(data) {
    if (!responded) {
      responded = true;
      if (callback) callback(data);
    }
  }

  const timer = setTimeout(() => {
    reply({ status: "error", error: "Connection to Desktop App timed out. Pastikan JustPressDownload.exe terbuka!" });
  }, 3500);

  if (!cachedIpcToken || !cachedProofKeyHex) {
    const tokRes = await requestNativeToken(220);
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
    const own = await verifyServerOwnership(cachedProofKeyHex, 220);
    if (own.impostorDetected) {
      if (attempt === 0) {
        cachedIpcToken = "";
        cachedProofKeyHex = "";
        const refreshed = await requestNativeToken(220);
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
      const abortTimeout = setTimeout(() => controller.abort(), 250);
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
        showNotification("Just Press Download (JPD)", `Unduhan dimulai: ${title || url.slice(0, 40)}`);
        reply({ status: "ok", taskId: data.taskId });
        return;
      }
      if (resp.status === 401 && attempt === 0) {
        cachedIpcToken = "";
        cachedProofKeyHex = "";
        const refreshed = await requestNativeToken(250);
        if (refreshed.token && refreshed.proofKey) continue;
        clearTimeout(timer);
        showNotification("Just Press Download (JPD)", "Token IPC ditolak — muat ulang atau perbarui ekstensi JPD.");
        reply({ status: "error", code: "unauthorized", error: "Update or reload the browser extension" });
        return;
      }
      if (resp.status === 403) {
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
    try {
      chrome.runtime.sendNativeMessage(hostName, { action: "download", ...payload }, (response) => {
        if (chrome.runtime.lastError) {
          if (onFail) onFail();
        } else {
          clearTimeout(timer);
          showNotification("Just Press Download (JPD)", `Membuka aplikasi & menyiapkan: ${title || "berkas"}`);
          reply(response || { status: "ok" });
        }
      });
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
    chrome.notifications.create({
      type: "basic",
      iconUrl: "images/icon48.png",
      title: title,
      message: message,
      priority: 2
    });
  } catch (e) {}
}
