// JustPressDownload (JPD) Content Script - Smart Corner-Persisted Draggable Download Panel
(function () {
  "use strict";

  if (window.__jpd_active) return;
  window.__jpd_active = true;

  const _jpdExt = (typeof globalThis !== "undefined" && globalThis.jpdExt) || null;
  const _extRaw =
    (_jpdExt && _jpdExt.raw) ||
    (typeof browser !== "undefined" ? browser : (typeof chrome !== "undefined" ? chrome : null));

  function _extStorageGet(keys, cb) {
    if (_jpdExt) {
      _jpdExt.storageGet(keys, cb);
    } else if (_extRaw && _extRaw.storage && _extRaw.storage.local && _extRaw.storage.local.get) {
      _extRaw.storage.local.get(keys, cb);
    }
  }

  function _extStorageSet(obj) {
    if (_jpdExt) {
      _jpdExt.storageSet(obj);
    } else if (_extRaw && _extRaw.storage && _extRaw.storage.local && _extRaw.storage.local.set) {
      _extRaw.storage.local.set(obj);
    }
  }

  function _extSendMessage(msg, cb) {
    if (_jpdExt) {
      _jpdExt.sendMessage(msg, (resp, _err) => {
        if (cb) cb(resp);
      });
    } else if (_extRaw && _extRaw.runtime && _extRaw.runtime.sendMessage) {
      _extRaw.runtime.sendMessage(msg, cb);
    }
  }

  let panel = null;
  let activeMediaEl = null;
  let currentTargetUrl = null;
  let currentTargetTitle = "";
  let hideTimeout = null;

  // Position persistence: free-form relative coordinates { relX, relY } + fallback corner
  function cornerToPos(corner) {
    switch (corner) {
      case "top-left": return { relX: 0.0, relY: 0.0 };
      case "bottom-left": return { relX: 0.0, relY: 1.0 };
      case "bottom-right": return { relX: 1.0, relY: 1.0 };
      case "top-right":
      default: return { relX: 1.0, relY: 0.0 };
    }
  }

  // Synchronously initialize preferredPos & preferredCorner from localStorage at the top
  let preferredPos = { relX: 1.0, relY: 0.0 };
  let preferredCorner = "top-right";
  let currentLang = "id";

  try {
    const cachedPos = localStorage.getItem("jpd_panel_position");
    if (cachedPos) {
      const parsed = JSON.parse(cachedPos);
      if (parsed && typeof parsed.relX === "number" && typeof parsed.relY === "number") {
        preferredPos = parsed;
      }
    } else {
      const cachedCorner = localStorage.getItem("jpd_panel_corner");
      if (cachedCorner) {
        preferredCorner = cachedCorner;
        preferredPos = cornerToPos(cachedCorner);
      }
    }
  } catch (e) {}

  // Exclusion & Blacklist State
  let blockedDomains = [];
  let blockedPages = [];

  function cleanUrlForCompare(rawUrl) {
    if (!rawUrl) return "";
    try {
      const u = new URL(rawUrl);
      return u.origin + u.pathname;
    } catch (e) {
      return rawUrl.split("#")[0].split("?")[0];
    }
  }

  function isSiteOrPageBlocked() {
    // 1. Per-tab session dismissal via sessionStorage
    try {
      if (sessionStorage.getItem("jpd_session_dismissed") === "true") {
        return true;
      }
    } catch (e) {}

    const host = window.location.hostname.toLowerCase();
    const currentClean = cleanUrlForCompare(window.location.href).toLowerCase();

    // 2. Check domain blacklist
    if (blockedDomains && blockedDomains.length > 0) {
      for (let d of blockedDomains) {
        if (!d) continue;
        const dom = d.toLowerCase().trim();
        if (host === dom || host.endsWith("." + dom)) {
          return true;
        }
      }
    }

    // 3. Check page blacklist
    if (blockedPages && blockedPages.length > 0) {
      for (let p of blockedPages) {
        if (!p) continue;
        if (currentClean === cleanUrlForCompare(p).toLowerCase()) {
          return true;
        }
      }
    }

    return false;
  }

  try {
    const cachedDomains = localStorage.getItem("jpd_blacklist_domains");
    if (cachedDomains) blockedDomains = JSON.parse(cachedDomains);
  } catch (e) {}
  try {
    const cachedPages = localStorage.getItem("jpd_blacklist_pages");
    if (cachedPages) blockedPages = JSON.parse(cachedPages);
  } catch (e) {}

  _extStorageGet(["jpd_blacklist_domains", "jpd_blacklist_pages"], (res) => {
    if (res && res.jpd_blacklist_domains) {
      blockedDomains = res.jpd_blacklist_domains;
      try { localStorage.setItem("jpd_blacklist_domains", JSON.stringify(blockedDomains)); } catch (e) {}
    }
    if (res && res.jpd_blacklist_pages) {
      blockedPages = res.jpd_blacklist_pages;
      try { localStorage.setItem("jpd_blacklist_pages", JSON.stringify(blockedPages)); } catch (e) {}
    }
  });
  if (_extRaw && _extRaw.storage && _extRaw.storage.onChanged) {
    _extRaw.storage.onChanged.addListener((changes, area) => {
      if (area === "local") {
        if (changes.jpd_blacklist_domains) {
          blockedDomains = changes.jpd_blacklist_domains.newValue || [];
          try { localStorage.setItem("jpd_blacklist_domains", JSON.stringify(blockedDomains)); } catch (e) {}
          if (isSiteOrPageBlocked()) hidePanelNow();
        }
        if (changes.jpd_blacklist_pages) {
          blockedPages = changes.jpd_blacklist_pages.newValue || [];
          try { localStorage.setItem("jpd_blacklist_pages", JSON.stringify(blockedPages)); } catch (e) {}
          if (isSiteOrPageBlocked()) hidePanelNow();
        }
        if (changes.jpd_language) {
          currentLang = changes.jpd_language.newValue || "id";
          try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
          updatePanelTexts();
        }
        if (changes.jpd_panel_position && changes.jpd_panel_position.newValue) {
          preferredPos = changes.jpd_panel_position.newValue;
          try { localStorage.setItem("jpd_panel_position", JSON.stringify(preferredPos)); } catch (e) {}
          if (panel && activeMediaEl && panel.style.display !== "none") {
            applyCornerPosition(panel, activeMediaEl.getBoundingClientRect(), preferredPos);
          }
        }
        if (changes.jpd_panel_corner && changes.jpd_panel_corner.newValue) {
          preferredCorner = changes.jpd_panel_corner.newValue;
          try { localStorage.setItem("jpd_panel_corner", preferredCorner); } catch (e) {}
        }
      }
    });
  }

  // Live Unblock & Re-appearance Message Listener from Popup
  if (_extRaw && _extRaw.runtime && _extRaw.runtime.onMessage) {
    _extRaw.runtime.onMessage.addListener((msg, sender, sendResponse) => {
      if (msg && msg.action === "jpd_unblock_and_show") {
        try {
          sessionStorage.removeItem("jpd_session_dismissed");
        } catch (e) {}

        if (_extRaw && _extRaw.storage && _extRaw.storage.local) {
          _extStorageGet(["jpd_blacklist_domains", "jpd_blacklist_pages"], (res) => {
            if (res && res.jpd_blacklist_domains) blockedDomains = res.jpd_blacklist_domains;
            if (res && res.jpd_blacklist_pages) blockedPages = res.jpd_blacklist_pages;
            checkShortsAndVideos();
          });
        } else {
          checkShortsAndVideos();
        }
        if (sendResponse) sendResponse({ status: "ok" });
      }

      if (msg && msg.action === "jpd_set_language" && msg.language) {
        currentLang = msg.language;
        try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
        updatePanelTexts();
        if (sendResponse) sendResponse({ status: "ok" });
      }
    });
  }

  try {
    const cachedLang = localStorage.getItem("jpd_language");
    if (cachedLang) currentLang = cachedLang;
  } catch (e) {}

  const STRINGS = {
    id: {
      btn_download: "Download dengan JPD",
      toast_dragging: "Lepas untuk menyimpan posisi",
      toast_saved: "✔ Posisi tombol disimpan",
      drag_tooltip: "Tahan dan geser untuk memindahkan posisi tombol secara bebas ke mana saja",
      sending: "✔ Mengirim ke JPD...",
      error: "✕ Gagal membuka JPD",
      dismiss_title: "Opsi Sembunyikan Tombol",
      dismiss_session: "Sembunyikan kali ini saja",
      dismiss_page: "Jangan tampilkan di halaman ini",
      dismiss_domain: "Jangan tampilkan di seluruh website",
      toast_dismissed_session: "✔ Tombol disembunyikan untuk sesi ini",
      toast_dismissed_page: "✔ Tombol dinonaktifkan di halaman ini",
      toast_dismissed_domain: "✔ Tombol dinonaktifkan untuk "
    },
    en: {
      btn_download: "Download with JPD",
      toast_dragging: "Release to save position",
      toast_saved: "✔ Button position saved",
      drag_tooltip: "Click and drag to move download button freely anywhere",
      sending: "✔ Sending to JPD...",
      error: "✕ Failed to open JPD",
      dismiss_title: "Hide Button Options",
      dismiss_session: "Hide for this session",
      dismiss_page: "Never show on this page",
      dismiss_domain: "Never show on this website",
      toast_dismissed_session: "✔ Button hidden for this session",
      toast_dismissed_page: "✔ Button disabled on this page",
      toast_dismissed_domain: "✔ Button disabled for "
    }
  };

  function tr(key) {
    const tbl = STRINGS[currentLang] || STRINGS.id;
    return tbl[key] || STRINGS.id[key] || key;
  }

  function updatePanelTexts() {
    if (!panel) return;
    const btnText = panel.querySelector("#jpd-dl-btn-text");
    if (btnText) {
      btnText.textContent = tr("btn_download");
    }
    const dragHandle = panel.querySelector("#jpd-drag-handle");
    if (dragHandle) dragHandle.title = tr("drag_tooltip");
    const closeBtn = panel.querySelector("#jpd-close-btn");
    if (closeBtn) closeBtn.title = tr("dismiss_title");

    const popHeader = panel.querySelector("#jpd-popover-header-title");
    if (popHeader) popHeader.textContent = tr("dismiss_title");

    const optSession = panel.querySelector("#jpd-opt-session span:last-child");
    if (optSession) optSession.textContent = tr("dismiss_session");

    const optPage = panel.querySelector("#jpd-opt-page span:last-child");
    if (optPage) optPage.textContent = tr("dismiss_page");

    const optDomain = panel.querySelector("#jpd-opt-domain span:last-child");
    if (optDomain) {
      const h = window.location.hostname;
      optDomain.textContent = tr("dismiss_domain") + (h ? ` (${h})` : "");
    }

    const btnId = panel.querySelector("#jpd-popover-lang-id");
    const btnEn = panel.querySelector("#jpd-popover-lang-en");
    if (btnId) btnId.style.background = currentLang === "id" ? "#2563eb" : "rgba(255,255,255,0.08)";
    if (btnEn) btnEn.style.background = currentLang === "en" ? "#2563eb" : "rgba(255,255,255,0.08)";
  }
  const updatePanelLanguage = updatePanelTexts;

  let isDragging = false;
  let dragStartX = 0;
  let dragStartY = 0;
  let panelStartLeft = 0;
  let panelStartTop = 0;
  let hasMoved = false;

  // Asynchronously sync across browser tabs/domains via extension storage
  _extStorageGet({ jpd_panel_position: null, jpd_panel_corner: preferredCorner, jpd_language: currentLang }, (items) => {
    if (items && items.jpd_language) {
      currentLang = items.jpd_language;
      try { localStorage.setItem("jpd_language", currentLang); } catch (e) {}
    }
    if (items && items.jpd_panel_position) {
      preferredPos = items.jpd_panel_position;
      try {
        localStorage.setItem("jpd_panel_position", JSON.stringify(preferredPos));
      } catch (e) {}
    } else if (items && items.jpd_panel_corner) {
      preferredCorner = items.jpd_panel_corner;
      preferredPos = cornerToPos(preferredCorner);
      try {
        localStorage.setItem("jpd_panel_corner", preferredCorner);
      } catch (e) {}
    }
  });

  function getClosestCorner(pRect, mRect) {
    const pMidX = pRect.left + pRect.width / 2;
    const pMidY = pRect.top + pRect.height / 2;
    const mMidX = mRect.left + mRect.width / 2;
    const mMidY = mRect.top + mRect.height / 2;

    const isTop = pMidY < mMidY;
    const isLeft = pMidX < mMidX;

    if (isTop && !isLeft) return "top-right";
    if (isTop && isLeft) return "top-left";
    if (!isTop && isLeft) return "bottom-left";
    return "bottom-right";
  }

  function cornerToLabel(corner) {
    switch (corner) {
      case "top-left": return "Kiri Atas";
      case "bottom-left": return "Kiri Bawah";
      case "bottom-right": return "Kanan Bawah";
      case "top-right":
      default: return "Kanan Atas";
    }
  }

  function applyPanelPosition(p, rect, pos) {
    const pWidth = p.offsetWidth || 160;
    const pHeight = p.offsetHeight || 34;
    const margin = 10;

    const minLeft = rect.left + margin;
    const maxLeft = rect.left + rect.width - pWidth - margin;
    const minTop = rect.top + margin;
    const maxTop = rect.top + rect.height - pHeight - margin;

    let targetLeft;
    let targetTop;

    const effectivePos = (pos && typeof pos.relX === "number") ? pos : preferredPos;

    if (maxLeft >= minLeft) {
      targetLeft = minLeft + effectivePos.relX * (maxLeft - minLeft);
    } else {
      targetLeft = rect.left + margin;
    }

    if (maxTop >= minTop) {
      targetTop = minTop + effectivePos.relY * (maxTop - minTop);
    } else {
      targetTop = rect.top + margin;
    }

    const viewportLeft = Math.max(8, Math.min(window.innerWidth - pWidth - 8, targetLeft));
    const viewportTop = Math.max(8, Math.min(window.innerHeight - pHeight - 8, targetTop));

    p.style.left = `${Math.round(viewportLeft)}px`;
    p.style.top = `${Math.round(viewportTop)}px`;
    p.style.right = "auto";
    p.style.bottom = "auto";
  }

  function applyCornerPosition(p, rect, corner) {
    if (corner && typeof corner === "object" && typeof corner.relX === "number") {
      applyPanelPosition(p, rect, corner);
      return;
    }
    if (corner && typeof corner === "string") {
      applyPanelPosition(p, rect, cornerToPos(corner));
      return;
    }
    applyPanelPosition(p, rect, preferredPos);
  }

  function getOrCreatePanel() {
    if (panel && document.documentElement.contains(panel)) {
      return panel;
    }

    panel = document.createElement("div");
    panel.id = "jpd-overlay-panel";
    panel.style.cssText = `
      position: fixed !important;
      z-index: 2147483647 !important;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
      display: none;
      pointer-events: auto !important;
      user-select: none !important;
      transition: opacity 0.2s ease !important;
      opacity: 0;
    `;

    const SVG_NS = "http://www.w3.org/2000/svg";
    function _makeEl(tag, opts) {
      const el = document.createElement(tag);
      if (opts) {
        if (opts.id) el.id = opts.id;
        if (opts.className) el.className = opts.className;
        if (opts.title) el.title = opts.title;
        if (opts.type) el.type = opts.type;
        if (opts.style) el.style.cssText = opts.style;
        if (typeof opts.text === "string") el.textContent = opts.text;
      }
      return el;
    }
    function _makeSvg(attrs, children) {
      const makeNode = (t) =>
        typeof document.createElementNS === "function"
          ? document.createElementNS(SVG_NS, t)
          : document.createElement(t);
      const svg = makeNode("svg");
      Object.keys(attrs).forEach((k) => svg.setAttribute(k, attrs[k]));
      children.forEach(([tag, cAttrs]) => {
        const node = makeNode(tag);
        Object.keys(cAttrs).forEach((k) => node.setAttribute(k, cAttrs[k]));
        svg.appendChild(node);
      });
      return svg;
    }

    const panelContainer = _makeEl("div", {
      id: "jpd-panel-container",
      style:
        "display: inline-flex !important; align-items: center !important; background: rgba(15, 19, 29, 0.94) !important; " +
        "border: 1px solid rgba(255, 255, 255, 0.18) !important; border-radius: 6px !important; " +
        "box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5) !important; backdrop-filter: blur(8px) !important; overflow: hidden !important;"
    });

    const dragHandleEl = _makeEl("div", {
      id: "jpd-drag-handle",
      title: tr("drag_tooltip"),
      style:
        "display: inline-flex !important; align-items: center !important; justify-content: center !important; " +
        "padding: 6px 6px !important; background: rgba(255, 255, 255, 0.06) !important; cursor: grab !important; " +
        "color: #94a3b8 !important; border-right: 1px solid rgba(255, 255, 255, 0.1) !important;"
    });
    dragHandleEl.appendChild(
      _makeSvg(
        { width: "10", height: "12", viewBox: "0 0 10 12", fill: "currentColor" },
        [
          ["circle", { cx: "2.5", cy: "2", r: "1.2" }],
          ["circle", { cx: "7.5", cy: "2", r: "1.2" }],
          ["circle", { cx: "2.5", cy: "6", r: "1.2" }],
          ["circle", { cx: "7.5", cy: "6", r: "1.2" }],
          ["circle", { cx: "2.5", cy: "10", r: "1.2" }],
          ["circle", { cx: "7.5", cy: "10", r: "1.2" }]
        ]
      )
    );

    const dlBtnEl = _makeEl("div", {
      id: "jpd-dl-action-btn",
      style:
        "display: inline-flex !important; align-items: center !important; gap: 6px !important; " +
        "background: #2563eb !important; color: #ffffff !important; padding: 5px 11px !important; " +
        "cursor: pointer !important; font-size: 11px !important; font-weight: 600 !important; line-height: 1.2 !important;"
    });
    dlBtnEl.appendChild(
      _makeSvg(
        { width: "13", height: "13", viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2.5" },
        [
          ["path", { d: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }],
          ["polyline", { points: "7 10 12 15 17 10" }],
          ["line", { x1: "12", y1: "15", x2: "12", y2: "3" }]
        ]
      )
    );
    dlBtnEl.appendChild(_makeEl("span", { id: "jpd-dl-btn-text", text: tr("btn_download") }));

    const closeBtnEl = _makeEl("div", {
      id: "jpd-close-btn",
      className: "jpd-close-btn",
      title: tr("dismiss_title"),
      style:
        "display: inline-flex !important; align-items: center !important; justify-content: center !important; " +
        "padding: 6px 7px !important; background: rgba(255, 255, 255, 0.08) !important; cursor: pointer !important; " +
        "color: #cbd5e1 !important; border-left: 1px solid rgba(255, 255, 255, 0.12) !important; " +
        "transition: background 0.15s ease, color 0.15s ease !important;"
    });
    closeBtnEl.appendChild(
      _makeSvg(
        { width: "10", height: "10", viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": "2.5" },
        [
          ["line", { x1: "18", y1: "6", x2: "6", y2: "18" }],
          ["line", { x1: "6", y1: "6", x2: "18", y2: "18" }]
        ]
      )
    );

    panelContainer.appendChild(dragHandleEl);
    panelContainer.appendChild(dlBtnEl);
    panelContainer.appendChild(closeBtnEl);

    const dismissPopoverEl = _makeEl("div", {
      id: "jpd-dismiss-popover",
      className: "jpd-dismiss-popover",
      style:
        "display: none; position: absolute !important; top: calc(100% + 6px) !important; right: 0 !important; " +
        "min-width: 220px !important; background: #0f131d !important; border: 1px solid rgba(255, 255, 255, 0.18) !important; " +
        "border-radius: 8px !important; box-shadow: 0 10px 25px rgba(0, 0, 0, 0.7) !important; " +
        "backdrop-filter: blur(10px) !important; padding: 5px !important; z-index: 2147483647 !important; font-size: 11px !important;"
    });
    dismissPopoverEl.appendChild(
      _makeEl("div", {
        id: "jpd-popover-header-title",
        text: tr("dismiss_title"),
        style:
          "padding: 4px 8px 6px; font-weight: 700; color: #94a3b8; font-size: 10px; text-transform: uppercase; " +
          "letter-spacing: 0.5px; border-bottom: 1px solid rgba(255,255,255,0.08); margin-bottom: 4px;"
      })
    );

    const itemStyle =
      "display: flex !important; align-items: center !important; gap: 7px !important; padding: 6px 8px !important; " +
      "color: #f1f5f9 !important; border-radius: 5px !important; cursor: pointer !important; transition: background 0.15s ease !important;";
    const optSpecs = [
      ["jpd-opt-session", "#38bdf8", "⏳", tr("dismiss_session")],
      ["jpd-opt-page", "#f59e0b", "📄", tr("dismiss_page")],
      ["jpd-opt-domain", "#ef4444", "🌐", tr("dismiss_domain")]
    ];
    optSpecs.forEach(([id, color, glyph, label]) => {
      const row = _makeEl("div", { id, className: "jpd-popover-item", style: itemStyle });
      row.appendChild(_makeEl("span", { style: `color: ${color};`, text: glyph }));
      row.appendChild(_makeEl("span", { text: label }));
      dismissPopoverEl.appendChild(row);
    });

    const langRow = _makeEl("div", {
      style:
        "display: flex; align-items: center; justify-content: space-between; padding: 6px 8px 3px; " +
        "border-top: 1px solid rgba(255,255,255,0.08); margin-top: 5px;"
    });
    langRow.appendChild(_makeEl("span", { style: "font-size: 10px; color: #94a3b8; font-weight: 600;", text: "🌐 Bahasa / Lang:" }));
    const langBtns = _makeEl("div", { style: "display: inline-flex; gap: 4px;" });
    langBtns.appendChild(
      _makeEl("button", {
        type: "button",
        id: "jpd-popover-lang-id",
        className: "jpd-popover-lang-btn",
        text: "ID 🇮🇩",
        style: `background: ${currentLang === "id" ? "#2563eb" : "rgba(255,255,255,0.08)"}; color: #ffffff; border: none; border-radius: 4px; padding: 2px 7px; font-size: 9px; font-weight: bold; cursor: pointer;`
      })
    );
    langBtns.appendChild(
      _makeEl("button", {
        type: "button",
        id: "jpd-popover-lang-en",
        className: "jpd-popover-lang-btn",
        text: "EN 🇬🇧",
        style: `background: ${currentLang === "en" ? "#2563eb" : "rgba(255,255,255,0.08)"}; color: #ffffff; border: none; border-radius: 4px; padding: 2px 7px; font-size: 9px; font-weight: bold; cursor: pointer;`
      })
    );
    langRow.appendChild(langBtns);
    dismissPopoverEl.appendChild(langRow);

    const posToastEl = _makeEl("div", {
      id: "jpd-pos-toast",
      style:
        "display: none; margin-top: 4px; background: #0f131d; color: #60a5fa; font-size: 10px; font-weight: bold; " +
        "text-align: center; padding: 3px 8px; border-radius: 4px; border: 1px solid #2563eb; box-shadow: 0 4px 10px rgba(0,0,0,0.4);"
    });

    panel.appendChild(panelContainer);
    panel.appendChild(dismissPopoverEl);
    panel.appendChild(posToastEl);

    panel.addEventListener("mouseenter", () => {
      if (hideTimeout) clearTimeout(hideTimeout);
    });

    panel.addEventListener("mouseleave", () => {
      if (!isDragging) scheduleHide();
    });

    const dragHandle = panel.querySelector("#jpd-drag-handle");
    const posToast = panel.querySelector("#jpd-pos-toast");

    dragHandle.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      isDragging = true;
      hasMoved = false;
      dragStartX = e.clientX;
      dragStartY = e.clientY;
      const rect = panel.getBoundingClientRect();
      panelStartLeft = rect.left;
      panelStartTop = rect.top;

      dragHandle.style.cursor = "grabbing";
      panel.style.transition = "none";
      if (hideTimeout) clearTimeout(hideTimeout);
    });

    document.addEventListener("mousemove", (e) => {
      if (!isDragging || !panel) return;
      hasMoved = true;
      const dx = e.clientX - dragStartX;
      const dy = e.clientY - dragStartY;

      panel.style.left = `${panelStartLeft + dx}px`;
      panel.style.top = `${panelStartTop + dy}px`;
      panel.style.right = "auto";
      panel.style.bottom = "auto";

      if (posToast) {
        posToast.style.display = "block";
        posToast.textContent = tr("toast_dragging");
      }
    });

    document.addEventListener("mouseup", (e) => {
      if (!isDragging || !panel) return;
      isDragging = false;
      dragHandle.style.cursor = "grab";
      panel.style.transition = "none";

      if (hasMoved && activeMediaEl) {
        const pRect = panel.getBoundingClientRect();
        const mRect = activeMediaEl.getBoundingClientRect();
        const margin = 10;
        const minLeft = mRect.left + margin;
        const maxLeft = mRect.left + mRect.width - pRect.width - margin;
        const minTop = mRect.top + margin;
        const maxTop = mRect.top + mRect.height - pRect.height - margin;

        let relX = 1.0;
        if (maxLeft > minLeft) {
          relX = (pRect.left - minLeft) / (maxLeft - minLeft);
        }
        relX = Math.max(0, Math.min(1, relX));

        let relY = 0.0;
        if (maxTop > minTop) {
          relY = (pRect.top - minTop) / (maxTop - minTop);
        }
        relY = Math.max(0, Math.min(1, relY));

        preferredPos = {
          relX: Math.round(relX * 1000) / 1000,
          relY: Math.round(relY * 1000) / 1000
        };
        preferredCorner = getClosestCorner(pRect, mRect);

        // Instantly save to synchronous localStorage and sync to chrome.storage.local
        try {
          localStorage.setItem("jpd_panel_position", JSON.stringify(preferredPos));
          localStorage.setItem("jpd_panel_corner", preferredCorner);
        } catch (e) {}
        _extStorageSet({
          jpd_panel_position: preferredPos,
          jpd_panel_corner: preferredCorner
        });

        // Apply chosen position exactly where dropped (free-form placement anywhere)
        applyPanelPosition(panel, mRect, preferredPos);

        // Show brief confirmation toast
        if (posToast) {
          posToast.style.display = "block";
          posToast.textContent = tr("toast_saved");
          setTimeout(() => {
            if (posToast) posToast.style.display = "none";
          }, 1500);
        }
      }
      scheduleHide();
    });

    const btn = panel.querySelector("#jpd-dl-action-btn");
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      e.preventDefault();

      let targetUrl = currentTargetUrl;
      let targetTitle = currentTargetTitle || document.title || "berkas_unduhan";

      // If on TikTok Web, resolve the exact permalink using video ID from DOM container
      if (window.location.hostname.includes("tiktok.com")) {
        const video = activeMediaEl ? (activeMediaEl.tagName === "VIDEO" ? activeMediaEl : activeMediaEl.querySelector("video")) : document.querySelector("video");
        const container = video ? (video.closest('section, article, [data-e2e*="item"], div[class*="DivItemContainer"], [data-e2e="feed-video"]') || video.parentElement) : null;
        if (video) {
          const resolved = getTikTokVideoUrl(video, container);
          if (resolved && !resolved.startsWith("blob:") && resolved !== "https://www.tiktok.com/" && resolved !== "https://www.tiktok.com/foryou") {
            targetUrl = resolved;
          }
          if (container) {
            targetTitle = getTikTokVideoTitle(container) || targetTitle;
          }
        }
      }

      const isHttpUrl = (u) => typeof u === "string" && /^https?:\/\//i.test(u.trim());

      if (!isHttpUrl(targetUrl)) {
        const mediaSrc = activeMediaEl ? (activeMediaEl.currentSrc || activeMediaEl.src || "") : "";
        targetUrl = isHttpUrl(mediaSrc) ? mediaSrc : "";
      }

      // Visual feedback on the floating button (Green flash: Sent!)
      const oldBg = btn.style.background;
      btn.style.background = "#10b981";
      const btnSpan = btn.querySelector("#jpd-dl-btn-text");
      const oldText = btnSpan ? btnSpan.textContent : tr("btn_download");
      if (btnSpan) btnSpan.textContent = tr("sending");

      const dispatchVideoUrl = (resolvedUrl) => {
        const finalUrl = isHttpUrl(resolvedUrl) ? resolvedUrl.trim() : window.location.href;
        // Directly dispatch download task to Just Press Download desktop app (NO double popups!)
        _extSendMessage(
          {
            action: "download",
            url: finalUrl,
            title: targetTitle,
            referer: window.location.href,
            is_media_page: true,
          },
          (resp) => {
            if (resp && resp.action === "launch_protocol" && resp.uri) {
              const a = document.createElement("a");
              a.href = resp.uri;
              a.style.display = "none";
              document.body.appendChild(a);
              a.click();
              setTimeout(() => a.remove(), 1000);
            }
            if (resp && resp.status === "error") {
              btn.style.background = "#ef4444";
              if (btnSpan) btnSpan.textContent = tr("error");
            }
            setTimeout(() => {
              btn.style.background = oldBg || "#2563eb";
              if (btnSpan) btnSpan.textContent = oldText;
            }, 1500);
          }
        );
      };

      if (isHttpUrl(targetUrl)) {
        dispatchVideoUrl(targetUrl);
      } else {
        // Blob/MSE player: check tab media sniffer for HLS/MP4 stream first, else fall back to page URL (yt-dlp)
        _extSendMessage({ action: "get_media" }, (mediaResp) => {
          const streams = mediaResp && Array.isArray(mediaResp.streams) ? mediaResp.streams : [];
          const sniffed = streams.find((s) => s && isHttpUrl(s.url));
          dispatchVideoUrl(sniffed ? sniffed.url : window.location.href);
        });
      }
    });

    const closeBtn = panel.querySelector("#jpd-close-btn");
    const dismissPopover = panel.querySelector("#jpd-dismiss-popover");

    function showToast(msg) {
      let t = document.getElementById("jpd-toast-pill");
      if (!t) {
        t = document.createElement("div");
        t.id = "jpd-toast-pill";
        t.className = "jpd-toast-pill";
        t.style.cssText = `
          position: fixed !important;
          bottom: 24px !important;
          right: 24px !important;
          z-index: 2147483647 !important;
          background: rgba(15, 19, 29, 0.95) !important;
          color: #f1f5f9 !important;
          border: 1px solid #2563eb !important;
          border-radius: 8px !important;
          padding: 8px 14px !important;
          font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
          font-size: 11px !important;
          font-weight: 600 !important;
          box-shadow: 0 8px 24px rgba(0, 0, 0, 0.6) !important;
          backdrop-filter: blur(8px) !important;
          pointer-events: none !important;
          transition: opacity 0.25s ease !important;
          opacity: 0;
        `;
        document.documentElement.appendChild(t);
      }
      t.textContent = msg;
      t.style.display = "block";
      requestAnimationFrame(() => {
        t.style.opacity = "1";
      });
      setTimeout(() => {
        t.style.opacity = "0";
        setTimeout(() => {
          if (t && t.parentNode) t.parentNode.removeChild(t);
        }, 250);
      }, 1500);
    }

    function dismissWithAnimation(toastMessage) {
      if (dismissPopover) dismissPopover.style.display = "none";
      if (panel) {
        panel.style.transition = "opacity 0.22s ease";
        panel.style.opacity = "0";
        setTimeout(() => {
          panel.style.display = "none";
        }, 230);
      }
      if (toastMessage) {
        showToast(toastMessage);
      }
    }

    if (closeBtn && dismissPopover) {
      closeBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        e.preventDefault();
        const isOpen = dismissPopover.style.display === "block";
        dismissPopover.style.display = isOpen ? "none" : "block";
      });

      // Hover styles on close button
      closeBtn.addEventListener("mouseenter", () => {
        closeBtn.style.background = "rgba(239, 68, 68, 0.25)";
        closeBtn.style.color = "#f87171";
      });
      closeBtn.addEventListener("mouseleave", () => {
        closeBtn.style.background = "rgba(255, 255, 255, 0.08)";
        closeBtn.style.color = "#cbd5e1";
      });

      // Option 1: Sembunyikan kali ini saja (Session per-tab)
      const optSession = panel.querySelector("#jpd-opt-session");
      if (optSession) {
        optSession.addEventListener("click", (e) => {
          e.stopPropagation();
          e.preventDefault();
          try {
            sessionStorage.setItem("jpd_session_dismissed", "true");
          } catch (err) {}
          dismissWithAnimation(tr("toast_dismissed_session"));
        });
        optSession.addEventListener("mouseenter", () => { optSession.style.background = "rgba(56, 189, 248, 0.15)"; });
        optSession.addEventListener("mouseleave", () => { optSession.style.background = "transparent"; });
      }

      // Option 2: Jangan tampilkan di halaman ini (Page URL)
      const optPage = panel.querySelector("#jpd-opt-page");
      if (optPage) {
        optPage.addEventListener("click", (e) => {
          e.stopPropagation();
          e.preventDefault();
          const cleanUrl = cleanUrlForCompare(window.location.href);
          if (!blockedPages.includes(cleanUrl)) {
            blockedPages.push(cleanUrl);
            try { localStorage.setItem("jpd_blacklist_pages", JSON.stringify(blockedPages)); } catch (err) {}
            _extStorageSet({ jpd_blacklist_pages: blockedPages });
          }
          try {
            sessionStorage.setItem("jpd_session_dismissed", "true");
          } catch (err) {}
          dismissWithAnimation(tr("toast_dismissed_page"));
        });
        optPage.addEventListener("mouseenter", () => { optPage.style.background = "rgba(245, 158, 11, 0.15)"; });
        optPage.addEventListener("mouseleave", () => { optPage.style.background = "transparent"; });
      }

      // Option 3: Jangan tampilkan di seluruh website (Hostname/domain)
      const optDomain = panel.querySelector("#jpd-opt-domain");
      if (optDomain) {
        optDomain.addEventListener("click", (e) => {
          e.stopPropagation();
          e.preventDefault();
          const dom = window.location.hostname.toLowerCase();
          if (!blockedDomains.includes(dom)) {
            blockedDomains.push(dom);
            try { localStorage.setItem("jpd_blacklist_domains", JSON.stringify(blockedDomains)); } catch (err) {}
            _extStorageSet({ jpd_blacklist_domains: blockedDomains });
          }
          try {
            sessionStorage.setItem("jpd_session_dismissed", "true");
          } catch (err) {}
          dismissWithAnimation(tr("toast_dismissed_domain") + dom);
        });
        optDomain.addEventListener("mouseenter", () => { optDomain.style.background = "rgba(239, 68, 68, 0.15)"; });
        optDomain.addEventListener("mouseleave", () => { optDomain.style.background = "transparent"; });
      }

      // Popover Quick Language Toggle Buttons (ID / EN)
      const popLangId = panel.querySelector("#jpd-popover-lang-id");
      const popLangEn = panel.querySelector("#jpd-popover-lang-en");
      if (popLangId) {
        popLangId.addEventListener("click", (e) => {
          e.stopPropagation();
          e.preventDefault();
          currentLang = "id";
          try { localStorage.setItem("jpd_language", "id"); } catch (err) {}
          _extStorageSet({ jpd_language: "id" });
          updatePanelTexts();
        });
      }
      if (popLangEn) {
        popLangEn.addEventListener("click", (e) => {
          e.stopPropagation();
          e.preventDefault();
          currentLang = "en";
          try { localStorage.setItem("jpd_language", "en"); } catch (err) {}
          _extStorageSet({ jpd_language: "en" });
          updatePanelTexts();
        });
      }

      // Close popover when clicking anywhere else
      document.addEventListener("click", (e) => {
        if (dismissPopover && dismissPopover.style.display === "block") {
          if (!dismissPopover.contains(e.target) && !closeBtn.contains(e.target)) {
            dismissPopover.style.display = "none";
          }
        }
      });
    }

    document.documentElement.appendChild(panel);
    return panel;
  }

  function hidePanelNow(clearActive = true) {
    if (hideTimeout) {
      clearTimeout(hideTimeout);
      hideTimeout = null;
    }
    if (panel) {
      const pop = panel.querySelector("#jpd-dismiss-popover");
      if (pop) pop.style.display = "none";
      const posToast = panel.querySelector("#jpd-pos-toast");
      if (posToast) posToast.style.display = "none";
      panel.style.transition = "none";
      panel.style.opacity = "0";
      panel.style.display = "none";
    }
    const toast = document.getElementById("jpd-toast-pill");
    if (toast) toast.style.display = "none";
    if (clearActive) {
      activeMediaEl = null;
      currentTargetUrl = null;
      currentTargetTitle = "";
    }
  }

  function shouldKeepPanelPinned(el) {
    if (!el || isFullscreenActive() || isSiteOrPageBlocked()) return false;
    if (!isElementVisiblyRendered(el)) return false;

    const { video, audio, container } = resolveMediaPair(el);
    if (audio) {
      return isPlayableAudio(audio, true);
    }
    if (!video) return false;
    if (isLiveMedia(video, container)) return false;

    if (isYouTubeHost()) {
      if (!isYouTubeAllowedPage()) return false;
      if (window.location.pathname.startsWith("/embed/") && video.paused) return false;
      return isEligibleMediaTarget(el, { requirePlaying: false });
    }

    if (video.paused || video.ended) return false;
    return isEligibleMediaTarget(el, { requirePlaying: true });
  }

  function scheduleHide() {
    if (shouldKeepPanelPinned(activeMediaEl)) {
      return;
    }

    if (hideTimeout) clearTimeout(hideTimeout);
    hideTimeout = setTimeout(() => {
      if (panel) {
        panel.style.opacity = "0";
        setTimeout(() => {
          if (panel && panel.style.opacity === "0") {
            panel.style.display = "none";
          }
        }, 200);
      }
    }, 2800);
  }

  function syncPanelPosition() {
    if (!panel || panel.style.display === "none" || isDragging) return;
    if (isFullscreenActive() || isSiteOrPageBlocked()) {
      hidePanelNow();
      return;
    }
    if (!activeMediaEl) return;

    if (!document.documentElement.contains(activeMediaEl) || !isEligibleMediaTarget(activeMediaEl, { requirePlaying: false })) {
      hidePanelNow();
      return;
    }

    const rect = activeMediaEl.getBoundingClientRect();
    if (!isMediaRectVisibleInViewport(rect, activeMediaEl.tagName === "AUDIO")) {
      panel.style.opacity = "0";
      return;
    }

    panel.style.transition = "none";
    applyCornerPosition(panel, rect, preferredPos);
    panel.style.display = "block";
    panel.style.opacity = "1";
  }

  window.addEventListener("scroll", syncPanelPosition, { capture: true, passive: true });
  window.addEventListener("resize", syncPanelPosition, { passive: true });

  function positionPanelOnElement(el, labelText, url, title) {
    if (!el) return;
    if (isFullscreenActive() || isSiteOrPageBlocked()) {
      hidePanelNow();
      return;
    }
    if (!isEligibleMediaTarget(el, { requirePlaying: false })) {
      return;
    }
    const rect = el.getBoundingClientRect();

    activeMediaEl = el;
    currentTargetUrl = url || el.currentSrc || el.src || window.location.href;
    currentTargetTitle = title || el.getAttribute("alt") || el.getAttribute("title") || document.title;

    const p = getOrCreatePanel();
    const btnText = p.querySelector("#jpd-dl-btn-text");
    if (btnText) {
      if (!labelText || labelText === "Download dengan JPD" || labelText === "Download with JPD") {
        btnText.textContent = tr("btn_download");
      } else {
        btnText.textContent = labelText;
      }
    }

    if (!isDragging) {
      // Disable transition so panel does NOT slide or flash at previous/default coordinates
      p.style.transition = "none";
      applyCornerPosition(p, rect, preferredPos);
    }
    p.style.display = "block";

    requestAnimationFrame(() => {
      if (!isFullscreenActive() && !isSiteOrPageBlocked()) {
        p.style.transition = "opacity 0.18s ease";
        p.style.opacity = "1";
      }
    });

    if (hideTimeout) clearTimeout(hideTimeout);
  }

  function openJpdDownloadDialog(url, title) {
    const existing = document.getElementById("jpd-modal-container");
    if (existing) existing.remove();

    const modal = document.createElement("div");
    modal.id = "jpd-modal-container";
    modal.style.cssText = `
      position: fixed !important;
      top: 0 !important;
      left: 0 !important;
      width: 100vw !important;
      height: 100vh !important;
      background: rgba(0, 0, 0, 0.45) !important;
      z-index: 2147483647 !important;
      display: flex !important;
      align-items: center !important;
      justify-content: center !important;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif !important;
      user-select: none !important;
    `;

    const card = document.createElement("div");
    card.style.cssText =
      "background: #ffffff !important; width: 480px !important; max-width: 90vw !important; border-radius: 8px !important; " +
      "box-shadow: 0 12px 35px rgba(0, 0, 0, 0.5) !important; overflow: hidden !important; border: 1px solid #c0c6cc !important; color: #212529 !important;";

    const hdr = document.createElement("div");
    hdr.style.cssText =
      "background: linear-gradient(180deg, #2b78e4 0%, #1555b5 100%) !important; color: white !important; padding: 10px 16px !important; " +
      "display: flex !important; justify-content: space-between !important; align-items: center !important; font-weight: bold !important; font-size: 14px !important;";
    const hdrTitle = document.createElement("span");
    hdrTitle.textContent = "⚡ JustPressDownload (JPD) - Unduh Berkas";
    const hdrClose = document.createElement("span");
    hdrClose.id = "jpd-close-modal";
    hdrClose.style.cssText = "cursor: pointer; font-size: 18px; line-height: 1;";
    hdrClose.textContent = "×";
    hdr.appendChild(hdrTitle);
    hdr.appendChild(hdrClose);

    const body = document.createElement("div");
    body.style.cssText = "padding: 18px 20px !important; font-size: 13px !important;";

    const grpTitle = document.createElement("div");
    grpTitle.style.cssText = "margin-bottom: 12px !important;";
    const lblTitle = document.createElement("label");
    lblTitle.style.cssText = "font-weight: bold; display: block; margin-bottom: 4px; color: #495057;";
    lblTitle.textContent = "Judul / Nama Berkas:";
    const inpTitle = document.createElement("input");
    inpTitle.type = "text";
    inpTitle.id = "jpd-modal-title";
    inpTitle.value = "";
    inpTitle.style.cssText = "width: 100%; box-sizing: border-box; padding: 7px 10px; border: 1px solid #ced4da; border-radius: 4px; font-size: 13px;";
    grpTitle.appendChild(lblTitle);
    grpTitle.appendChild(inpTitle);

    const grpUrl = document.createElement("div");
    grpUrl.style.cssText = "margin-bottom: 14px !important;";
    const lblUrl = document.createElement("label");
    lblUrl.style.cssText = "font-weight: bold; display: block; margin-bottom: 4px; color: #495057;";
    lblUrl.textContent = "Alamat Sumber (URL):";
    const inpUrl = document.createElement("input");
    inpUrl.type = "text";
    inpUrl.id = "jpd-modal-url";
    inpUrl.value = "";
    inpUrl.readOnly = true;
    inpUrl.style.cssText = "width: 100%; box-sizing: border-box; padding: 6px 10px; border: 1px solid #e9ecef; background: #f8f9fa; border-radius: 4px; font-size: 12px; color: #6c757d;";
    grpUrl.appendChild(lblUrl);
    grpUrl.appendChild(inpUrl);

    const infoRow = document.createElement("div");
    infoRow.style.cssText = "display: flex; gap: 10px; align-items: center; margin-bottom: 16px; font-size: 12px; color: #495057;";
    const modeSpan = document.createElement("span");
    modeSpan.textContent = "⚡ Mode Akselerasi: ";
    const modeBold = document.createElement("b");
    modeBold.textContent = "Multi-Koneksi Paralel (Maks. 32 Jalur)";
    modeSpan.appendChild(modeBold);
    const spdSpan = document.createElement("span");
    spdSpan.style.cssText = "color: #28a745; font-weight: bold;";
    spdSpan.textContent = "● Kecepatan Maksimum";
    infoRow.appendChild(modeSpan);
    infoRow.appendChild(spdSpan);

    const statusBoxEl = document.createElement("div");
    statusBoxEl.id = "jpd-modal-status";
    statusBoxEl.style.cssText = "display: none; padding: 8px 12px; border-radius: 4px; margin-bottom: 14px; font-size: 12px;";

    const btnRow = document.createElement("div");
    btnRow.style.cssText = "display: flex; justify-content: flex-end; gap: 10px;";
    const cancelBtnEl = document.createElement("button");
    cancelBtnEl.id = "jpd-modal-cancel-btn";
    cancelBtnEl.style.cssText = "padding: 7px 16px; border: 1px solid #ced4da; background: #e9ecef; border-radius: 4px; cursor: pointer; font-size: 13px; font-weight: 600; color: #495057;";
    cancelBtnEl.textContent = "Batal";
    const startBtnEl = document.createElement("button");
    startBtnEl.id = "jpd-modal-start-btn";
    startBtnEl.style.cssText = "padding: 7px 20px; border: 1px solid #1555b5; background: linear-gradient(180deg, #2b78e4 0%, #1555b5 100%); color: white; border-radius: 4px; cursor: pointer; font-size: 13px; font-weight: bold; box-shadow: 0 2px 6px rgba(0,0,0,0.2);";
    startBtnEl.textContent = "Mulai Unduh";
    btnRow.appendChild(cancelBtnEl);
    btnRow.appendChild(startBtnEl);

    body.appendChild(grpTitle);
    body.appendChild(grpUrl);
    body.appendChild(infoRow);
    body.appendChild(statusBoxEl);
    body.appendChild(btnRow);

    card.appendChild(hdr);
    card.appendChild(body);
    modal.appendChild(card);

    document.documentElement.appendChild(modal);

    const titleInputEl = modal.querySelector("#jpd-modal-title");
    const urlInputEl = modal.querySelector("#jpd-modal-url");
    if (titleInputEl) titleInputEl.value = title || "";
    if (urlInputEl) urlInputEl.value = url || "";

    const closeBtn = modal.querySelector("#jpd-close-modal");
    const cancelBtn = modal.querySelector("#jpd-modal-cancel-btn");
    const startBtn = modal.querySelector("#jpd-modal-start-btn");
    const statusDiv = modal.querySelector("#jpd-modal-status");

    function closeModal() {
      modal.remove();
    }

    closeBtn.addEventListener("click", closeModal);
    cancelBtn.addEventListener("click", closeModal);
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });

    startBtn.addEventListener("click", () => {
      const finalTitle = modal.querySelector("#jpd-modal-title").value.trim() || title;
      const finalUrl = modal.querySelector("#jpd-modal-url").value.trim() || url;

      startBtn.disabled = true;
      startBtn.textContent = "Menghubungkan ke JustPressDownload...";

      statusDiv.style.display = "block";
      statusDiv.style.background = "#cce5ff";
      statusDiv.style.color = "#004085";
      statusDiv.textContent = "Mengirim tugas unduhan ke JustPressDownload (JPD)...";

      let finished = false;
      const safetyTimer = setTimeout(() => {
        if (!finished) {
          finished = true;
          statusDiv.style.background = "#f8d7da";
          statusDiv.style.color = "#721c24";
          statusDiv.textContent = "⚠ Gagal terhubung ke port 19900. Pastikan aplikasi Desktop (JustPressDownload.exe) sudah dibuka!";
          startBtn.disabled = false;
          startBtn.textContent = "Coba Lagi";
        }
      }, 9000);

      _extSendMessage(
        {
          action: "download",
          url: finalUrl,
          title: finalTitle,
          referer: window.location.href,
        },
        (resp) => {
          if (finished) return;
          finished = true;
          clearTimeout(safetyTimer);

          if (resp && resp.status === "ok") {
            statusDiv.style.background = "#d4edda";
            statusDiv.style.color = "#155724";
            statusDiv.textContent = "✔ Berhasil dikirim ke JustPressDownload (JPD)! Sedang diunduh di Desktop App...";
            startBtn.textContent = "✔ Terkirim!";
            setTimeout(closeModal, 1200);
          } else {
            statusDiv.style.background = "#f8d7da";
            statusDiv.style.color = "#721c24";
            const errMsg = (resp && resp.error) ? resp.error : "Pastikan JustPressDownload.exe sudah dibuka!";
            statusDiv.textContent = `⚠ ${errMsg}`;
            startBtn.disabled = false;
            startBtn.textContent = "Coba Lagi";
          }
        }
      );
    });
  }

  const YT_EXCLUDED_SELECTOR = [
    "#inline-preview-player",
    "ytd-video-preview",
    "ytd-miniplayer",
    "#miniplayer",
    ".ytp-miniplayer-ui",
    "ytd-thumbnail",
    "#thumbnail",
    "ytd-rich-item-renderer",
    "ytd-rich-grid-media",
    "ytd-video-renderer",
    "ytd-grid-video-renderer",
    "ytd-compact-video-renderer",
    "ytd-playlist-video-renderer",
    "ytd-playlist-panel-video-renderer",
    "yt-lockup-view-model",
    "ytd-reel-item-renderer",
    ".ytp-ce-element",
    ".ytp-videowall-still",
    ".ytp-endscreen-content",
    ".ytp-suggestion-set",
    "#related",
    "#secondary",
    "#comments",
    "#masthead",
    "#guide"
  ].join(", ");

  const PLAYER_LIBRARY_SELECTOR = [
    ".video-js",
    ".plyr",
    ".jwplayer",
    ".dplayer",
    ".artplayer",
    ".shaka-video-container",
    ".flowplayer",
    ".mejs__container",
    '[data-testid*="videoPlayer"]',
    '[data-e2e*="player"]',
    '[data-e2e*="video"]'
  ].join(", ");

  function isYouTubeHost() {
    const h = (window.location.hostname || "").toLowerCase();
    return h === "youtube.com" || h.endsWith(".youtube.com") || h === "youtu.be";
  }

  function isYouTubeWatchPage() {
    if (!isYouTubeHost()) return false;
    const h = (window.location.hostname || "").toLowerCase();
    const p = window.location.pathname || "";
    if (h === "youtu.be") return p.length > 1;
    return p === "/watch" || p.startsWith("/watch/") || p.startsWith("/live/") || p.startsWith("/embed/");
  }

  function isYouTubeShortsPage() {
    if (!isYouTubeHost()) return false;
    return (window.location.pathname || "").startsWith("/shorts/");
  }

  function isYouTubeAllowedPage() {
    return isYouTubeWatchPage() || isYouTubeShortsPage();
  }

  function isYouTubeExcludedTarget(el) {
    if (!el || !el.closest) return false;
    try {
      return Boolean(el.closest(YT_EXCLUDED_SELECTOR));
    } catch (e) {
      return false;
    }
  }

  function isVideoPlatformHost() {
    const h = (window.location.hostname || "").toLowerCase();
    return (
      isYouTubeHost() ||
      h.includes("tiktok.com") ||
      h.includes("vimeo.com") ||
      h.includes("twitch.tv") ||
      h.includes("kick.com") ||
      h.includes("dailymotion.com") ||
      h.includes("bilibili.com") ||
      h.includes("instagram.com") ||
      h.includes("facebook.com") ||
      h.includes("fb.watch") ||
      h === "x.com" ||
      h.endsWith(".x.com") ||
      h.includes("twitter.com") ||
      h.includes("reddit.com")
    );
  }

  function isElementVisiblyRendered(el) {
    if (!el || !document.documentElement.contains(el)) return false;
    if (el.hidden) return false;
    if (el.closest && el.closest("[hidden]")) return false;
    try {
      const cs = window.getComputedStyle(el);
      if (cs) {
        if (cs.display === "none" || cs.visibility === "hidden") return false;
        if (cs.opacity !== "" && parseFloat(cs.opacity) <= 0.02) return false;
      }
    } catch (e) {}
    const r = el.getBoundingClientRect();
    return Boolean(r && r.width > 0 && r.height > 0);
  }

  function isMediaRectVisibleInViewport(rect, isAudio = false) {
    if (!rect) return false;
    const minW = isAudio ? 80 : 180;
    const minH = isAudio ? 24 : 120;
    if (rect.width < minW || rect.height < minH) return false;
    if (rect.bottom < 80 || rect.top > window.innerHeight - 80) return false;
    if (rect.right < 20 || rect.left > window.innerWidth - 20) return false;
    const visibleH = Math.min(rect.bottom, window.innerHeight) - Math.max(rect.top, 0);
    const visibleW = Math.min(rect.right, window.innerWidth) - Math.max(rect.left, 0);
    return visibleH >= (isAudio ? 20 : 60) && visibleW >= 80;
  }

  function isFullscreenActive() {
    try {
      if (
        document.fullscreenElement ||
        document.webkitFullscreenElement ||
        document.mozFullScreenElement ||
        document.msFullscreenElement
      ) {
        return true;
      }
      if (isYouTubeHost()) {
        const player = document.querySelector("#movie_player");
        if (player && player.classList && player.classList.contains("ytp-fullscreen")) {
          return true;
        }
        if (document.querySelector("ytd-watch-flexy[fullscreen]")) {
          return true;
        }
      }
    } catch (e) {}
    return false;
  }

  function resolveMediaPair(el) {
    if (!el) return { video: null, audio: null, container: null };
    if (el.tagName === "AUDIO") {
      return { video: null, audio: el, container: el.parentElement || null };
    }
    if (el.tagName === "VIDEO") {
      const container =
        (el.closest &&
          el.closest("#movie_player, ytd-reel-video-renderer, .html5-video-player, " + PLAYER_LIBRARY_SELECTOR)) ||
        el.parentElement ||
        null;
      return { video: el, audio: null, container };
    }
    const video = el.querySelector ? el.querySelector("video") : null;
    return { video, audio: null, container: el };
  }

  function hasMediaSource(mediaEl) {
    if (!mediaEl) return false;
    if (mediaEl.currentSrc || mediaEl.src) return true;
    return Boolean(mediaEl.querySelector && mediaEl.querySelector("source[src]"));
  }

  function isLiveMedia(video, container) {
    if (video && video.duration === Infinity) return true;

    const scope =
      (container && container.closest && container.closest("#movie_player, ytd-reel-video-renderer")) ||
      container ||
      (video ? video.parentElement : null);

    if (isYouTubeHost()) {
      if (scope && scope.classList && (scope.classList.contains("ytp-live") || scope.classList.contains("ytp-live-dvr"))) {
        return true;
      }
      if (scope && scope.querySelector) {
        const liveBadge = scope.querySelector(".ytp-live-badge");
        if (liveBadge && isElementVisiblyRendered(liveBadge)) return true;

        const offlineSlate = scope.querySelector(".ytp-offline-slate");
        if (offlineSlate && isElementVisiblyRendered(offlineSlate)) return true;

        const shortsLive = scope.querySelector(
          '[overlay-style="LIVE"], [overlay-style="live"], .badge-style-type-live-now, .badge-style-type-live-now-alternate, [data-is-live="true"]'
        );
        if (shortsLive && isElementVisiblyRendered(shortsLive)) return true;
      }
      if (isYouTubeWatchPage()) {
        const watchMeta = document.querySelector("ytd-watch-metadata");
        if (watchMeta && watchMeta.querySelector) {
          const watchLive = watchMeta.querySelector(
            '[overlay-style="LIVE"], [overlay-style="live"], .badge-style-type-live-now, .badge-style-type-live-now-alternate'
          );
          if (watchLive && isElementVisiblyRendered(watchLive)) return true;
        }
      }
    }

    if (scope && scope.classList) {
      if (
        scope.classList.contains("vjs-live") ||
        scope.classList.contains("jw-flag-live") ||
        scope.classList.contains("plyr--is-live")
      ) {
        return true;
      }
      if (scope.querySelector) {
        const vjsCtrl = scope.querySelector(".vjs-live-control:not(.vjs-hidden)");
        if (vjsCtrl && isElementVisiblyRendered(vjsCtrl)) return true;
      }
    }

    const host = (window.location.hostname || "").toLowerCase();
    if (host.includes("tiktok.com")) {
      if ((window.location.pathname || "").includes("/live")) return true;
      if (scope && scope.querySelector) {
        const ttLive = scope.querySelector('[data-e2e="live-badge"]');
        if (ttLive && isElementVisiblyRendered(ttLive)) return true;
      }
    }

    if (host.includes("twitch.tv") && !(window.location.pathname || "").startsWith("/videos/")) {
      const twLive = document.querySelector('[data-a-target="player-overlay-live-badge"], .tw-channel-status-text-indicator');
      if (twLive && isElementVisiblyRendered(twLive)) return true;
    }

    return false;
  }

  function hasInteractivePlayerControls(container) {
    if (!container) return false;
    try {
      if (container.closest && container.closest(PLAYER_LIBRARY_SELECTOR)) {
        return true;
      }
      if (container.querySelector) {
        if (container.querySelector('[role="slider"], .vjs-control-bar, .plyr__controls, .jw-controls')) {
          return true;
        }
        const buttons = container.querySelectorAll ? container.querySelectorAll("button[aria-label]") : [];
        for (const btn of buttons) {
          const lbl = (btn.getAttribute("aria-label") || "").toLowerCase();
          if (
            lbl.includes("play") ||
            lbl.includes("pause") ||
            lbl.includes("mute") ||
            lbl.includes("volume") ||
            lbl.includes("putar") ||
            lbl.includes("jeda") ||
            lbl.includes("bisu")
          ) {
            return true;
          }
        }
      }
    } catch (e) {}
    return false;
  }

  function isDecorativeOrInvalidVideo(video, container, requirePlaying = false) {
    if (!video || !isElementVisiblyRendered(video)) return true;
    if (!hasMediaSource(video) && (!video.readyState || video.readyState === 0)) return true;

    if (typeof video.readyState === "number" && video.readyState >= 1) {
      if (
        typeof video.videoWidth === "number" &&
        typeof video.videoHeight === "number" &&
        video.videoWidth > 0 &&
        video.videoHeight > 0 &&
        (video.videoWidth < 64 || video.videoHeight < 64)
      ) {
        return true;
      }
      if (typeof video.videoWidth === "number" && video.videoWidth === 0 && !video.controls) {
        return true;
      }
    }

    if (video.closest && video.closest('ins.adsbygoogle, [id^="google_ads"], [data-ad], [data-ad-slot]')) {
      return true;
    }

    if (!isVideoPlatformHost() && !video.controls) {
      const ariaHidden = video.getAttribute && video.getAttribute("aria-hidden") === "true";
      const role = video.getAttribute ? (video.getAttribute("role") || "").toLowerCase() : "";
      if (ariaHidden || role === "presentation" || role === "none") return true;

      try {
        const cs = window.getComputedStyle(video);
        if (cs && cs.pointerEvents === "none" && video.muted && !hasInteractivePlayerControls(container)) {
          return true;
        }
      } catch (e) {}

      if (video.closest && video.closest("header, nav, footer, a.logo, .logo, #logo, .navbar-brand")) {
        return true;
      }

      const sig = (
        (video.className || "") +
        " " +
        (video.id || "") +
        " " +
        (container && container.tagName !== "BODY" ? (container.className || "") + " " + (container.id || "") : "")
      ).toLowerCase();
      if (
        sig.includes("bg-video") ||
        sig.includes("background-video") ||
        sig.includes("hero-bg") ||
        sig.includes("ambient") ||
        sig.includes("logo-video") ||
        sig.includes("animated-logo") ||
        sig.includes("mascot") ||
        sig.includes("lottie")
      ) {
        return true;
      }

      if (video.muted && video.loop && !hasInteractivePlayerControls(container)) {
        return true;
      }
      if (
        video.muted &&
        video.autoplay &&
        Number.isFinite(video.duration) &&
        video.duration > 0 &&
        video.duration <= 6 &&
        !hasInteractivePlayerControls(container)
      ) {
        return true;
      }
    }

    if (requirePlaying && !isYouTubeHost()) {
      if (video.paused || video.ended) return true;
      if (typeof video.readyState === "number" && video.readyState < 2) return true;
    }

    return false;
  }

  function isPlayableAudio(audio, requirePlaying = false) {
    if (!audio || !isElementVisiblyRendered(audio)) return false;
    const r = audio.getBoundingClientRect();
    if (!isMediaRectVisibleInViewport(r, true)) return false;
    if (!hasMediaSource(audio) && (!audio.readyState || audio.readyState === 0)) return false;
    if (requirePlaying) {
      return !audio.paused && !audio.ended;
    }
    return Boolean(audio.controls || !audio.paused);
  }

  function isEligibleMediaTarget(el, opts = {}) {
    const requirePlaying = Boolean(opts.requirePlaying);
    if (!el || isFullscreenActive() || isSiteOrPageBlocked()) return false;
    if (!isElementVisiblyRendered(el)) return false;

    if (isYouTubeHost()) {
      if (!isYouTubeAllowedPage()) return false;
      if (isYouTubeExcludedTarget(el)) return false;

      const { video, container } = resolveMediaPair(el);
      if (!video || !isElementVisiblyRendered(video)) return false;
      if (isYouTubeExcludedTarget(video)) return false;

      if (isYouTubeShortsPage()) {
        const reel = el.closest ? el.closest("ytd-reel-video-renderer") : null;
        if (!reel || isYouTubeExcludedTarget(reel)) return false;
        const activeMarked = document.querySelector("ytd-reel-video-renderer[is-active]");
        if (activeMarked && reel !== activeMarked) return false;
      } else {
        const player = (container && container.id === "movie_player") ? container : (el.closest ? el.closest("#movie_player") : null);
        if (!player || isYouTubeExcludedTarget(player)) return false;
        if (player.closest && player.closest("ytd-watch-flexy[hidden]")) return false;
        if ((window.location.pathname || "").startsWith("/embed/") && video.paused) return false;
      }

      if (!isMediaRectVisibleInViewport(el.getBoundingClientRect(), false)) return false;
      if (!isMediaRectVisibleInViewport(video.getBoundingClientRect(), false)) return false;
      if (isLiveMedia(video, container || el)) return false;
      if (!hasMediaSource(video) && (!video.readyState || video.readyState === 0)) return false;
      return true;
    }

    const { video, audio, container } = resolveMediaPair(el);
    if (audio) return isPlayableAudio(audio, requirePlaying);
    if (!video) return false;
    if (!isMediaRectVisibleInViewport(el.getBoundingClientRect(), false)) return false;
    if (!isMediaRectVisibleInViewport(video.getBoundingClientRect(), false)) return false;
    if (isLiveMedia(video, container)) return false;
    if (isDecorativeOrInvalidVideo(video, container, requirePlaying)) return false;
    if (!requirePlaying && !isVideoPlatformHost() && video.paused && !video.controls && !hasInteractivePlayerControls(container)) {
      return false;
    }
    return true;
  }

  function isPointInsideRect(x, y, rect, pad = 2) {
    if (!rect || typeof x !== "number" || typeof y !== "number") return false;
    return x >= rect.left - pad && x <= rect.right + pad && y >= rect.top - pad && y <= rect.bottom + pad;
  }

  function getTikTokVideoUrl(videoEl, container) {
    if (!videoEl) return window.location.href;

    if (window.location.pathname.includes("/video/")) {
      return window.location.href;
    }

    // 1. Direct permalink anchor in container
    if (container) {
      const link = container.querySelector('a[href*="/video/"]');
      if (link && link.href) return link.href;
    }
    const nearest =
      (videoEl.closest && videoEl.closest('a[href*="/video/"]')) ||
      (videoEl.parentElement && videoEl.parentElement.querySelector('a[href*="/video/"]'));
    if (nearest && nearest.href) return nearest.href;

    // 2. Extract author and 19-digit videoId from player container ID (xgwrapper-*-7...)
    let cur = videoEl;
    let videoId = null;
    while (cur && cur !== document.body) {
      if (cur.id) {
        const m = cur.id.match(/\b(7\d{16,20})\b/);
        if (m) {
          videoId = m[1];
          break;
        }
      }
      cur = cur.parentElement;
    }

    if (videoId) {
      let author = "user";
      const card =
        (container ||
          (videoEl.closest &&
            videoEl.closest(
              'section, article, [data-e2e*="item"], div[class*="DivItemContainer"], [data-e2e="feed-video"]'
            ))) ||
        videoEl.parentElement;
      if (card) {
        const authorA = card.querySelector('a[href*="/@"]');
        if (authorA) {
          const parts = authorA.href.split("/@");
          if (parts[1]) author = parts[1].split("/")[0].split("?")[0];
        }
      }
      return `https://www.tiktok.com/@${author}/video/${videoId}`;
    }

    if (videoEl.currentSrc && !videoEl.currentSrc.startsWith("blob:")) {
      return videoEl.currentSrc;
    }
    if (videoEl.src && !videoEl.src.startsWith("blob:")) {
      return videoEl.src;
    }
    return window.location.href;
  }

  function getTikTokVideoTitle(container) {
    if (container) {
      const textEl = container.querySelector(
        '[data-e2e="video-desc"], [class*="DivTextContainer"], [class*="video-meta-caption"], [class*="desc"], h1'
      );
      if (textEl && textEl.textContent.trim()) {
        const clean = textEl.textContent.trim().replace(/[\\/:*?"<>|]/g, "_").slice(0, 60);
        if (clean.length > 2) return clean;
      }
      const authorEl = container.querySelector('[data-e2e="video-author-uniqueid"], [data-e2e="user-title"], a[href*="/@"]');
      if (authorEl && authorEl.textContent.trim()) {
        const author = authorEl.textContent.trim().replace("@", "").slice(0, 30);
        return `TikTok_${author}_${Date.now() % 100000}`;
      }
    }
    let docTitle = document.title || "";
    docTitle = docTitle.replace(/^\(\d+\)\s*/, "").replace(/\s*\|\s*TikTok.*$/i, "").trim();
    if (!docTitle || docTitle.toLowerCase().includes("watch trending") || docTitle.toLowerCase().includes("tiktok")) {
      return `TikTok_Video_${Date.now() % 100000}`;
    }
    return docTitle.replace(/[\\/:*?"<>|]/g, "_").slice(0, 60);
  }

  function findHoverWrapperVideo(el, clientX, clientY) {
    if (!el || !el.closest) return null;
    const sel = PLAYER_LIBRARY_SELECTOR + ', div[class*="video"], div[class*="player"], [class*="video-container"]';
    let cur = el.closest(sel);
    let hops = 0;
    while (cur && cur !== document.body && hops < 5) {
      const video = cur.querySelector ? cur.querySelector("video") : null;
      if (video && isPointInsideRect(clientX, clientY, video.getBoundingClientRect())) {
        return { wrapper: cur, video };
      }
      cur = cur.parentElement && cur.parentElement.closest ? cur.parentElement.closest(sel) : null;
      hops++;
    }
    return null;
  }

  // 1. Mouseover listener: attach panel to valid video/audio player on hover
  document.addEventListener(
    "mouseover",
    (e) => {
      const el = e.target;
      if (!el || isFullscreenActive() || isSiteOrPageBlocked()) return;

      // Strict YouTube handling: ONLY clicked /watch or /shorts/, never feed/sidebar/endscreen thumbnails or live
      if (isYouTubeHost()) {
        if (!isYouTubeAllowedPage() || isYouTubeExcludedTarget(el)) return;

        if (isYouTubeShortsPage()) {
          const reel = el.closest ? el.closest("ytd-reel-video-renderer") : null;
          if (!reel) return;
          const video = reel.querySelector("video");
          if (video && isEligibleMediaTarget(video, { requirePlaying: false })) {
            positionPanelOnElement(video, null, window.location.href, document.title);
          }
          return;
        }

        const player = el.closest ? el.closest("#movie_player") : null;
        if (player && isEligibleMediaTarget(player, { requirePlaying: false })) {
          positionPanelOnElement(player, null, window.location.href, document.title);
        }
        return;
      }

      // Special handling for TikTok Web
      if (window.location.hostname.includes("tiktok.com")) {
        const tiktokContainer =
          el.closest &&
          el.closest(
            'div[data-e2e="feed-item"], div[data-e2e="recommend-list-item-container"], div[class*="DivVideoContainer"], div[class*="DivPlayerContainer"], div[data-e2e="user-post-item"], div[class*="DivBasicPlayerWrapper"], div[data-e2e="feed-video"]'
          );
        if (tiktokContainer) {
          const video = tiktokContainer.querySelector("video");
          if (video && isEligibleMediaTarget(video, { requirePlaying: false })) {
            const targetUrl = getTikTokVideoUrl(video, tiktokContainer);
            const title = getTikTokVideoTitle(tiktokContainer);
            positionPanelOnElement(video, null, targetUrl, title);
            return;
          }
        }
      }

      // Generic container containing video (handles transparent overlay masks over the video box itself)
      if (el.tagName !== "VIDEO" && el.tagName !== "AUDIO" && el.closest) {
        const hit = findHoverWrapperVideo(el, e.clientX, e.clientY);
        if (hit && isEligibleMediaTarget(hit.video, { requirePlaying: false })) {
          const targetUrl = window.location.hostname.includes("tiktok.com")
            ? getTikTokVideoUrl(hit.video, hit.wrapper)
            : (hit.video.currentSrc || hit.video.src || window.location.href);
          positionPanelOnElement(hit.video, null, targetUrl, document.title);
          return;
        }
      }

      if (el.tagName === "VIDEO") {
        if (isEligibleMediaTarget(el, { requirePlaying: false })) {
          positionPanelOnElement(el, null, el.currentSrc || el.src || window.location.href, document.title);
        }
      } else if (el.tagName === "AUDIO") {
        if (isEligibleMediaTarget(el, { requirePlaying: false })) {
          positionPanelOnElement(el, null, el.currentSrc || el.src || window.location.href, document.title);
        }
      }
    },
    true
  );

  document.addEventListener(
    "mouseout",
    (e) => {
      if (!activeMediaEl || !panel || panel.style.display === "none") return;
      const rel = e.relatedTarget;
      if (rel && (panel.contains(rel) || activeMediaEl === rel || (activeMediaEl.contains && activeMediaEl.contains(rel)))) {
        return;
      }
      const container = resolveMediaPair(activeMediaEl).container;
      if (rel && container && container.contains && container.contains(rel)) {
        return;
      }
      scheduleHide();
    },
    true
  );

  function findElementClosestToCenter(elements, vCenter) {
    let closest = null;
    let minDist = Infinity;
    for (const el of elements) {
      const r = el.getBoundingClientRect();
      if (r.bottom <= 80 || r.top >= window.innerHeight - 80) continue;
      const mid = (r.top + r.bottom) / 2;
      const dist = Math.abs(mid - vCenter);
      if (dist < minDist) {
        minDist = dist;
        closest = el;
      }
    }
    return closest;
  }

  function getBestActiveMediaElement() {
    if (isFullscreenActive() || isSiteOrPageBlocked()) return null;
    const vCenter = window.innerHeight / 2;

    // A. TikTok Web active playing feed & single video handling
    if (window.location.hostname.includes("tiktok.com")) {
      const tiktokVideos = Array.from(document.querySelectorAll("video")).filter((v) =>
        isEligibleMediaTarget(v, { requirePlaying: true })
      );
      if (tiktokVideos.length > 0) {
        return findElementClosestToCenter(tiktokVideos, vCenter) || tiktokVideos[0];
      }
      if (window.location.pathname.includes("/video/")) {
        const single = Array.from(document.querySelectorAll("video")).find((v) =>
          isEligibleMediaTarget(v, { requirePlaying: false })
        );
        if (single) return single;
      }
      return null;
    }

    // B. YouTube Shorts handling (strictly on /shorts/ path, never thumbnails/live)
    if (isYouTubeHost()) {
      if (isYouTubeShortsPage()) {
        const activeReel = document.querySelector("ytd-reel-video-renderer[is-active]");
        if (activeReel) {
          const video = activeReel.querySelector("video");
          if (video && isEligibleMediaTarget(video, { requirePlaying: false })) {
            return video;
          }
          return null;
        }
        const reels = Array.from(document.querySelectorAll("ytd-reel-video-renderer")).filter((reel) => {
          const v = reel.querySelector("video");
          return v && isEligibleMediaTarget(v, { requirePlaying: false });
        });
        const centerReel = findElementClosestToCenter(reels, vCenter);
        return centerReel ? centerReel.querySelector("video") : null;
      }

      if (isYouTubeWatchPage()) {
        const player =
          document.querySelector("ytd-watch-flexy:not([hidden]) #movie_player") ||
          document.querySelector("#player #movie_player") ||
          document.getElementById("movie_player");
        if (player && isEligibleMediaTarget(player, { requirePlaying: false })) {
          return player;
        }
      }
      return null;
    }

    // C. General websites: ONLY actively playing, non-decorative, non-live videos
    const playingVideos = Array.from(document.querySelectorAll("video")).filter((v) =>
      isEligibleMediaTarget(v, { requirePlaying: true })
    );
    if (playingVideos.length > 0) {
      return findElementClosestToCenter(playingVideos, vCenter) || playingVideos[0];
    }

    return null;
  }

  // 2. Event listener when media starts playing or switches live/duration state
  function handleMediaPlaybackEvent(e) {
    const el = e.target;
    if (!el) return;

    if (isFullscreenActive() || isSiteOrPageBlocked()) {
      hidePanelNow();
      return;
    }

    if (el.tagName === "VIDEO") {
      if (isYouTubeHost()) {
        checkShortsAndVideos();
        return;
      }

      const targetEl = el;
      if (!isEligibleMediaTarget(targetEl, { requirePlaying: false })) {
        if (activeMediaEl === targetEl || (activeMediaEl && activeMediaEl.contains && activeMediaEl.contains(targetEl))) {
          hidePanelNow();
        }
        return;
      }

      let targetUrl = targetEl.currentSrc || targetEl.src || window.location.href;
      let targetTitle = document.title;
      if (window.location.hostname.includes("tiktok.com")) {
        const container =
          targetEl.closest &&
          targetEl.closest(
            'div[data-e2e="feed-item"], div[data-e2e="recommend-list-item-container"], div[class*="DivVideoContainer"], div[class*="DivPlayerContainer"], div[data-e2e="user-post-item"], div[class*="DivBasicPlayerWrapper"]'
          );
        targetUrl = getTikTokVideoUrl(targetEl, container);
        targetTitle = getTikTokVideoTitle(container);
      }
      positionPanelOnElement(targetEl, null, targetUrl, targetTitle);
    } else if (el.tagName === "AUDIO") {
      if (isYouTubeHost()) return;
      if (isEligibleMediaTarget(el, { requirePlaying: false })) {
        positionPanelOnElement(el, null, el.currentSrc || el.src || window.location.href, document.title);
      }
    }
  }

  document.addEventListener("play", handleMediaPlaybackEvent, true);
  document.addEventListener("playing", handleMediaPlaybackEvent, true);
  document.addEventListener("durationchange", handleMediaPlaybackEvent, true);

  function handleFullscreenChange() {
    if (isFullscreenActive()) {
      hidePanelNow();
    } else {
      checkShortsAndVideos();
    }
  }

  document.addEventListener("fullscreenchange", handleFullscreenChange);
  document.addEventListener("webkitfullscreenchange", handleFullscreenChange);
  document.addEventListener("mozfullscreenchange", handleFullscreenChange);
  document.addEventListener("MSFullscreenChange", handleFullscreenChange);

  let lastKnownHref = window.location.href;
  function handleNavigationReset() {
    lastKnownHref = window.location.href;
    hidePanelNow();
  }
  window.addEventListener("yt-navigate-start", handleNavigationReset);
  window.addEventListener("yt-navigate-finish", () => {
    handleNavigationReset();
    checkShortsAndVideos();
  });
  window.addEventListener("popstate", () => {
    handleNavigationReset();
    checkShortsAndVideos();
  });
  window.addEventListener("hashchange", () => {
    handleNavigationReset();
    checkShortsAndVideos();
  });

  // 3. Listener from background network sniffer (HLS/MP4 streams detected)
  if (_extRaw && _extRaw.runtime && _extRaw.runtime.onMessage) {
    _extRaw.runtime.onMessage.addListener((msg, sender, sendResponse) => {
      if (msg && msg.action === "media_detected" && msg.url) {
        if (isFullscreenActive() || isSiteOrPageBlocked()) {
          hidePanelNow();
          if (sendResponse) sendResponse({ status: "ignored" });
          return;
        }
        if (isYouTubeHost() || window.location.hostname.includes("tiktok.com")) {
          checkShortsAndVideos();
          if (sendResponse) sendResponse({ status: "ok" });
          return;
        }
        const v =
          activeMediaEl && document.documentElement.contains(activeMediaEl) && isEligibleMediaTarget(activeMediaEl, { requirePlaying: true })
            ? activeMediaEl
            : getBestActiveMediaElement();
        if (v) {
          positionPanelOnElement(v, null, msg.url, document.title);
        }
        if (sendResponse) sendResponse({ status: "ok" });
      }
    });
  }

  // 4. Dedicated active tracker for YouTube Watch/Shorts, TikTok, and playing videos
  function checkShortsAndVideos() {
    if (window.location.href !== lastKnownHref) {
      lastKnownHref = window.location.href;
      hidePanelNow();
    }

    if (isFullscreenActive() || isSiteOrPageBlocked()) {
      hidePanelNow();
      return;
    }
    if (isDragging) return;

    // A. TikTok Web active feed & single video handling
    if (window.location.hostname.includes("tiktok.com")) {
      const activeTiktok = getBestActiveMediaElement();
      if (activeTiktok) {
        const container =
          activeTiktok.closest(
            'div[data-e2e="feed-item"], div[data-e2e="recommend-list-item-container"], div[class*="DivVideoContainer"], div[class*="DivPlayerContainer"], div[data-e2e="user-post-item"], div[class*="DivBasicPlayerWrapper"]'
          ) || activeTiktok.parentElement;
        const targetUrl = getTikTokVideoUrl(activeTiktok, container);
        const title = getTikTokVideoTitle(container);
        positionPanelOnElement(activeTiktok, null, targetUrl, title);
      } else if (activeMediaEl && !isEligibleMediaTarget(activeMediaEl, { requirePlaying: false })) {
        hidePanelNow();
      }
      return;
    }

    // B. Strict YouTube handling (/watch and /shorts/ only, never home/feed thumbnails or live)
    if (isYouTubeHost()) {
      const ytTarget = getBestActiveMediaElement();
      if (ytTarget) {
        positionPanelOnElement(ytTarget, null, window.location.href, document.title);
      } else {
        hidePanelNow();
      }
      return;
    }

    // C. General websites: actively playing valid non-live, non-decorative video
    const playingVideo = getBestActiveMediaElement();
    if (playingVideo) {
      const targetUrl = playingVideo.currentSrc || playingVideo.src || window.location.href;
      positionPanelOnElement(playingVideo, null, targetUrl, document.title);
    } else if (activeMediaEl && !isEligibleMediaTarget(activeMediaEl, { requirePlaying: false })) {
      hidePanelNow();
    }
  }

  // Poll every 500ms to keep button cleanly synchronized with eligible active media
  setInterval(checkShortsAndVideos, 500);
})();
