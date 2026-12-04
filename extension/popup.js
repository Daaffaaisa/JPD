// Popup script for JPD Integration Module (Dual Language ID & EN, Minimal Permissions)
document.addEventListener("DOMContentLoaded", () => {
  const statusDiv = document.getElementById("status");
  const statusText = document.getElementById("status-text") || statusDiv;
  const urlInput = document.getElementById("urlInput");
  const downloadBtn = document.getElementById("downloadBtn");
  const downloadBtnText = document.getElementById("downloadBtnText") || downloadBtn;
  const lblUrl = document.getElementById("lblUrl");
  const hintText = document.getElementById("hintText");
  const langToggleBtn = document.getElementById("langToggleBtn");
  const lblLanguage = document.getElementById("lblLanguage");
  const langBtnId = document.getElementById("langBtnId");
  const langBtnEn = document.getElementById("langBtnEn");

  // Site Exclusion DOM Elements
  const siteToggleSection = document.getElementById("siteToggleSection");
  const siteDomainLabel = document.getElementById("siteDomainLabel");
  const siteToggleSwitch = document.getElementById("siteToggleSwitch");
  const exclusionAccordionHeader = document.getElementById("exclusionAccordionHeader");
  const exclusionAccordionTitle = document.getElementById("exclusionAccordionTitle");
  const exclusionCount = document.getElementById("exclusionCount");
  const accordionArrow = document.getElementById("accordionArrow");
  const exclusionList = document.getElementById("exclusionList");
  const exclusionEmptyText = document.getElementById("exclusionEmptyText");
  const exclusionItems = document.getElementById("exclusionItems");

  // Optional Per-Origin Cookie Authorization Elements
  const includeLoginBtn = document.getElementById("includeLoginBtn");
  const includeLoginBtnText = document.getElementById("includeLoginBtnText") || includeLoginBtn;
  const cookieAuthHint = document.getElementById("cookieAuthHint");

  let currentLang = "id";
  try {
    const cached = localStorage.getItem("jpd_language");
    if (cached) currentLang = cached;
  } catch (e) {}

  let activeTab = null;
  let activeDomain = "";
  let activeOriginPattern = "";
  let activeCleanUrl = "";
  let cookiePermissionGranted = false;
  let blockedDomains = [];
  let blockedPages = [];

  const STRINGS = {
    id: {
      status_checking: "Memeriksa koneksi host...",
      status_connected_http: "Just Press Download (JPD) Terhubung (Port 19900)",
      status_connected_native: "Just Press Download (JPD) Host Terhubung (Native IPC)",
      status_disconnected: "Aplikasi Belum Aktif (Buka Just Press Download)",
      status_port_in_use: "Port 19900 sedang dipakai program lain",
      status_browser_disabled: "Integrasi browser ini dinonaktifkan di Pengaturan JPD",
      label_url: "Unduh Tautan Langsung:",
      btn_send: "+ Kirim ke Just Press Download",
      btn_sending: "Mengirim...",
      hint: "Otomatis mencegat unduhan berkas dari Chromium & Firefox",
      alert_empty: "Masukkan tautan URL unduhan terlebih dahulu",
      alert_success: "Tugas unduhan berhasil dikirim ke Just Press Download (JPD)!",
      alert_fail: "Gagal mengirim tugas: Pastikan Just Press Download (JPD) aktif.",
      lang_btn: "ID 🇮🇩",
      site_toggle_active: "Cegat di ",
      site_toggle_unsupported: "Halaman Sistem Browser",
      cookie_btn_grant: "Include login for this site (Sertakan login)",
      cookie_btn_granted: "✓ Login situs disertakan (Klik untuk cabut)",
      cookie_btn_unsupported: "Login situs tidak berlaku di halaman sistem",
      cookie_hint_default: "Izin cookie opsional hanya untuk situs ini; unduhan publik tetap berjalan tanpa cookie.",
      cookie_hint_granted: "Cookie sesi untuk origin ini diizinkan dikirim ke aplikasi lokal JPD saat mengunduh.",
      exclusion_title: "Daftar Pengecualian",
      exclusion_empty: "Belum ada situs yang dinonaktifkan.",
      exclusion_badge_site: "Situs",
      exclusion_badge_page: "Halaman",
      exclusion_delete_tip: "Hapus dari daftar pengecualian",
      label_language: "Bahasa / Language:"
    },
    en: {
      status_checking: "Checking host connection...",
      status_connected_http: "Just Press Download (JPD) Connected (Port 19900)",
      status_connected_native: "Just Press Download (JPD) Host Connected (Native IPC)",
      status_disconnected: "Application Offline (Launch Just Press Download)",
      status_port_in_use: "Port 19900 is in use by another program",
      status_browser_disabled: "Integration for this browser is disabled in JPD Settings",
      label_url: "Direct Download URL:",
      btn_send: "+ Send to Just Press Download",
      btn_sending: "Sending...",
      hint: "Automatically intercepts file downloads from Chromium & Firefox",
      alert_empty: "Please enter a download URL first",
      alert_success: "Download task dispatched to Just Press Download (JPD) successfully!",
      alert_fail: "Failed to dispatch: Ensure Just Press Download (JPD) is running.",
      lang_btn: "EN 🇬🇧",
      site_toggle_active: "Intercept on ",
      site_toggle_unsupported: "Browser System Page",
      cookie_btn_grant: "Include login for this site",
      cookie_btn_granted: "✓ Site login included (Click to revoke)",
      cookie_btn_unsupported: "Site login unavailable on system pages",
      cookie_hint_default: "Optional per-site cookie permission; public downloads always proceed without cookies.",
      cookie_hint_granted: "Session cookies for this origin are authorized for local JPD downloads.",
      exclusion_title: "Excluded Sites",
      exclusion_empty: "No disabled sites yet.",
      exclusion_badge_site: "Site",
      exclusion_badge_page: "Page",
      exclusion_delete_tip: "Remove from exclusion list",
      label_language: "Language / Bahasa:"
    }
  };

  function tr(key) {
    const tbl = STRINGS[currentLang] || STRINGS.id;
    return tbl[key] || STRINGS.id[key] || key;
  }

  function updateCookieAuthUI() {
    if (!includeLoginBtn || !includeLoginBtnText) return;
    if (!activeOriginPattern) {
      includeLoginBtn.disabled = true;
      includeLoginBtn.classList.remove("granted");
      includeLoginBtnText.textContent = tr("cookie_btn_unsupported");
      if (cookieAuthHint) cookieAuthHint.textContent = tr("cookie_hint_default");
      return;
    }
    includeLoginBtn.disabled = false;
    includeLoginBtn.classList.toggle("granted", Boolean(cookiePermissionGranted));
    includeLoginBtnText.textContent = cookiePermissionGranted
      ? tr("cookie_btn_granted")
      : tr("cookie_btn_grant");
    if (cookieAuthHint) {
      cookieAuthHint.textContent = cookiePermissionGranted
        ? tr("cookie_hint_granted")
        : tr("cookie_hint_default");
    }
  }

  function refreshCookiePermissionState() {
    if (
      !activeOriginPattern ||
      typeof chrome === "undefined" ||
      !chrome.permissions ||
      typeof chrome.permissions.contains !== "function"
    ) {
      cookiePermissionGranted = false;
      updateCookieAuthUI();
      return;
    }
    try {
      chrome.permissions.contains(
        { permissions: ["cookies"], origins: [activeOriginPattern] },
        (granted) => {
          cookiePermissionGranted = Boolean(granted && !(chrome.runtime && chrome.runtime.lastError));
          updateCookieAuthUI();
        }
      );
    } catch (e) {
      cookiePermissionGranted = false;
      updateCookieAuthUI();
    }
  }

  function applyLanguage() {
    if (lblUrl) lblUrl.textContent = tr("label_url");
    if (downloadBtnText) downloadBtnText.textContent = tr("btn_send");
    if (hintText) hintText.textContent = tr("hint");
    if (lblLanguage) lblLanguage.textContent = tr("label_language");
    if (langToggleBtn) langToggleBtn.textContent = tr("lang_btn");
    if (langBtnId) langBtnId.classList.toggle("active", currentLang === "id");
    if (langBtnEn) langBtnEn.classList.toggle("active", currentLang === "en");
    if (exclusionAccordionTitle) exclusionAccordionTitle.textContent = tr("exclusion_title");
    if (exclusionEmptyText) exclusionEmptyText.textContent = tr("exclusion_empty");
    updateSiteToggleUI();
    updateCookieAuthUI();
    renderExclusionList();
  }

  function setLanguage(lang) {
    currentLang = (lang === "en") ? "en" : "id";
    try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
    try { localStorage.setItem("jpd_language_manual", "true"); } catch (e) {}

    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      chrome.storage.local.set({ jpd_language: currentLang });
    }

    if (typeof chrome !== "undefined" && chrome.tabs && chrome.tabs.query) {
      chrome.tabs.query({}, (tabs) => {
        if (tabs) {
          tabs.forEach((t) => {
            if (t && t.id && chrome.tabs.sendMessage) {
              try {
                const res = chrome.tabs.sendMessage(t.id, { action: "jpd_set_language", language: currentLang });
                if (res && typeof res.catch === "function") res.catch(() => {});
              } catch (e) {}
            }
          });
        }
      });
    }

    applyLanguage();
  }

  function isCurrentSiteBlocked() {
    if (!activeDomain) return false;
    for (let d of blockedDomains) {
      if (activeDomain === d || activeDomain.endsWith("." + d)) return true;
    }
    for (let p of blockedPages) {
      if (activeCleanUrl && activeCleanUrl.toLowerCase() === p.toLowerCase()) return true;
    }
    return false;
  }

  function updateSiteToggleUI() {
    if (!siteToggleSection || !siteDomainLabel || !siteToggleSwitch) return;
    if (!activeDomain) {
      siteDomainLabel.textContent = tr("site_toggle_unsupported");
      siteToggleSwitch.disabled = true;
      siteToggleSwitch.checked = false;
      return;
    }
    siteToggleSwitch.disabled = false;
    siteDomainLabel.textContent = tr("site_toggle_active") + activeDomain;
    siteToggleSwitch.checked = !isCurrentSiteBlocked();
  }

  function saveExclusions(callback) {
    try {
      localStorage.setItem("jpd_blacklist_domains", JSON.stringify(blockedDomains));
      localStorage.setItem("jpd_blacklist_pages", JSON.stringify(blockedPages));
    } catch (e) {}

    if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
      chrome.storage.local.set({
        jpd_blacklist_domains: blockedDomains,
        jpd_blacklist_pages: blockedPages,
      }, () => {
        updateSiteToggleUI();
        renderExclusionList();
        if (callback) callback();
      });
    } else {
      updateSiteToggleUI();
      renderExclusionList();
      if (callback) callback();
    }
  }

  function createExclusionRow(badgeClass, badgeLabel, valueText, onDeleteClick) {
    const item = document.createElement("div");
    item.className = "exclusion-item";

    const meta = document.createElement("div");
    meta.className = "exclusion-meta";

    const badge = document.createElement("span");
    badge.className = `badge-type ${badgeClass}`;
    badge.textContent = badgeLabel;

    const textSpan = document.createElement("span");
    textSpan.className = "exclusion-text";
    textSpan.setAttribute("title", valueText);
    textSpan.textContent = valueText;

    meta.appendChild(badge);
    meta.appendChild(textSpan);

    const btnDel = document.createElement("button");
    btnDel.className = "btn-delete-exclusion";
    btnDel.setAttribute("title", tr("exclusion_delete_tip"));
    btnDel.textContent = "✕";
    btnDel.addEventListener("click", onDeleteClick);

    item.appendChild(meta);
    item.appendChild(btnDel);
    return item;
  }

  function renderExclusionList() {
    if (!exclusionItems || !exclusionCount || !exclusionEmptyText) return;
    const total = blockedDomains.length + blockedPages.length;
    exclusionCount.textContent = String(total);
    exclusionItems.replaceChildren();

    if (total === 0) {
      exclusionEmptyText.style.display = "block";
      return;
    }
    exclusionEmptyText.style.display = "none";

    blockedDomains.forEach((dom) => {
      const item = createExclusionRow("site", tr("exclusion_badge_site"), dom, () => {
        blockedDomains = blockedDomains.filter((d) => d !== dom);
        saveExclusions(() => {
          if (activeDomain && (activeDomain === dom || activeDomain.endsWith("." + dom))) {
            if (activeTab && activeTab.id && chrome.tabs && chrome.tabs.sendMessage) {
              try { chrome.tabs.sendMessage(activeTab.id, { action: "jpd_unblock_and_show" }); } catch (e) {}
            }
          }
        });
      });
      exclusionItems.appendChild(item);
    });

    blockedPages.forEach((pageUrl) => {
      const item = createExclusionRow("page", tr("exclusion_badge_page"), pageUrl, () => {
        blockedPages = blockedPages.filter((p) => p !== pageUrl);
        saveExclusions(() => {
          if (activeCleanUrl && activeCleanUrl.toLowerCase() === pageUrl.toLowerCase()) {
            if (activeTab && activeTab.id && chrome.tabs && chrome.tabs.sendMessage) {
              try { chrome.tabs.sendMessage(activeTab.id, { action: "jpd_unblock_and_show" }); } catch (e) {}
            }
          }
        });
      });
      exclusionItems.appendChild(item);
    });
  }

  if (exclusionAccordionHeader && exclusionList) {
    exclusionAccordionHeader.addEventListener("click", () => {
      const isClosed = exclusionList.style.display === "none";
      exclusionList.style.display = isClosed ? "block" : "none";
      if (accordionArrow) accordionArrow.style.transform = isClosed ? "rotate(180deg)" : "rotate(0deg)";
    });
  }

  if (siteToggleSwitch) {
    siteToggleSwitch.addEventListener("change", () => {
      if (!activeDomain) return;
      const isNowEnabled = siteToggleSwitch.checked;
      if (isNowEnabled) {
        blockedDomains = blockedDomains.filter((d) => d !== activeDomain && !activeDomain.endsWith("." + d));
        if (activeCleanUrl) {
          blockedPages = blockedPages.filter((p) => p.toLowerCase() !== activeCleanUrl.toLowerCase());
        }
        saveExclusions(() => {
          if (activeTab && activeTab.id && chrome.tabs && chrome.tabs.sendMessage) {
            try { chrome.tabs.sendMessage(activeTab.id, { action: "jpd_unblock_and_show" }); } catch (e) {}
          }
        });
      } else {
        if (!blockedDomains.includes(activeDomain)) {
          blockedDomains.push(activeDomain);
          saveExclusions();
        }
      }
    });
  }

  function hasOptionalHostPermissions() {
    try {
      const m =
        typeof chrome !== "undefined" &&
        chrome.runtime &&
        typeof chrome.runtime.getManifest === "function"
          ? chrome.runtime.getManifest()
          : null;
      if (!m) return true;
      return Array.isArray(m.optional_host_permissions) && m.optional_host_permissions.length > 0;
    } catch (e) {
      return true;
    }
  }

  // Synchronous user-gesture handler for optional per-origin cookie permission
  if (includeLoginBtn) {
    includeLoginBtn.addEventListener("click", () => {
      if (!activeOriginPattern || typeof chrome === "undefined" || !chrome.permissions) {
        return;
      }
      const useOptOrigins = hasOptionalHostPermissions();
      if (!cookiePermissionGranted) {
        const reqPayload = useOptOrigins
          ? { permissions: ["cookies"], origins: [activeOriginPattern] }
          : { permissions: ["cookies"] };
        chrome.permissions.request(
          reqPayload,
          (granted) => {
            cookiePermissionGranted = Boolean(granted && !(chrome.runtime && chrome.runtime.lastError));
            updateCookieAuthUI();
          }
        );
      } else if (typeof chrome.permissions.remove === "function") {
        const remPayload = useOptOrigins
          ? { origins: [activeOriginPattern] }
          : { permissions: ["cookies"] };
        chrome.permissions.remove(
          remPayload,
          (removed) => {
            if (removed) cookiePermissionGranted = false;
            refreshCookiePermissionState();
          }
        );
      }
    });
  }

  try {
    const cd = localStorage.getItem("jpd_blacklist_domains");
    if (cd) blockedDomains = JSON.parse(cd);
  } catch (e) {}
  try {
    const cp = localStorage.getItem("jpd_blacklist_pages");
    if (cp) blockedPages = JSON.parse(cp);
  } catch (e) {}

  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
    chrome.storage.local.get(["jpd_blacklist_domains", "jpd_blacklist_pages"], (res) => {
      if (res && res.jpd_blacklist_domains) {
        blockedDomains = res.jpd_blacklist_domains;
      }
      if (res && res.jpd_blacklist_pages) {
        blockedPages = res.jpd_blacklist_pages;
      }
      updateSiteToggleUI();
      renderExclusionList();
    });
  }

  if (typeof chrome !== "undefined" && chrome.tabs && chrome.tabs.query) {
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
      if (tabs && tabs[0] && tabs[0].url) {
        activeTab = tabs[0];
        try {
          const u = new URL(activeTab.url);
          if (u.protocol === "http:" || u.protocol === "https:") {
            activeDomain = u.hostname.toLowerCase();
            activeOriginPattern = `${u.protocol}//${u.hostname}/*`;
            activeCleanUrl = u.origin + u.pathname;
          } else {
            activeDomain = "";
            activeOriginPattern = "";
          }
        } catch (e) {
          activeDomain = "";
          activeOriginPattern = "";
        }
      }
      updateSiteToggleUI();
      refreshCookiePermissionState();
    });
  }

  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
    chrome.storage.local.get({ jpd_language: currentLang }, (items) => {
      if (items && items.jpd_language) {
        currentLang = items.jpd_language;
        try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
        applyLanguage();
      }
    });
  }

  if (langBtnId) {
    langBtnId.addEventListener("click", () => setLanguage("id"));
  }
  if (langBtnEn) {
    langBtnEn.addEventListener("click", () => setLanguage("en"));
  }
  if (langToggleBtn) {
    langToggleBtn.addEventListener("click", () => setLanguage(currentLang === "id" ? "en" : "id"));
  }

  function setStatus(online, text) {
    if (online) {
      statusDiv.classList.add("online");
      statusDiv.classList.remove("offline");
      statusText.textContent = text || tr("status_connected_http");
    } else {
      statusDiv.classList.remove("online");
      statusDiv.classList.add("offline");
      statusText.textContent = text || tr("status_disconnected");
    }
  }

  async function verifyPopupPingHmac(proofKeyHex) {
    const arr = new Uint8Array(16);
    if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
      crypto.getRandomValues(arr);
    } else {
      for (let i = 0; i < 16; i++) arr[i] = Math.floor(Math.random() * 256);
    }
    const nonce = Array.from(arr).map((b) => b.toString(16).padStart(2, "0")).join("");
    const resp = await fetch(`http://127.0.0.1:19900/api/ping?nonce=${nonce}`);
    if (!resp || !resp.ok) return { ok: false, impostor: true };
    const data = await resp.json();
    if (!data || data.status !== "ok") return { ok: false, impostor: true };
    if (!proofKeyHex || typeof crypto === "undefined" || !crypto.subtle) {
      return { ok: true, impostor: false, data };
    }
    if (String(data.nonce || "") !== nonce || typeof data.proof !== "string" || data.proof.length !== 64) {
      return { ok: false, impostor: true };
    }
    const keyBytes = new Uint8Array(32);
    for (let i = 0; i < 64; i += 2) keyBytes[i / 2] = parseInt(proofKeyHex.slice(i, i + 2), 16);
    const key = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(`jpd-pong-v1|${nonce}`));
    const expected = Array.from(new Uint8Array(sig)).map((b) => b.toString(16).padStart(2, "0")).join("");
    let diff = 0;
    const given = data.proof.toLowerCase();
    for (let i = 0; i < 64; i++) diff |= given.charCodeAt(i) ^ expected.charCodeAt(i);
    return diff === 0 ? { ok: true, impostor: false, data } : { ok: false, impostor: true };
  }

  function checkStatus() {
    if (typeof chrome !== "undefined" && chrome.runtime && typeof chrome.runtime.sendNativeMessage === "function") {
      chrome.runtime.sendNativeMessage("com.justpressdownload.host", { action: "get_token" }, (nativeResp) => {
        if (nativeResp && nativeResp.code === "browser_disabled") {
          setStatus(false, tr("status_browser_disabled"));
          return;
        }
        const proofKey = (nativeResp && nativeResp.status === "ok" && nativeResp.proofKey) ? nativeResp.proofKey : "";
        verifyPopupPingHmac(proofKey)
          .then((res) => {
            if (res.ok) {
              setStatus(true, tr("status_connected_http"));
              let hasManual = false;
              try { hasManual = localStorage.getItem("jpd_language_manual") === "true"; } catch (e) {}
              if (!hasManual && res.data && res.data.language && res.data.language !== currentLang) {
                currentLang = res.data.language;
                try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
                if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.local) {
                  chrome.storage.local.set({ jpd_language: currentLang });
                }
                applyLanguage();
              }
            } else if (res.impostor) {
              setStatus(false, tr("status_port_in_use"));
            } else if (!chrome.runtime.lastError && nativeResp && nativeResp.status === "ok") {
              setStatus(true, tr("status_connected_native"));
            } else {
              setStatus(false, tr("status_disconnected"));
            }
          })
          .catch(() => {
            if (!chrome.runtime.lastError && nativeResp && nativeResp.status === "ok") {
              setStatus(true, tr("status_connected_native"));
            } else {
              setStatus(false, tr("status_disconnected"));
            }
          });
      });
    } else {
      fetch("http://127.0.0.1:19900/api/ping")
        .then((r) => r.json())
        .then((data) => {
          if (data && data.status === "ok") setStatus(true, tr("status_connected_http"));
          else setStatus(false, tr("status_disconnected"));
        })
        .catch(() => setStatus(false, tr("status_disconnected")));
    }
  }

  downloadBtn.addEventListener("click", () => {
    const url = urlInput.value.trim();
    if (!url) {
      alert(tr("alert_empty"));
      urlInput.focus();
      return;
    }

    downloadBtnText.textContent = tr("btn_sending");
    downloadBtn.disabled = true;

    const referer = activeTab && activeTab.url ? activeTab.url : "";
    if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.sendMessage) {
      chrome.runtime.sendMessage(
        { action: "download", url: url, referer: referer },
        (response) => {
          downloadBtn.disabled = false;
          downloadBtnText.textContent = tr("btn_send");
          if (chrome.runtime.lastError || (response && response.status === "error")) {
            alert((response && response.error) ? response.error : tr("alert_fail"));
          } else {
            urlInput.value = "";
            alert(tr("alert_success"));
          }
        }
      );
    } else {
      downloadBtn.disabled = false;
      downloadBtnText.textContent = tr("btn_send");
      alert(tr("alert_fail"));
    }
  });

  applyLanguage();
  checkStatus();
});
