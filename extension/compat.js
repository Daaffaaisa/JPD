// JustPressDownload (JPD) Cross-Browser Compatibility Layer (Chromium MV3 & Firefox MV3)
(function (root) {
  "use strict";

  const hasBrowser = typeof root.browser !== "undefined" && root.browser !== null;
  const hasChrome = typeof root.chrome !== "undefined" && root.chrome !== null;
  const raw = hasBrowser ? root.browser : (hasChrome ? root.chrome : null);

  function isFirefox() {
    if (hasBrowser && root.browser.runtime && typeof root.browser.runtime.getBrowserInfo === "function") {
      return true;
    }
    if (typeof navigator !== "undefined" && typeof navigator.userAgent === "string") {
      return /\bFirefox\//i.test(navigator.userAgent);
    }
    return false;
  }

  function getLastError() {
    try {
      if (raw && raw.runtime && raw.runtime.lastError) {
        return raw.runtime.lastError;
      }
      if (hasChrome && root.chrome.runtime && root.chrome.runtime.lastError) {
        return root.chrome.runtime.lastError;
      }
    } catch (e) {}
    return null;
  }

  function invokeApi(fn, ctx, args, callback) {
    if (typeof fn !== "function") {
      if (callback) callback(undefined, new Error("API unavailable"));
      return;
    }
    let called = false;
    const done = (val, err) => {
      if (!called) {
        called = true;
        if (callback) callback(val, err || null);
      }
    };

    if (hasBrowser) {
      try {
        const res = fn.apply(ctx, args);
        if (res && typeof res.then === "function") {
          res.then(
            (val) => done(val, null),
            (err) => done(undefined, err || new Error("API rejected"))
          );
          return;
        }
        done(res, getLastError());
        return;
      } catch (err) {
        done(undefined, err);
        return;
      }
    }

    try {
      const res = fn.apply(
        ctx,
        args.concat([
          (val) => {
            done(val, getLastError());
          }
        ])
      );
      if (res && typeof res.then === "function") {
        res.then(
          (val) => done(val, null),
          (err) => done(undefined, err || new Error("API rejected"))
        );
      }
    } catch (err) {
      done(undefined, err);
    }
  }

  function getManifest() {
    try {
      if (raw && raw.runtime && typeof raw.runtime.getManifest === "function") {
        return raw.runtime.getManifest();
      }
    } catch (e) {}
    return null;
  }

  function storageGet(keys, cb) {
    if (!raw || !raw.storage || !raw.storage.local || typeof raw.storage.local.get !== "function") {
      if (cb) cb({}, null);
      return;
    }
    invokeApi(raw.storage.local.get, raw.storage.local, [keys], (res, err) => {
      if (cb) cb(res || {}, err);
    });
  }

  function storageSet(items, cb) {
    if (!raw || !raw.storage || !raw.storage.local || typeof raw.storage.local.set !== "function") {
      if (cb) cb(null);
      return;
    }
    invokeApi(raw.storage.local.set, raw.storage.local, [items], (_res, err) => {
      if (cb) cb(err);
    });
  }

  function sessionStorageGet(keys, cb) {
    if (!raw || !raw.storage || !raw.storage.session || typeof raw.storage.session.get !== "function") {
      if (cb) cb({}, null);
      return;
    }
    invokeApi(raw.storage.session.get, raw.storage.session, [keys], (res, err) => {
      if (cb) cb(res || {}, err);
    });
  }

  function sessionStorageSet(items, cb) {
    if (!raw || !raw.storage || !raw.storage.session || typeof raw.storage.session.set !== "function") {
      if (cb) cb(null);
      return;
    }
    invokeApi(raw.storage.session.set, raw.storage.session, [items], (_res, err) => {
      if (cb) cb(err);
    });
  }

  function sendMessage(msg, cb) {
    if (!raw || !raw.runtime || typeof raw.runtime.sendMessage !== "function") {
      if (cb) cb(undefined, new Error("runtime.sendMessage unavailable"));
      return;
    }
    invokeApi(raw.runtime.sendMessage, raw.runtime, [msg], cb);
  }

  function sendNativeMessage(host, msg, cb) {
    if (!raw || !raw.runtime || typeof raw.runtime.sendNativeMessage !== "function") {
      if (cb) cb(undefined, new Error("runtime.sendNativeMessage unavailable"));
      return;
    }
    invokeApi(raw.runtime.sendNativeMessage, raw.runtime, [host, msg], cb);
  }

  function tabsQuery(query, cb) {
    if (!raw || !raw.tabs || typeof raw.tabs.query !== "function") {
      if (cb) cb([], null);
      return;
    }
    invokeApi(raw.tabs.query, raw.tabs, [query], (tabs, err) => {
      if (cb) cb(Array.isArray(tabs) ? tabs : [], err);
    });
  }

  function sendTabMessage(tabId, msg) {
    if (!tabId || !raw || !raw.tabs || typeof raw.tabs.sendMessage !== "function") {
      return;
    }
    invokeApi(raw.tabs.sendMessage, raw.tabs, [tabId, msg], () => {});
  }

  function permissionsContains(query, cb) {
    if (!raw || !raw.permissions || typeof raw.permissions.contains !== "function") {
      if (cb) cb(false, null);
      return;
    }
    invokeApi(raw.permissions.contains, raw.permissions, [query], (granted, err) => {
      if (cb) cb(Boolean(granted && !err), err);
    });
  }

  function permissionsRequest(query, cb) {
    if (!raw || !raw.permissions || typeof raw.permissions.request !== "function") {
      if (cb) cb(false, null);
      return;
    }
    invokeApi(raw.permissions.request, raw.permissions, [query], (granted, err) => {
      if (cb) cb(Boolean(granted && !err), err);
    });
  }

  function permissionsRemove(query, cb) {
    if (!raw || !raw.permissions || typeof raw.permissions.remove !== "function") {
      if (cb) cb(false, null);
      return;
    }
    invokeApi(raw.permissions.remove, raw.permissions, [query], (removed, err) => {
      if (cb) cb(Boolean(removed && !err), err);
    });
  }

  function cookiesGetAll(query, cb) {
    if (!raw || !raw.cookies || typeof raw.cookies.getAll !== "function") {
      if (cb) cb([], null);
      return;
    }
    invokeApi(raw.cookies.getAll, raw.cookies, [query], (cookies, err) => {
      if (cb) cb(!err && Array.isArray(cookies) ? cookies : [], err);
    });
  }

  function downloadsCancel(id, cb) {
    if (!raw || !raw.downloads || typeof raw.downloads.cancel !== "function") {
      if (cb) cb(null);
      return;
    }
    invokeApi(raw.downloads.cancel, raw.downloads, [id], (_r, err) => {
      if (cb) cb(err);
    });
  }

  function downloadsErase(query, cb) {
    if (!raw || !raw.downloads || typeof raw.downloads.erase !== "function") {
      if (cb) cb(null);
      return;
    }
    invokeApi(raw.downloads.erase, raw.downloads, [query], (_r, err) => {
      if (cb) cb(err);
    });
  }

  function resetContextMenu(spec) {
    if (!raw || !raw.contextMenus || typeof raw.contextMenus.create !== "function") {
      return;
    }
    const createMenu = () => {
      try {
        if (hasBrowser) {
          const r = raw.contextMenus.create(spec);
          if (r && typeof r.catch === "function") r.catch(() => {});
        } else {
          raw.contextMenus.create(spec, () => {
            void getLastError();
          });
        }
      } catch (e) {}
    };
    if (typeof raw.contextMenus.removeAll === "function") {
      invokeApi(raw.contextMenus.removeAll, raw.contextMenus, [], () => {
        createMenu();
      });
    } else {
      createMenu();
    }
  }

  function createNotification(title, message, iconUrl) {
    if (!raw || !raw.notifications || typeof raw.notifications.create !== "function") {
      return;
    }
    // Omit Chrome-only `priority` on Firefox (Firefox WebExtensions schema throws TypeError on unknown keys).
    const opts = {
      type: "basic",
      iconUrl: iconUrl || "images/icon48.png",
      title: String(title || "Just Press Download (JPD)"),
      message: String(message || "")
    };
    if (!isFirefox()) {
      opts.priority = 2;
    }
    invokeApi(raw.notifications.create, raw.notifications, [opts], () => {});
  }

  root.jpdExt = {
    raw,
    isFirefox,
    getLastError,
    getManifest,
    storageGet,
    storageSet,
    sessionStorageGet,
    sessionStorageSet,
    sendMessage,
    sendNativeMessage,
    tabsQuery,
    sendTabMessage,
    permissionsContains,
    permissionsRequest,
    permissionsRemove,
    cookiesGetAll,
    downloadsCancel,
    downloadsErase,
    resetContextMenu,
    createNotification
  };
})(typeof globalThis !== "undefined" ? globalThis : self);
