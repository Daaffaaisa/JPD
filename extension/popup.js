// Popup script for JPD Integration Module (Dual Language ID & EN, Chromium & Firefox MV3)
document.addEventListener("DOMContentLoaded", () => {
  const _jpdExt = (typeof globalThis !== "undefined" && globalThis.jpdExt) || null;
  const _extRaw =
    (_jpdExt && _jpdExt.raw) ||
    (typeof browser !== "undefined" ? browser : (typeof chrome !== "undefined" ? chrome : null));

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
      status_connected_native: "Aplikasi belum berjalan (Native Host siap membuka JPD)",
      status_disconnected: "Aplikasi Belum Aktif (Buka Just Press Download)",
      status_token_missing: "Token belum ada — Muat ulang ekstensi (Reload the extension)",
      status_host_missing: "Native Host Belum Terdaftar — Jalankan register_extension.py / Installer JPD",
      status_port_in_use: "Server tidak terverifikasi — Port 19900 sedang dipakai program lain",
      status_browser_disabled: "Integrasi browser ini dinonaktifkan di Pengaturan JPD",
      status_loopback_revoked: "Izin akses lokal (127.0.0.1) dicabut — Aktifkan kembali izin situs di halaman ekstensi",
      status_ext_outdated: "Ekstensi usang — Perbarui atau muat ulang ekstensi JPD",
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
      status_connected_native: "App not running (Native Host ready to launch JPD)",
      status_disconnected: "Application Offline (Launch Just Press Download)",
      status_token_missing: "Token missing — Reload the extension",
      status_host_missing: "Native Host Not Registered — Run JPD Installer / register_extension.py",
      status_port_in_use: "Unverified server — Port 19900 is in use by another program",
      status_browser_disabled: "Integration for this browser is disabled in JPD Settings",
      status_loopback_revoked: "Loopback permission (127.0.0.1) revoked — Re-enable site access in extension settings",
      status_ext_outdated: "Extension outdated — Update or reload the JPD extension",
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
      !_extRaw ||
      !_extRaw.permissions ||
      typeof _extRaw.permissions.contains !== "function"
    ) {
      cookiePermissionGranted = false;
      updateCookieAuthUI();
      return;
    }
    const q = { permissions: ["cookies"], origins: [activeOriginPattern] };
    try {
      if (_jpdExt) {
        _jpdExt.permissionsContains(q, (granted) => {
          cookiePermissionGranted = Boolean(granted);
          updateCookieAuthUI();
        });
      } else {
        _extRaw.permissions.contains(q, (granted) => {
          cookiePermissionGranted = Boolean(granted && !(_extRaw.runtime && _extRaw.runtime.lastError));
          updateCookieAuthUI();
        });
      }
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

  function _notifyTabSafe(tabId, msg) {
    if (!tabId) return;
    if (_jpdExt) {
      _jpdExt.sendTabMessage(tabId, msg);
      return;
    }
    if (_extRaw && _extRaw.tabs && _extRaw.tabs.sendMessage) {
      try {
        const res = _extRaw.tabs.sendMessage(tabId, msg);
        if (res && typeof res.catch === "function") res.catch(() => {});
      } catch (e) {}
    }
  }

  function setLanguage(lang) {
    currentLang = (lang === "en") ? "en" : "id";
    try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
    try { localStorage.setItem("jpd_language_manual", "true"); } catch (e) {}

    if (_jpdExt) {
      _jpdExt.storageSet({ jpd_language: currentLang });
      _jpdExt.tabsQuery({}, (tabs) => {
        if (tabs) {
          tabs.forEach((t) => {
            if (t && t.id) _notifyTabSafe(t.id, { action: "jpd_set_language", language: currentLang });
          });
        }
      });
    } else if (_extRaw && _extRaw.storage && _extRaw.storage.local) {
      _extRaw.storage.local.set({ jpd_language: currentLang });
      if (_extRaw.tabs && _extRaw.tabs.query) {
        _extRaw.tabs.query({}, (tabs) => {
          if (tabs) {
            tabs.forEach((t) => {
              if (t && t.id) _notifyTabSafe(t.id, { action: "jpd_set_language", language: currentLang });
            });
          }
        });
      }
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

    const payload = {
      jpd_blacklist_domains: blockedDomains,
      jpd_blacklist_pages: blockedPages,
    };
    const afterSave = () => {
      updateSiteToggleUI();
      renderExclusionList();
      if (callback) callback();
    };
    if (_jpdExt) {
      _jpdExt.storageSet(payload, afterSave);
    } else if (_extRaw && _extRaw.storage && _extRaw.storage.local) {
      _extRaw.storage.local.set(payload, afterSave);
    } else {
      afterSave();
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
            if (activeTab && activeTab.id) {
              _notifyTabSafe(activeTab.id, { action: "jpd_unblock_and_show" });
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
            if (activeTab && activeTab.id) {
              _notifyTabSafe(activeTab.id, { action: "jpd_unblock_and_show" });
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
          if (activeTab && activeTab.id) {
            _notifyTabSafe(activeTab.id, { action: "jpd_unblock_and_show" });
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
      const m = _jpdExt
        ? _jpdExt.getManifest()
        : (_extRaw && _extRaw.runtime && typeof _extRaw.runtime.getManifest === "function"
          ? _extRaw.runtime.getManifest()
          : null);
      if (!m) return true;
      return Array.isArray(m.optional_host_permissions) && m.optional_host_permissions.length > 0;
    } catch (e) {
      return true;
    }
  }

  // Synchronous user-gesture handler for optional per-origin cookie permission
  if (includeLoginBtn) {
    includeLoginBtn.addEventListener("click", () => {
      if (!activeOriginPattern || !_extRaw || !_extRaw.permissions) {
        return;
      }
      const useOptOrigins = hasOptionalHostPermissions();
      if (!cookiePermissionGranted) {
        const reqPayload = useOptOrigins
          ? { permissions: ["cookies"], origins: [activeOriginPattern] }
          : { permissions: ["cookies"] };
        const onReqDone = (granted) => {
          cookiePermissionGranted = Boolean(granted);
          updateCookieAuthUI();
        };
        if (_jpdExt) {
          _jpdExt.permissionsRequest(reqPayload, onReqDone);
        } else {
          _extRaw.permissions.request(reqPayload, (granted) => {
            onReqDone(Boolean(granted && !(_extRaw.runtime && _extRaw.runtime.lastError)));
          });
        }
      } else if (typeof _extRaw.permissions.remove === "function") {
        const remPayload = useOptOrigins
          ? { origins: [activeOriginPattern] }
          : { permissions: ["cookies"] };
        const onRemDone = (removed) => {
          if (removed) cookiePermissionGranted = false;
          refreshCookiePermissionState();
        };
        if (_jpdExt) {
          _jpdExt.permissionsRemove(remPayload, onRemDone);
        } else {
          _extRaw.permissions.remove(remPayload, onRemDone);
        }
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

  const onStorageExclusions = (res) => {
    if (res && res.jpd_blacklist_domains) {
      blockedDomains = res.jpd_blacklist_domains;
    }
    if (res && res.jpd_blacklist_pages) {
      blockedPages = res.jpd_blacklist_pages;
    }
    updateSiteToggleUI();
    renderExclusionList();
  };
  if (_jpdExt) {
    _jpdExt.storageGet(["jpd_blacklist_domains", "jpd_blacklist_pages"], onStorageExclusions);
  } else if (_extRaw && _extRaw.storage && _extRaw.storage.local) {
    _extRaw.storage.local.get(["jpd_blacklist_domains", "jpd_blacklist_pages"], onStorageExclusions);
  }

  const onActiveTab = (tabs) => {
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
  };
  if (_jpdExt) {
    _jpdExt.tabsQuery({ active: true, currentWindow: true }, onActiveTab);
  } else if (_extRaw && _extRaw.tabs && _extRaw.tabs.query) {
    _extRaw.tabs.query({ active: true, currentWindow: true }, onActiveTab);
  }

  const onLangLoaded = (items) => {
    if (items && items.jpd_language) {
      currentLang = items.jpd_language;
      try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
      applyLanguage();
    }
  };
  if (_jpdExt) {
    _jpdExt.storageGet({ jpd_language: currentLang }, onLangLoaded);
  } else if (_extRaw && _extRaw.storage && _extRaw.storage.local) {
    _extRaw.storage.local.get({ jpd_language: currentLang }, onLangLoaded);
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

  function compareSemver(a, b) {
    const pa = String(a || "0.0.0").split(".").map((n) => parseInt(n, 10) || 0);
    const pb = String(b || "0.0.0").split(".").map((n) => parseInt(n, 10) || 0);
    for (let i = 0; i < 3; i++) {
      const va = pa[i] || 0;
      const vb = pb[i] || 0;
      if (va < vb) return -1;
      if (va > vb) return 1;
    }
    return 0;
  }

  function getCurrentExtensionVersion() {
    try {
      const m = _jpdExt
        ? _jpdExt.getManifest()
        : (_extRaw && _extRaw.runtime && typeof _extRaw.runtime.getManifest === "function"
          ? _extRaw.runtime.getManifest()
          : null);
      return (m && typeof m.version === "string") ? m.version : "1.3.0";
    } catch (e) {
      return "1.3.0";
    }
  }

  function checkLoopbackPermission(cb) {
    if (!_extRaw || !_extRaw.permissions || typeof _extRaw.permissions.contains !== "function") {
      cb(true);
      return;
    }
    const q = { origins: ["http://127.0.0.1:19900/*"] };
    try {
      if (_jpdExt) {
        _jpdExt.permissionsContains(q, (granted) => cb(Boolean(granted)));
      } else {
        _extRaw.permissions.contains(q, (granted) => {
          cb(Boolean(granted && !(_extRaw.runtime && _extRaw.runtime.lastError)));
        });
      }
    } catch (e) {
      cb(true);
    }
  }

  function checkStatus() {
    const runHandshakeAndPing = () => {
      const handleNativeResult = (nativeResp, nativeErr) => {
        if (nativeResp && nativeResp.code === "browser_disabled") {
          setStatus(false, tr("status_browser_disabled"));
          return;
        }
        if (nativeResp && nativeResp.code === "forbidden_caller") {
          setStatus(false, tr("status_token_missing"));
          return;
        }
        const nativeOk = Boolean(!nativeErr && nativeResp && nativeResp.status === "ok");
        const errMsg = nativeErr ? String(nativeErr.message || nativeErr) : "";
        const hostMissing = Boolean(nativeErr && /not found|no such native/i.test(errMsg));
        const hasToken = Boolean(nativeOk && typeof nativeResp.token === "string" && nativeResp.token);
        const proofKey = (nativeOk && nativeResp.proofKey) ? nativeResp.proofKey : "";

        if (nativeOk && (!hasToken || !proofKey)) {
          setStatus(false, tr("status_token_missing"));
          return;
        }

        verifyPopupPingHmac(proofKey)
          .then((res) => {
            if (res.ok) {
              if (!hasToken) {
                setStatus(false, tr("status_token_missing"));
                return;
              }
              const minVer = res.data && typeof res.data.minExtensionVersion === "string" ? res.data.minExtensionVersion : "";
              if (minVer && compareSemver(getCurrentExtensionVersion(), minVer) < 0) {
                setStatus(false, tr("status_ext_outdated"));
                return;
              }
              setStatus(true, tr("status_connected_http"));
              let hasManual = false;
              try { hasManual = localStorage.getItem("jpd_language_manual") === "true"; } catch (e) {}
              if (!hasManual && res.data && res.data.language && res.data.language !== currentLang) {
                currentLang = res.data.language;
                try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
                if (_jpdExt) {
                  _jpdExt.storageSet({ jpd_language: currentLang });
                } else if (_extRaw && _extRaw.storage && _extRaw.storage.local) {
                  _extRaw.storage.local.set({ jpd_language: currentLang });
                }
                applyLanguage();
              }
            } else if (res.impostor) {
              setStatus(false, tr("status_port_in_use"));
            } else if (nativeOk) {
              setStatus(true, tr("status_connected_native"));
            } else if (hostMissing) {
              setStatus(false, tr("status_host_missing"));
            } else {
              setStatus(false, tr("status_disconnected"));
            }
          })
          .catch(() => {
            if (nativeOk) {
              setStatus(true, tr("status_connected_native"));
            } else if (hostMissing) {
              setStatus(false, tr("status_host_missing"));
            } else {
              setStatus(false, tr("status_disconnected"));
            }
          });
      };

      if (_jpdExt && _extRaw && _extRaw.runtime && typeof _extRaw.runtime.sendNativeMessage === "function") {
        _jpdExt.sendNativeMessage("com.justpressdownload.host", { action: "get_token" }, handleNativeResult);
      } else if (_extRaw && _extRaw.runtime && typeof _extRaw.runtime.sendNativeMessage === "function") {
        _extRaw.runtime.sendNativeMessage("com.justpressdownload.host", { action: "get_token" }, (nativeResp) => {
          handleNativeResult(nativeResp, _extRaw.runtime.lastError || null);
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
    };

    checkLoopbackPermission((granted) => {
      if (!granted) {
        setStatus(false, tr("status_loopback_revoked"));
        return;
      }
      runHandshakeAndPing();
    });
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
    const onDispatchDone = (response, err) => {
      downloadBtn.disabled = false;
      downloadBtnText.textContent = tr("btn_send");
      if (err || (response && response.status === "error")) {
        alert((response && response.error) ? response.error : tr("alert_fail"));
      } else {
        urlInput.value = "";
        alert(tr("alert_success"));
      }
    };
    if (_jpdExt && _extRaw && _extRaw.runtime && _extRaw.runtime.sendMessage) {
      _jpdExt.sendMessage({ action: "download", url: url, referer: referer }, onDispatchDone);
    } else if (_extRaw && _extRaw.runtime && _extRaw.runtime.sendMessage) {
      _extRaw.runtime.sendMessage(
        { action: "download", url: url, referer: referer },
        (response) => onDispatchDone(response, _extRaw.runtime.lastError || null)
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
