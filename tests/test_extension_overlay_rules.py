import os
import subprocess
import pytest


NODE_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function createDomSandbox(initialHref = 'https://example.com/') {
  const docListeners = {};
  const winListeners = {};
  const messageListeners = [];
  const storageChangeListeners = [];
  const intervals = [];
  const timeouts = [];
  const sentMessages = [];
  let nextTimerId = 1;

  function parseUrl(raw) {
    return new URL(raw);
  }

  let currentUrlObj = parseUrl(initialHref);

  class ClassList {
    constructor(el) { this.el = el; }
    _set() {
      return new Set((this.el.className || '').split(/\s+/).filter(Boolean));
    }
    _save(s) {
      this.el.className = Array.from(s).join(' ');
    }
    add(...names) { const s = this._set(); names.forEach(n => s.add(n)); this._save(s); }
    remove(...names) { const s = this._set(); names.forEach(n => s.delete(n)); this._save(s); }
    toggle(name, force) {
      const s = this._set();
      const shouldAdd = force === undefined ? !s.has(name) : Boolean(force);
      if (shouldAdd) s.add(name); else s.delete(name);
      this._save(s);
    }
    contains(name) { return this._set().has(name); }
  }

  function splitTopLevelCommas(sel) {
    const out = [];
    let cur = '';
    let depthBracket = 0;
    let depthParen = 0;
    for (const ch of sel) {
      if (ch === '[') depthBracket++;
      else if (ch === ']') depthBracket = Math.max(0, depthBracket - 1);
      else if (ch === '(') depthParen++;
      else if (ch === ')') depthParen = Math.max(0, depthParen - 1);
      if (ch === ',' && depthBracket === 0 && depthParen === 0) {
        if (cur.trim()) out.push(cur.trim());
        cur = '';
      } else {
        cur += ch;
      }
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
  }

  function matchesCompound(el, compound) {
    if (!el || el.nodeType !== 1) return false;
    let rest = compound.trim();
    if (!rest) return false;

    // Extract :not(...) clauses
    const notMatches = [];
    rest = rest.replace(/:not\(([^)]+)\)/g, (_, inner) => {
      notMatches.push(inner.trim());
      return '';
    });
    for (const inner of notMatches) {
      if (matchesCompound(el, inner)) return false;
    }

    // Extract [attr...] clauses
    const attrRegex = /\[([^\]=*^]+)(?:(\*|\^)?=["']?([^"'\]]*)["']?)?\]/g;
    let m;
    while ((m = attrRegex.exec(rest)) !== null) {
      const attrName = m[1].trim();
      const op = m[2] ? (m[2] + '=') : (m[0].includes('=') ? '=' : null);
      const expected = m[3];
      const actual = el.getAttribute(attrName);
      if (!op) {
        if (actual === null) return false;
      } else if (op === '=') {
        if (actual !== expected) return false;
      } else if (op === '*=') {
        if (actual === null || !String(actual).includes(expected)) return false;
      } else if (op === '^=') {
        if (actual === null || !String(actual).startsWith(expected)) return false;
      }
    }
    rest = rest.replace(attrRegex, '');

    // Extract #id
    const idMatches = rest.match(/#([A-Za-z0-9_-]+)/g) || [];
    for (const tok of idMatches) {
      if (el.id !== tok.slice(1)) return false;
    }
    rest = rest.replace(/#([A-Za-z0-9_-]+)/g, '');

    // Extract .class
    const clsMatches = rest.match(/\.([A-Za-z0-9_-]+)/g) || [];
    for (const tok of clsMatches) {
      if (!el.classList.contains(tok.slice(1))) return false;
    }
    rest = rest.replace(/\.([A-Za-z0-9_-]+)/g, '');

    // Remaining tag name
    const tag = rest.trim().toUpperCase();
    if (tag && tag !== '*' && el.tagName !== tag) return false;
    return true;
  }

  function matchesSelector(el, selector) {
    const parts = selector.trim().split(/\s+/);
    if (!matchesCompound(el, parts[parts.length - 1])) return false;
    let cur = el.parentElement;
    for (let i = parts.length - 2; i >= 0; i--) {
      const targetPart = parts[i];
      while (cur && !matchesCompound(cur, targetPart)) {
        cur = cur.parentElement;
      }
      if (!cur) return false;
      cur = cur.parentElement;
    }
    return true;
  }

  function matchesSelectorList(el, selectorList) {
    return splitTopLevelCommas(selectorList).some(s => matchesSelector(el, s));
  }

  class MockElement {
    constructor(tagName = 'div', props = {}) {
      this.nodeType = 1;
      this.tagName = tagName.toUpperCase();
      this.id = props.id || '';
      this.className = props.className || '';
      this.classList = new ClassList(this);
      this.children = [];
      this.parentElement = null;
      this.attributes = Object.assign({}, props.attributes || {});
      if (this.id) this.attributes.id = this.id;
      if (this.className) this.attributes.class = this.className;
      this.style = Object.assign({ display: '', visibility: '', opacity: '', pointerEvents: '' }, props.style || {});
      this.hidden = Boolean(props.hidden || false);
      this._rect = props.rect || { left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 };
      this._listeners = {};
      this.textContent = props.textContent || '';
      this.title = props.title || '';
      this.alt = props.alt || '';
      this.src = props.src || '';
      this.currentSrc = props.currentSrc || props.src || '';
      this.href = props.href || '';
      this.controls = Boolean(props.controls);
      this.autoplay = Boolean(props.autoplay);
      this.muted = Boolean(props.muted);
      this.loop = Boolean(props.loop);
      this.paused = props.paused !== undefined ? Boolean(props.paused) : true;
      this.ended = Boolean(props.ended);
      this.currentTime = props.currentTime || 0;
      this.duration = props.duration !== undefined ? props.duration : NaN;
      this.readyState = props.readyState !== undefined ? props.readyState : 0;
      this.videoWidth = props.videoWidth !== undefined ? props.videoWidth : 0;
      this.videoHeight = props.videoHeight !== undefined ? props.videoHeight : 0;
      this.offsetWidth = this._rect.width || 0;
      this.offsetHeight = this._rect.height || 0;
      this._innerHTML = '';
    }

    get innerHTML() { return this._innerHTML; }
    set innerHTML(html) {
      this._innerHTML = html;
      // Materialize overlay panel sub-elements needed by content.js event bindings
      if (this.id === 'idm-clone-overlay-panel') {
        this.children = [];
        const mk = (tag, id, cls) => {
          const c = new MockElement(tag, { id, className: cls || '', rect: { left: 0, top: 0, width: 140, height: 30, right: 140, bottom: 30 } });
          c.parentElement = this;
          this.children.push(c);
          return c;
        };
        mk('div', 'jpd-panel-container');
        mk('div', 'jpd-drag-handle');
        const btn = mk('div', 'idm-dl-action-btn');
        const span = new MockElement('span', { id: 'idm-dl-btn-text' });
        span.parentElement = btn;
        btn.children.push(span);
        mk('div', 'jpd-close-btn', 'jpd-close-btn');
        const pop = mk('div', 'jpd-dismiss-popover', 'jpd-dismiss-popover');
        pop.style.display = 'none';
        const mkPopChild = (tag, id, cls) => {
          const c = new MockElement(tag, { id, className: cls || '' });
          c.parentElement = pop;
          pop.children.push(c);
          const s1 = new MockElement('span'); s1.parentElement = c; c.children.push(s1);
          const s2 = new MockElement('span'); s2.parentElement = c; c.children.push(s2);
          return c;
        };
        mkPopChild('div', 'jpd-popover-header-title');
        mkPopChild('div', 'jpd-opt-session', 'jpd-popover-item');
        mkPopChild('div', 'jpd-opt-page', 'jpd-popover-item');
        mkPopChild('div', 'jpd-opt-domain', 'jpd-popover-item');
        mkPopChild('button', 'jpd-popover-lang-id', 'jpd-popover-lang-btn');
        mkPopChild('button', 'jpd-popover-lang-en', 'jpd-popover-lang-btn');
        mk('div', 'jpd-pos-toast');
      }
    }

    setRect(left, top, width, height) {
      this._rect = { left, top, width, height, right: left + width, bottom: top + height };
      this.offsetWidth = width;
      this.offsetHeight = height;
    }

    getBoundingClientRect() {
      return Object.assign({}, this._rect);
    }

    getAttribute(name) {
      if (name === 'id') return this.id || null;
      if (name === 'class') return this.className || null;
      if (name === 'hidden') return this.hidden ? '' : (this.attributes.hidden !== undefined ? this.attributes.hidden : null);
      if (name === 'src') return this.src || this.attributes.src || null;
      if (name === 'href') return this.href || this.attributes.href || null;
      if (name === 'alt') return this.alt || this.attributes.alt || null;
      if (name === 'title') return this.title || this.attributes.title || null;
      return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null;
    }

    setAttribute(name, val) {
      const sVal = String(val);
      this.attributes[name] = sVal;
      if (name === 'id') this.id = sVal;
      if (name === 'class') this.className = sVal;
      if (name === 'hidden') this.hidden = true;
    }

    removeAttribute(name) {
      delete this.attributes[name];
      if (name === 'hidden') this.hidden = false;
    }

    appendChild(child) {
      if (child.parentElement) {
        child.parentElement.children = child.parentElement.children.filter(c => c !== child);
      }
      child.parentElement = this;
      this.children.push(child);
      return child;
    }

    removeChild(child) {
      this.children = this.children.filter(c => c !== child);
      if (child.parentElement === this) child.parentElement = null;
      return child;
    }

    remove() {
      if (this.parentElement) this.parentElement.removeChild(this);
    }

    contains(node) {
      if (!node) return false;
      if (node === this) return true;
      for (const c of this.children) {
        if (c.contains(node)) return true;
      }
      return false;
    }

    closest(selectorList) {
      let cur = this;
      while (cur && cur.nodeType === 1) {
        if (matchesSelectorList(cur, selectorList)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }

    querySelector(selectorList) {
      return this.querySelectorAll(selectorList)[0] || null;
    }

    querySelectorAll(selectorList) {
      const out = [];
      const walk = (node) => {
        for (const c of node.children) {
          if (matchesSelectorList(c, selectorList)) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    }

    addEventListener(evt, fn) {
      if (!this._listeners[evt]) this._listeners[evt] = [];
      this._listeners[evt].push(fn);
    }

    dispatchEvent(evt) {
      evt.target = evt.target || this;
      if (!evt.preventDefault) evt.preventDefault = () => {};
      if (!evt.stopPropagation) evt.stopPropagation = () => {};
      const list = this._listeners[evt.type] || [];
      for (const fn of list) fn(evt);
    }
  }

  const documentElement = new MockElement('html', { rect: { left: 0, top: 0, width: 1280, height: 800, right: 1280, bottom: 800 } });
  const body = new MockElement('body', { rect: { left: 0, top: 0, width: 1280, height: 800, right: 1280, bottom: 800 } });
  documentElement.appendChild(body);

  const documentObj = {
    documentElement,
    body,
    title: 'Test Page',
    fullscreenElement: null,
    webkitFullscreenElement: null,
    mozFullScreenElement: null,
    msFullscreenElement: null,
    createElement(tag) { return new MockElement(tag); },
    getElementById(id) { return documentElement.querySelector('#' + id); },
    querySelector(sel) { return documentElement.querySelector(sel); },
    querySelectorAll(sel) { return documentElement.querySelectorAll(sel); },
    addEventListener(evt, fn, capture) {
      if (!docListeners[evt]) docListeners[evt] = [];
      docListeners[evt].push(fn);
    },
    dispatchEvent(evt) {
      if (!evt.preventDefault) evt.preventDefault = () => {};
      if (!evt.stopPropagation) evt.stopPropagation = () => {};
      if (evt.target && typeof evt.target.dispatchEvent === 'function') {
        evt.target.dispatchEvent(evt);
      }
      for (const fn of (docListeners[evt.type] || [])) {
        fn(evt);
      }
    }
  };

  const storageData = {};
  const lsMap = {};
  const ssMap = {};

  const windowObj = {
    innerWidth: 1280,
    innerHeight: 800,
    location: {
      get href() { return currentUrlObj.href; },
      get hostname() { return currentUrlObj.hostname; },
      get pathname() { return currentUrlObj.pathname; },
      get origin() { return currentUrlObj.origin; },
      get search() { return currentUrlObj.search; }
    },
    document: documentObj,
    getComputedStyle(el) {
      return {
        display: el.style.display || 'block',
        visibility: el.style.visibility || 'visible',
        opacity: el.style.opacity !== undefined ? el.style.opacity : '',
        pointerEvents: el.style.pointerEvents || 'auto'
      };
    },
    addEventListener(evt, fn) {
      if (!winListeners[evt]) winListeners[evt] = [];
      winListeners[evt].push(fn);
    },
    dispatchEvent(evt) {
      for (const fn of (winListeners[evt.type] || [])) fn(evt);
    },
    __setUrl(newUrl) {
      currentUrlObj = parseUrl(newUrl);
    }
  };

  const sandbox = {
    window: windowObj,
    document: documentObj,
    URL,
    localStorage: {
      getItem: k => (Object.prototype.hasOwnProperty.call(lsMap, k) ? lsMap[k] : null),
      setItem: (k, v) => { lsMap[k] = String(v); },
      removeItem: k => { delete lsMap[k]; }
    },
    sessionStorage: {
      getItem: k => (Object.prototype.hasOwnProperty.call(ssMap, k) ? ssMap[k] : null),
      setItem: (k, v) => { ssMap[k] = String(v); },
      removeItem: k => { delete ssMap[k]; }
    },
    chrome: {
      storage: {
        local: {
          get(keys, cb) {
            const res = {};
            if (Array.isArray(keys)) keys.forEach(k => { if (storageData[k] !== undefined) res[k] = storageData[k]; });
            else if (keys && typeof keys === 'object') Object.keys(keys).forEach(k => { res[k] = storageData[k] !== undefined ? storageData[k] : keys[k]; });
            if (cb) cb(res);
          },
          set(obj, cb) { Object.assign(storageData, obj); if (cb) cb(); }
        },
        onChanged: {
          addListener(fn) { storageChangeListeners.push(fn); }
        }
      },
      runtime: {
        onMessage: {
          addListener(fn) { messageListeners.push(fn); }
        },
        sendMessage(payload, cb) {
          sentMessages.push(payload);
          if (cb) cb({ status: 'ok' });
        }
      }
    },
    requestAnimationFrame(cb) { cb(); },
    setInterval(fn, ms) {
      const id = nextTimerId++;
      intervals.push({ id, fn, ms, active: true });
      return id;
    },
    clearInterval(id) {
      for (const t of intervals) if (t.id === id) t.active = false;
    },
    setTimeout(fn, ms) {
      const id = nextTimerId++;
      timeouts.push({ id, fn, ms, fired: false });
      return id;
    },
    clearTimeout(id) {
      for (const t of timeouts) if (t.id === id) t.fired = true;
    },
    console,
    parseFloat,
    parseInt,
    Number,
    Boolean,
    Array,
    Object,
    String,
    Math,
    JSON,
    Set,
    Date,
    RegExp
  };
  windowObj.setTimeout = sandbox.setTimeout;
  windowObj.clearTimeout = sandbox.clearTimeout;
  windowObj.requestAnimationFrame = sandbox.requestAnimationFrame;

  const code = fs.readFileSync('extension/content.js', 'utf8');
  vm.runInNewContext(code, sandbox, { filename: 'extension/content.js' });

  function tickIntervals() {
    for (const t of intervals) {
      if (t.active) t.fn();
    }
  }

  function flushTimeouts(maxDelayMs = 10000) {
    // Drain timeouts within threshold cleanly (avoid infinite recursion on non-repeating timers)
    const pending = timeouts.filter(t => !t.fired && t.ms <= maxDelayMs);
    for (const t of pending) {
      t.fired = true;
      t.fn();
    }
  }

  function sendRuntimeMessage(msg) {
    let lastResp = null;
    for (const fn of messageListeners) {
      fn(msg, {}, (r) => { lastResp = r; });
    }
    return lastResp;
  }

  function getPanel() {
    return documentObj.getElementById('idm-clone-overlay-panel');
  }

  function isPanelVisible() {
    const p = getPanel();
    return Boolean(p && p.style.display === 'block' && p.style.opacity !== '0');
  }

  function resetDom() {
    body.children = [];
    const oldToast = documentObj.getElementById('jpd-toast-pill');
    if (oldToast) oldToast.remove();
  }

  return {
    MockElement, windowObj, documentObj, body, sentMessages,
    tickIntervals, flushTimeouts, sendRuntimeMessage,
    getPanel, isPanelVisible, resetDom
  };
}

// =========================================================================
// TEST 1: YouTube Home/Feed thumbnails vs Watch/Shorts & SPA Navigation
// =========================================================================
{
  const env = createDomSandbox('https://www.youtube.com/');
  const { MockElement, windowObj, documentObj, body, tickIntervals, sendRuntimeMessage, isPanelVisible, resetDom } = env;

  // Home feed card with thumbnail img + active #inline-preview-player video
  const card = new MockElement('ytd-rich-item-renderer', { rect: { left: 200, top: 150, width: 420, height: 320, right: 620, bottom: 470 } });
  const thumb = new MockElement('img', {
    src: 'https://i.ytimg.com/vi/abc123/hq720.jpg',
    rect: { left: 200, top: 150, width: 420, height: 236, right: 620, bottom: 386 }
  });
  const videoPreview = new MockElement('ytd-video-preview', { rect: { left: 200, top: 150, width: 420, height: 236, right: 620, bottom: 386 } });
  const inlinePlayer = new MockElement('div', {
    id: 'inline-preview-player',
    className: 'html5-video-player',
    rect: { left: 200, top: 150, width: 420, height: 236, right: 620, bottom: 386 }
  });
  const inlineVideo = new MockElement('video', {
    src: 'https://www.youtube.com/preview_blob',
    paused: false,
    currentTime: 2.5,
    duration: 644,
    readyState: 4,
    videoWidth: 1280,
    videoHeight: 720,
    rect: { left: 200, top: 150, width: 420, height: 236, right: 620, bottom: 386 }
  });

  inlinePlayer.appendChild(inlineVideo);
  videoPreview.appendChild(inlinePlayer);
  card.appendChild(thumb);
  card.appendChild(videoPreview);
  body.appendChild(card);

  // Hover thumbnail IMG
  documentObj.dispatchEvent({ type: 'mouseover', target: thumb, clientX: 300, clientY: 220 });
  assert.strictEqual(isPanelVisible(), false, 'Panel must NOT appear on YouTube thumbnail <img>');

  // Hover #inline-preview-player + play event + interval poll + media_detected
  documentObj.dispatchEvent({ type: 'mouseover', target: inlineVideo, clientX: 300, clientY: 220 });
  documentObj.dispatchEvent({ type: 'play', target: inlineVideo });
  tickIntervals();
  sendRuntimeMessage({ action: 'media_detected', url: 'https://cdn.example.com/preview.mp4' });
  assert.strictEqual(isPanelVisible(), false, 'Panel must NEVER appear on YouTube Home inline preview player');

  // Navigate to /watch?v=dQw4w9WgXcQ (clicked video!)
  resetDom();
  windowObj.__setUrl('https://www.youtube.com/watch?v=dQw4w9WgXcQ');
  documentObj.title = 'Gods Eye View - YouTube';
  const flexy = new MockElement('ytd-watch-flexy', { rect: { left: 0, top: 56, width: 1280, height: 744, right: 1280, bottom: 800 } });
  const player = new MockElement('div', {
    id: 'movie_player',
    className: 'html5-video-player',
    rect: { left: 40, top: 80, width: 854, height: 480, right: 894, bottom: 560 }
  });
  const watchVideo = new MockElement('video', {
    src: 'blob:https://www.youtube.com/123',
    paused: false,
    currentTime: 5,
    duration: 644,
    readyState: 4,
    videoWidth: 1920,
    videoHeight: 1080,
    rect: { left: 40, top: 80, width: 854, height: 480, right: 894, bottom: 560 }
  });
  const hiddenLiveBadge = new MockElement('button', {
    className: 'ytp-live-badge',
    style: { display: 'none' },
    rect: { left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0 }
  });
  player.appendChild(watchVideo);
  player.appendChild(hiddenLiveBadge);

  // Sidebar #related inline preview on /watch
  const related = new MockElement('div', { id: 'related', rect: { left: 910, top: 80, width: 340, height: 600, right: 1250, bottom: 680 } });
  const sidePreview = new MockElement('div', { id: 'inline-preview-player', className: 'html5-video-player', rect: { left: 910, top: 90, width: 168, height: 94, right: 1078, bottom: 184 } });
  const sideVideo = new MockElement('video', { src: 'blob:side', paused: false, duration: 200, readyState: 4, videoWidth: 640, videoHeight: 360, rect: { left: 910, top: 90, width: 168, height: 94, right: 1078, bottom: 184 } });
  sidePreview.appendChild(sideVideo);
  related.appendChild(sidePreview);

  flexy.appendChild(player);
  flexy.appendChild(related);
  body.appendChild(flexy);

  windowObj.dispatchEvent({ type: 'yt-navigate-finish' });
  assert.strictEqual(isPanelVisible(), true, 'Panel MUST appear on YouTube /watch main VOD player');
  assert.ok(parseFloat(env.getPanel().style.left) < 894, 'Panel must be positioned on #movie_player');

  // Hovering sidebar thumbnail preview must NOT move panel to #related!
  documentObj.dispatchEvent({ type: 'mouseover', target: sideVideo, clientX: 950, clientY: 130 });
  assert.ok(parseFloat(env.getPanel().style.left) < 894, 'Panel must stay on #movie_player, not move to #related thumbnail');

  // media_detected on /watch must NOT overwrite watch URL when Download is clicked
  sendRuntimeMessage({ action: 'media_detected', url: 'https://googlevideo.com/chunk.mp4' });
  env.getPanel().querySelector('#idm-dl-action-btn').dispatchEvent({ type: 'click' });
  assert.strictEqual(env.sentMessages[env.sentMessages.length - 1].url, 'https://www.youtube.com/watch?v=dQw4w9WgXcQ');

  // Endscreen suggestion thumbnail (.ytp-videowall-still) inside #movie_player must be ignored on hover
  const endStill = new MockElement('a', { className: 'ytp-videowall-still', rect: { left: 100, top: 150, width: 200, height: 120, right: 300, bottom: 270 } });
  player.appendChild(endStill);
  documentObj.dispatchEvent({ type: 'mouseover', target: endStill, clientX: 150, clientY: 180 });
  assert.strictEqual(isPanelVisible(), true, 'Panel remains anchored cleanly on #movie_player without error on endscreen hover');

  // SPA navigation to Search (/results) and Subscriptions (/feed/subscriptions) keeps inline previews hidden
  windowObj.__setUrl('https://www.youtube.com/results?search_query=gta');
  flexy.setAttribute('hidden', '');
  windowObj.dispatchEvent({ type: 'yt-navigate-finish' });
  assert.strictEqual(isPanelVisible(), false, 'Panel MUST hide immediately on navigating to YouTube Search');

  const searchPreview = new MockElement('ytd-video-renderer', { rect: { left: 100, top: 140, width: 360, height: 220, right: 460, bottom: 360 } });
  const searchPlayer = new MockElement('div', { id: 'inline-preview-player', className: 'html5-video-player', rect: { left: 100, top: 140, width: 360, height: 202, right: 460, bottom: 342 } });
  const searchVid = new MockElement('video', { src: 'blob:search', paused: false, duration: 500, readyState: 4, videoWidth: 1280, videoHeight: 720, rect: { left: 100, top: 140, width: 360, height: 202, right: 460, bottom: 342 } });
  searchPlayer.appendChild(searchVid);
  searchPreview.appendChild(searchPlayer);
  body.appendChild(searchPreview);
  documentObj.dispatchEvent({ type: 'mouseover', target: searchVid, clientX: 200, clientY: 200 });
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Search feed preview must never show panel');

  // Back to Home (/): panel hides immediately
  windowObj.__setUrl('https://www.youtube.com/');
  windowObj.dispatchEvent({ type: 'yt-navigate-finish' });
  assert.strictEqual(isPanelVisible(), false, 'Panel MUST hide immediately on returning to Home');
}

// =========================================================================
// TEST 2: Fullscreen hides overlay synchronously and restores on exit
// =========================================================================
{
  const env = createDomSandbox('https://www.youtube.com/watch?v=fsTest');
  const { MockElement, windowObj, documentObj, body, tickIntervals, isPanelVisible } = env;

  const player = new MockElement('div', { id: 'movie_player', className: 'html5-video-player', rect: { left: 40, top: 80, width: 854, height: 480, right: 894, bottom: 560 } });
  const video = new MockElement('video', { src: 'blob:vod', paused: false, currentTime: 10, duration: 300, readyState: 4, videoWidth: 1280, videoHeight: 720, rect: { left: 40, top: 80, width: 854, height: 480, right: 894, bottom: 560 } });
  player.appendChild(video);
  body.appendChild(player);

  tickIntervals();
  assert.strictEqual(isPanelVisible(), true, 'Panel visible before entering fullscreen');

  // Enter fullscreen
  documentObj.fullscreenElement = player;
  player.classList.add('ytp-fullscreen');
  player.setRect(0, 0, 1280, 800);
  video.setRect(0, 0, 1280, 800);
  documentObj.dispatchEvent({ type: 'fullscreenchange' });
  assert.strictEqual(isPanelVisible(), false, 'Panel MUST hide immediately in fullscreen');

  // Poll / hover / play / scroll while fullscreen must keep panel hidden
  documentObj.dispatchEvent({ type: 'mouseover', target: video, clientX: 500, clientY: 400 });
  documentObj.dispatchEvent({ type: 'play', target: video });
  windowObj.dispatchEvent({ type: 'scroll' });
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Panel must stay hidden throughout fullscreen');

  // Exit fullscreen
  documentObj.fullscreenElement = null;
  player.classList.remove('ytp-fullscreen');
  player.setRect(40, 80, 854, 480);
  video.setRect(40, 80, 854, 480);
  documentObj.dispatchEvent({ type: 'fullscreenchange' });
  assert.strictEqual(isPanelVisible(), true, 'Panel MUST reappear automatically after exiting fullscreen');
}

// =========================================================================
// TEST 3: Livestream detection ("lagi live" hidden, archived VOD shown)
// =========================================================================
{
  const env = createDomSandbox('https://www.youtube.com/watch?v=liveStream1');
  const { MockElement, windowObj, documentObj, body, tickIntervals, isPanelVisible, resetDom } = env;

  // Case 3a: YouTube Live with DVR (finite duration, .ytp-live + visible .ytp-live-badge)
  const player = new MockElement('div', { id: 'movie_player', className: 'html5-video-player ytp-live', rect: { left: 40, top: 80, width: 854, height: 480, right: 894, bottom: 560 } });
  const video = new MockElement('video', { src: 'blob:live', paused: false, currentTime: 500, duration: 7200, readyState: 4, videoWidth: 1280, videoHeight: 720, rect: { left: 40, top: 80, width: 854, height: 480, right: 894, bottom: 560 } });
  const liveBadge = new MockElement('button', { className: 'ytp-live-badge', style: { display: 'inline-block' }, rect: { left: 100, top: 530, width: 42, height: 18, right: 142, bottom: 548 } });
  player.appendChild(video);
  player.appendChild(liveBadge);
  body.appendChild(player);

  documentObj.dispatchEvent({ type: 'mouseover', target: video, clientX: 300, clientY: 250 });
  documentObj.dispatchEvent({ type: 'play', target: video });
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Panel MUST NOT appear on active YouTube livestream');

  // Case 3b: YouTube Live detected via duration === Infinity even without .ytp-live class yet
  player.classList.remove('ytp-live');
  liveBadge.style.display = 'none';
  liveBadge.setRect(0, 0, 0, 0);
  video.duration = Infinity;
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Panel MUST NOT appear when duration === Infinity');

  // Case 3c: SPA switch from VOD -> Live hides previously shown panel!
  video.duration = 900;
  tickIntervals();
  assert.strictEqual(isPanelVisible(), true, 'Recorded VOD archive (finite duration, no live badge) MUST show panel');

  video.duration = Infinity;
  documentObj.dispatchEvent({ type: 'durationchange', target: video });
  assert.strictEqual(isPanelVisible(), false, 'Switching to live / duration=Infinity MUST immediately hide previously visible panel');

  // Case 3d: YouTube Shorts live vs normal Shorts
  resetDom();
  windowObj.__setUrl('https://www.youtube.com/shorts/shortLive1');
  const reelLive = new MockElement('ytd-reel-video-renderer', { attributes: { 'is-active': '' }, rect: { left: 450, top: 80, width: 380, height: 640, right: 830, bottom: 720 } });
  const shortVideo = new MockElement('video', { src: 'blob:shortlive', paused: false, duration: Infinity, readyState: 4, videoWidth: 720, videoHeight: 1280, rect: { left: 450, top: 80, width: 380, height: 640, right: 830, bottom: 720 } });
  reelLive.appendChild(shortVideo);
  body.appendChild(reelLive);
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Live Short MUST stay hidden');

  shortVideo.duration = 28;
  tickIntervals();
  assert.strictEqual(isPanelVisible(), true, 'Normal Short MUST show panel');

  // Case 3e: Generic HLS / Video.js live player
  resetDom();
  windowObj.__setUrl('https://stream.example.com/channel');
  const vjs = new MockElement('div', { className: 'video-js vjs-live', rect: { left: 100, top: 100, width: 640, height: 360, right: 740, bottom: 460 } });
  const vjsVideo = new MockElement('video', { src: 'https://stream.example.com/live.m3u8', controls: true, paused: false, duration: Infinity, readyState: 4, videoWidth: 1280, videoHeight: 720, rect: { left: 100, top: 100, width: 640, height: 360, right: 740, bottom: 460 } });
  vjs.appendChild(vjsVideo);
  body.appendChild(vjs);
  documentObj.dispatchEvent({ type: 'mouseover', target: vjsVideo, clientX: 200, clientY: 200 });
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Generic Video.js / Infinity live stream MUST stay hidden');
}

// =========================================================================
// TEST 4: General websites (logos, decorative loops, paused vs real player)
// =========================================================================
{
  const env = createDomSandbox('https://company-landing.example.com/');
  const { MockElement, documentObj, body, tickIntervals, flushTimeouts, sendRuntimeMessage, isPanelVisible, resetDom } = env;

  // 4a. Big brand logo IMG + animated mascot/logo video + hero background autoplay muted loop video + hidden video
  const header = new MockElement('header', { rect: { left: 0, top: 0, width: 1280, height: 150, right: 1280, bottom: 150 } });
  const logoImg = new MockElement('img', { src: 'https://company-landing.example.com/logo.svg', rect: { left: 20, top: 10, width: 260, height: 130, right: 280, bottom: 140 } });
  const logoVid = new MockElement('video', { src: 'https://company-landing.example.com/logo.webm', autoplay: true, muted: true, loop: true, paused: false, duration: 3, readyState: 4, videoWidth: 300, videoHeight: 150, rect: { left: 300, top: 10, width: 200, height: 130, right: 500, bottom: 140 } });
  header.appendChild(logoImg);
  header.appendChild(logoVid);

  const heroBgVid = new MockElement('video', {
    src: 'https://company-landing.example.com/hero-ambient.mp4',
    autoplay: true,
    muted: true,
    loop: true,
    controls: false,
    paused: false,
    currentTime: 4,
    duration: 15,
    readyState: 4,
    videoWidth: 1920,
    videoHeight: 1080,
    attributes: { 'aria-hidden': 'true' },
    rect: { left: 0, top: 150, width: 1280, height: 550, right: 1280, bottom: 700 }
  });

  const pausedNoCtrlVid = new MockElement('video', {
    src: 'https://company-landing.example.com/card.mp4',
    controls: false,
    paused: true,
    duration: 30,
    readyState: 4,
    videoWidth: 640,
    videoHeight: 360,
    rect: { left: 50, top: 200, width: 400, height: 225, right: 450, bottom: 425 }
  });

  const tinyBadgeVid = new MockElement('video', {
    src: 'https://company-landing.example.com/badge.mp4',
    controls: true,
    paused: false,
    duration: 12,
    readyState: 4,
    videoWidth: 120,
    videoHeight: 80,
    rect: { left: 520, top: 200, width: 120, height: 80, right: 640, bottom: 280 }
  });

  body.appendChild(header);
  body.appendChild(heroBgVid);
  body.appendChild(pausedNoCtrlVid);
  body.appendChild(tinyBadgeVid);

  documentObj.dispatchEvent({ type: 'mouseover', target: tinyBadgeVid, clientX: 550, clientY: 230 });
  assert.strictEqual(isPanelVisible(), false, 'Tiny decorative badge video (<180x120) must NOT show panel');

  documentObj.dispatchEvent({ type: 'mouseover', target: logoImg, clientX: 100, clientY: 80 });
  assert.strictEqual(isPanelVisible(), false, 'Logo <img> must NOT trigger overlay');
  documentObj.dispatchEvent({ type: 'mouseover', target: logoVid, clientX: 350, clientY: 80 });
  assert.strictEqual(isPanelVisible(), false, 'Header logo <video> must NOT trigger overlay');
  documentObj.dispatchEvent({ type: 'mouseover', target: heroBgVid, clientX: 500, clientY: 300 });
  documentObj.dispatchEvent({ type: 'play', target: heroBgVid });
  sendRuntimeMessage({ action: 'media_detected', url: 'https://company-landing.example.com/hero-ambient.mp4' });
  tickIntervals();
  assert.strictEqual(isPanelVisible(), false, 'Hero background muted/loop/aria-hidden <video> and paused videos must NEVER auto-trigger');

  // 4b. Real HTML5 video player (<video controls>) + transparent overlay mask + pointer containment
  resetDom();
  const wrapper = new MockElement('div', { className: 'video-container', rect: { left: 100, top: 120, width: 900, height: 500, right: 1000, bottom: 620 } });
  const realVideo = new MockElement('video', {
    src: 'https://cdn.example.com/lecture.mp4',
    controls: true,
    paused: true,
    duration: 360,
    readyState: 4,
    videoWidth: 1280,
    videoHeight: 720,
    rect: { left: 100, top: 120, width: 640, height: 360, right: 740, bottom: 480 }
  });
  const maskDiv = new MockElement('div', { className: 'player-overlay-mask', rect: { left: 100, top: 120, width: 640, height: 360, right: 740, bottom: 480 } });
  const emptySpaceDiv = new MockElement('div', { className: 'video-caption', rect: { left: 760, top: 120, width: 220, height: 200, right: 980, bottom: 320 } });
  wrapper.appendChild(realVideo);
  wrapper.appendChild(maskDiv);
  wrapper.appendChild(emptySpaceDiv);
  body.appendChild(wrapper);

  // Hovering caption whitespace inside .video-container outside <video> rect -> NO popup!
  documentObj.dispatchEvent({ type: 'mouseover', target: emptySpaceDiv, clientX: 820, clientY: 200 });
  assert.strictEqual(isPanelVisible(), false, 'Hovering non-video whitespace in .video-container must NOT trigger');

  // Hovering transparent mask directly over <video controls> -> SHOWS!
  documentObj.dispatchEvent({ type: 'mouseover', target: maskDiv, clientX: 300, clientY: 250 });
  assert.strictEqual(isPanelVisible(), true, 'Hovering over real <video controls> via overlay mask MUST show panel');

  // Moving mouse away while paused -> schedules hide & fades out!
  documentObj.dispatchEvent({ type: 'mouseout', target: maskDiv, relatedTarget: body });
  flushTimeouts(3500);
  assert.strictEqual(isPanelVisible(), false, 'Paused generic video should auto-hide after mouseout timeout');

  // Playing real video -> stays pinned after mouseout!
  realVideo.paused = false;
  realVideo.currentTime = 12;
  documentObj.dispatchEvent({ type: 'play', target: realVideo });
  assert.strictEqual(isPanelVisible(), true, 'Playing real video shows panel');
  documentObj.dispatchEvent({ type: 'mouseout', target: realVideo, relatedTarget: body });
  flushTimeouts(3500);
  assert.strictEqual(isPanelVisible(), true, 'Actively playing real video MUST stay pinned after mouseout');

  // 4c. Real <audio controls> (compact height 40px)
  resetDom();
  const audioEl = new MockElement('audio', {
    src: 'https://cdn.example.com/podcast.mp3',
    controls: true,
    paused: true,
    duration: 180,
    readyState: 4,
    rect: { left: 100, top: 200, width: 320, height: 42, right: 420, bottom: 242 }
  });
  body.appendChild(audioEl);
  documentObj.dispatchEvent({ type: 'mouseover', target: audioEl, clientX: 150, clientY: 220 });
  assert.strictEqual(isPanelVisible(), true, 'Real <audio controls> (height 42px) should show panel on hover');
}

console.log('ALL_OVERLAY_RULE_TESTS_PASSED');
"""


BACKGROUND_HARNESS = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

let webRequestListener = null;
let ctxMenuClickListener = null;
const sentTabMessages = [];

const sandbox = {
  Set,
  URL,
  console,
  navigator: { userAgent: 'MockChrome' },
  fetch: () => Promise.resolve({ ok: false }),
  setTimeout: () => 1,
  clearTimeout: () => {},
  chrome: {
    runtime: {
      onInstalled: { addListener: () => {} },
      onMessage: { addListener: () => {} },
      sendNativeMessage: (h, p, cb) => cb && cb({ status: 'ok' }),
      lastError: null
    },
    contextMenus: {
      create: () => {},
      onClicked: { addListener: fn => { ctxMenuClickListener = fn; } }
    },
    tabs: {
      onRemoved: { addListener: () => {} },
      sendMessage: (tabId, msg) => { sentTabMessages.push({ tabId, msg }); return Promise.resolve(); }
    },
    downloads: {
      onDeterminingFilename: { addListener: () => {} }
    },
    webRequest: {
      onResponseStarted: { addListener: fn => { webRequestListener = fn; } }
    },
    notifications: { create: () => {} }
  }
};

const code = fs.readFileSync('extension/background.js', 'utf8');
vm.runInNewContext(code, sandbox, { filename: 'extension/background.js' });
assert.ok(webRequestListener, 'webRequest listener registered');
assert.ok(ctxMenuClickListener, 'contextMenus listener registered');

// Ignored static & range noise
webRequestListener({ tabId: 1, type: 'script', url: 'https://cdn.example.com/app.js?next=clip.mp4' });
webRequestListener({ tabId: 1, type: 'image', url: 'https://cdn.example.com/thumb.mp4.jpg' });
webRequestListener({ tabId: 1, type: 'xmlhttprequest', url: 'https://cdn.example.com/init.mp4' });
webRequestListener({ tabId: 1, type: 'xmlhttprequest', url: 'https://cdn.example.com/video.m4s' });
webRequestListener({ tabId: 1, type: 'media', url: 'https://cdn.example.com/chunk?range=0-1000' });
assert.strictEqual(sentTabMessages.length, 0, 'Noise/script/image/chunk URLs must NOT trigger media_detected');

// Real media streams DO trigger
webRequestListener({ tabId: 1, type: 'xmlhttprequest', url: 'https://cdn.example.com/master.m3u8?token=abc' });
webRequestListener({ tabId: 1, type: 'media', url: 'https://cdn.example.com/movie.mp4' });
assert.strictEqual(sentTabMessages.length, 2, 'Real .m3u8 and .mp4 streams MUST notify tab');

console.log('ALL_BACKGROUND_FILTER_TESTS_PASSED');
"""


def test_extension_overlay_dom_rules():
    res = subprocess.run(
        ["node", "-"],
        input=NODE_HARNESS,
        cwd=os.path.abspath("."),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "ALL_OVERLAY_RULE_TESTS_PASSED" in res.stdout


def test_background_webrequest_stream_filtering():
    res = subprocess.run(
        ["node", "-"],
        input=BACKGROUND_HARNESS,
        cwd=os.path.abspath("."),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "ALL_BACKGROUND_FILTER_TESTS_PASSED" in res.stdout
