// JustPressDownload (JPD) Background Service Worker — Minimal File-Download Companion
const LOCAL_SERVER_URL = "http://127.0.0.1:19900";
const NATIVE_HOST = "com.justpressdownload.host";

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

// Handle messages from popup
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

  try {
    const controller = new AbortController();
    const abortTimeout = setTimeout(() => controller.abort(), 120);

    const resp = await fetch(`${LOCAL_SERVER_URL}/api/download`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal
    });
    clearTimeout(abortTimeout);
    clearTimeout(timer);

    if (resp.ok) {
      const data = await resp.json();
      showNotification("Just Press Download (JPD)", `Unduhan dimulai: ${title || url.slice(0, 40)}`);
      reply({ status: "ok", taskId: data.taskId });
      return;
    }
  } catch (err) {}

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
