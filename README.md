# Just Press Download (JPD)

A fast, open-source parallel download manager for Windows with multi-browser extension integration, crash-safe resume, and defense-in-depth file & IPC security.

> **Ringkasan Bahasa Indonesia:** **Just Press Download (JPD)** adalah pengelola unduhan paralel sumber terbuka (MIT) untuk Windows dengan antarmuka desktop gelap modern, akselerasi HTTP Range multi-bagian (hingga 32 koneksi), jeda/lanjutkan tahan macet, integrasi ekstensi multi-browser (Chrome, Edge, Brave, Firefox, Opera), peringatan keamanan berkas dua tingkat, dan *Mark of the Web* (`Zone.Identifier`). Lihat panduan pemasangan ekstensi di [`docs/EXTENSION_INSTALL.md`](docs/EXTENSION_INSTALL.md) dan kebijakan keamanan di [`docs/SECURITY.md`](docs/SECURITY.md).

---

## Screenshots

| Main Window | New Download — Program Info Banner | New Download — High-Risk 2-Step Confirmation |
| :---: | :---: | :---: |
| ![Main Window](docs/images/main_window.png) | ![Info Tier Banner](docs/images/new_download_info.png) | ![Hard Tier Armed Confirmation](docs/images/new_download_hard.png) |

---

## Key Features

- **Parallel HTTP Range Engine:** Splits supported downloads into up to 32 concurrent segments with atomic reassembly, automatic single-stream fallback when `Accept-Ranges` is unsupported, and crash-safe pause/resume with ETag / `Last-Modified` validation.
- **Central Slot Scheduler:** Configurable simultaneous download limit (`1–5`) for queued and batch starts, while explicit single-item starts run immediately.
- **Multi-Browser Integration:** Companion MV3 extension for **Chrome, Edge, Brave, Firefox, and Opera** in two editions (**Full** and **Store-Safe**), backed by Native Messaging and an authenticated loopback IPC server.
- **Two-Tier File Security Warnings & MOTW:**
  - **Info tier** (`.exe`, `.msi`, `.msix`, `.dll`, `.jar`, etc.): subtle single-line notice without blocking normal workflows.
  - **Hard tier** (scripts/shortcuts such as `.bat`, `.ps1`, `.vbs`, `.lnk`, `.hta`, double extensions like `.pdf.exe`, RTLO/bidi overrides, or trailing dots/spaces): amber warning banner, never auto-started silently, and 2-step confirmation (`Download anyway` / `Open anyway`).
  - Automatically writes NTFS **Mark of the Web** (`:Zone.Identifier`) with sanitized host/referrer URLs (no query strings or credentials).
- **Privacy-First Defaults:** For new installations, **Launch on Windows startup (`autorun_startup`)** and **Monitor clipboard for links (`monitor_clipboard`)** are **OFF by default** (opt-in via Settings; no `HKCU\...\Run` entry is written until you enable startup). Existing saved `settings.json` preferences are preserved without overwriting.
- **Hardened Local IPC:** Loopback-only (`127.0.0.1:19900`, `SO_EXCLUSIVEADDRUSE`), per-browser HMAC tokens (`X-JPD-Token`), cryptographic HMAC server-ownership handshake (`/api/ping?nonce=...`) before transmitting cookies/URLs, strict extension allowlist, and zero CORS/PNA wildcard headers.
- **Bilingual UI & Accessibility:** Full English and Indonesian UI (`EN`/`ID`), High-DPI aware (100% / 125% / 150%), keyboard navigation, Reduced Motion, and Opaque Mode.
- **Stream Media Support:** Optional HLS/DASH and `yt-dlp` stream downloading (requires external `ffmpeg` on `PATH` for audio/video muxing).

### Progress Window Behavior (Auto-Close & Speed Limit)

- **Auto-Close on Completion (`autoclose_progress`):**
  - **Global default:** Controlled in **Settings -> General -> Automatically close progress window on completion** (default **OFF**, so completed progress windows stay open at `100% Completed` until closed).
  - **Per-dialog override:** Each progress window's **When done** tab starts synced with the global setting. Checking or unchecking *"Close this dialog when download finishes"* overrides auto-close for that specific download only.
  - **Live sync rule:** Saving a new global `autoclose_progress` value in Settings updates any open progress windows where the user has **not** manually toggled the **When done** checkbox. Once manually toggled in a dialog, that dialog keeps its per-dialog choice and stops following subsequent global Settings changes.
- **Per-Download Speed Limit:**
  - Direct HTTP downloads (both multi-connection Range and single-connection streams) apply KB/s changes **live** via a shared token-bucket limiter without pausing.
  - Stream HD (`yt-dlp`) downloads pass `ratelimit` to `yt-dlp`; changes made mid-download take effect when the download is resumed (indicated directly on the **Speed limit** tab).

### Clipboard Monitoring Behavior (`monitor_clipboard`)

- **Opt-In with Consent:** Disabled by default for new installations. Enabling **Monitor clipboard for links** in Settings displays a clear privacy consent prompt explaining that copied text is inspected locally only and is never stored or transmitted; clicking **Cancel** keeps the switch OFF.
- **CPU-Friendly & Private:** Polls Win32 `GetClipboardSequenceNumber` (~700 ms) while active (including when minimized to tray) and stops completely (`after_cancel`) when OFF. Reads only `CF_UNICODETEXT` bounded to 4,096 characters (ignoring images, files, and oversized pastes) and never logs clipboard text.
- **Safe Confirmation & UX Guards:** Opens the **New download** confirmation dialog (never auto-starts) only for single-line `http`/`https` URLs matching `file_types` or recognized Stream HD links that are not in `exceptions`. Suppresses self-triggers from in-app *Copy link* actions, deduplicates repeated URLs, queues at most 1 URL while another modal is open, guards `Enter`/`Space` for 500 ms against accidental activation, and skips auto-popups while another application is running in fullscreen.

### Browser Integration & HKCU Registry Behavior (`browser_integration`)

- **Per-Browser HKCU Registration (No Admin Required):** Saving **Settings -> General -> Browser and clipboard** synchronizes `HKCU\...\NativeMessagingHosts\com.justpressdownload.host` idempotently using a single canonical manifest path per installation:
  - **Checked:** Registers the browser's HKCU Native Messaging key to this installation's canonical manifest (`manifests/com.justpressdownload.host.json` for Chromium browsers; `manifests/com.justpressdownload.host.moz.json` for Firefox).
  - **Unchecked:** Removes the HKCU key **only** if it points to this installation's canonical manifest — never deleting or modifying keys owned by another installation or project.
  - **Automatic `.reg` Backup & Conflict Protection:** Before modifying or removing any existing HKCU key, a `.reg` backup is exported to `%LOCALAPPDATA%\JustPressDownload\registry_backups\`. If a key points to another path, Settings displays a **Conflict** indicator per affected browser chip and leaves the foreign key untouched until you click **Use this app** and confirm.
- **Shared-Key Architecture on Windows:**
  - `Software\Google\Chrome\NativeMessagingHosts\com.justpressdownload.host` is shared by **Google Chrome, Brave, Opera, Vivaldi, Arc, and Chromium for Testing** (`chrome`, `brave`, `opera`, `other_chromium`). The key stays registered while at least one of those switches is enabled and is removed only when all four are disabled; per-browser switches are enforced at runtime by `JustPressDownloadHost.exe` and the local IPC server.
  - `Software\Chromium\NativeMessagingHosts\com.justpressdownload.host` is additionally managed for **Other Chromium** (`other_chromium`).
  - `Software\Microsoft\Edge\NativeMessagingHosts\com.justpressdownload.host` is dedicated to **Microsoft Edge** (`edge`). Because Edge falls back to `Chromium` and then `Google\Chrome` when its own key is absent, disabling Edge in Settings both removes Edge's dedicated key and blocks Edge at runtime in the host & IPC server.
  - `Software\Mozilla\NativeMessagingHosts\com.justpressdownload.host` is dedicated to **Mozilla Firefox** (`firefox`).
- **Verification Matrix on Windows:**
  - **Verified live (real browser + extension + Native Messaging host):** Chromium for Testing (`Google\Chrome` key), Microsoft Edge (`Microsoft\Edge` key & `Google\Chrome` fallback), Brave (`Google\Chrome` key; legacy `BraveSoftware\Brave-Browser` confirmed unused), and Opera (`Google\Chrome` key).
  - **Unverified live (*tidak terverifikasi*):** Branded consumer Google Chrome (blocks `--load-extension` in automated test runs; shares `Google\Chrome` key with Chromium for Testing) and release Mozilla Firefox (requires signed add-ons & final Firefox AMO ID is deferred; HKCU `Mozilla` key + `.moz.json` registration verified at registry level).

### Keyboard Shortcuts

**Main Window**

| Shortcut | Action |
| --- | --- |
| `Ctrl+N` | Open **Add URL** dialog |
| `Ctrl+,` | Open **Settings** dialog |
| `Tab` / `Shift+Tab` | Move keyboard focus across sidebar, search box, toolbar, download list, and Details panel (with cyan keyboard-only focus ring) |
| `Up` / `Down` / `Home` / `End` | Navigate download rows (or step between sidebar items / Details buttons when focused there) |
| `Space` | Activate focused button/sidebar item, or Start / Pause / Resume / Retry selected download(s) |
| `Enter` / Double-click | Open completed file, start queued, resume paused/failed, toggle Details while downloading, or activate focused button |
| `Delete` | Remove selected download(s) |
| `Ctrl+A` | Select all rows in the download list |
| `Esc` | Clear search box (when focused with text), close Details panel, or clear selection |
| `Alt+F4` | Close window / exit |

**Dialogs (New Download, Add URL, Settings, Progress, Complete, Confirmations)**

| Shortcut | Action |
| --- | --- |
| `Tab` / `Shift+Tab` | Move focus logically across controls and footer buttons (no focus traps in multiline fields) |
| `Left` / `Right` | Switch segmented tabs in **Settings** (`General` / `File types` / `Save to` / `Connection`) and **Progress** (`Status` / `Speed limit` / `When done`), or adjust segmented selectors (`8–32`, `1–5`) |
| `Space` | Toggle switches, browser chips, and checkboxes; open dropdowns; activate focused buttons |
| `Up` / `Down` | Navigate options inside open dropdown menus |
| `F2` | Start inline filename rename in **New download** dialog (when filename is focused) |
| `Enter` | Commit inline edit, choose highlighted dropdown option, activate focused button, or run the dialog's primary action |
| `Esc` | Close open dropdown first (without closing the dialog), cancel inline filename edit, or cancel/close the dialog |

---

## Installation

### 1. Desktop App (Windows 10 / 11)

**Option A — Windows Per-User Installer (`.exe`, Recommended):**
1. Download `JustPressDownload-Setup-1.0.0.exe` from GitHub Releases (no Administrator privileges required).
2. Choose your preferred language, default download folder, browsers to integrate, and startup behavior directly in the setup wizard.
3. Launch **Just Press Download** from the Desktop or Start Menu shortcut.

**Option B — Prebuilt Portable Archive (`.zip`):**
1. Download the latest `JustPressDownload-windows-x64-unsigned.zip` from GitHub Releases.
2. Extract the archive (keep `JustPressDownload.exe`, `JustPressDownloadHost.exe`, and `_internal/` together).
3. Run `JustPressDownload.exe`.

**Option C — Run from Source:**
```powershell
git clone https://github.com/Daaffaaisa/JPD.git
cd JPD
python -m venv .venv
.venv\Scripts\pip install -e .
.venv\Scripts\python.exe main_app.py
```

Or launch via the CLI (`jpd-cli`):
```powershell
.venv\Scripts\jpd-cli.exe download https://example.com/file.zip -o file.zip -p 8
```

### 2. Browser Extension (Chrome, Edge, Brave, Firefox, Opera)

Just Press Download ships **two extension editions** built from a single codebase (`extension/`):
- **Full Edition (`dist/extension-chromium`, `dist/extension-firefox`):** Includes download interception, right-click context menu, and the floating video download button.
- **Store-Safe Edition (`dist/extension-store-chromium`, `dist/extension-store-firefox`):** Minimal-permission edition designed for official browser web stores (no `<all_urls>` content scripts or `webRequest` sniffer; optional site cookies requested only on user click).

Build the packages and register the Native Messaging host + protocol handler:
```powershell
.venv\Scripts\python.exe scripts\build_extensions.py
.venv\Scripts\python.exe scripts\register_extension.py
```

For step-by-step browser loading instructions and the automated vs. manual browser verification matrix, see [`docs/EXTENSION_INSTALL.md`](docs/EXTENSION_INSTALL.md).

---

## Known Limitations

- **Windows-only:** Built around Win32 High-DPI, DWM dark titlebars, Windows Registry Native Messaging/protocol registration, and NTFS `:Zone.Identifier` streams.
- **Unsigned Executables (SmartScreen):** Prebuilt CI release binaries are currently **unsigned**, so Windows Defender SmartScreen may display an *"Unknown publisher"* prompt until open-source code signing (e.g. SignPath Foundation) is enabled. You can always verify SHA-256 checksums or build from source.
- **Firefox Minimum Version (`142.0`):** Because the Firefox MV3 manifest declares `data_collection_permissions` per Mozilla's linter requirements, **`strict_min_version` is `142.0`** — **Firefox ESR 140 is not supported**.
- **Optional `ffmpeg`:** Stream HD audio/video muxing requires `ffmpeg` and `ffprobe` on your system `PATH` (not bundled in this source repository).
- **Firefox Add-on ID:** Permanent Mozilla UUID `{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}` managed in `manifests/extension_allowlist.json`.

---

## Architecture Overview

| Package | Responsibility |
| --- | --- |
| `src/jpd_core/` | HTTP Range engine, crash-safe fragment resume, two-tier file & path security, MOTW, HMAC token/proof auth, extension packager |
| `src/jpd_gui/` | Desktop UI (`JPDApp`), dialogs (`New download`, `Progress`, `Complete`, `Settings`), dark liquid-glass theme, EN/ID localization |
| `src/jpd_scheduler/` | Thread-safe download queue, state persistence, orphan temp cleanup |
| `src/jpd_server/` | Hardened loopback HTTP IPC server (`127.0.0.1:19900`) |
| `src/jpd_broker/` | WebExtension Native Messaging stdio protocol broker |
| `src/jpd_media/` | HLS/MPEG-DASH manifest parser and media muxer |
| `src/jpd_cli/` | Command-line interface (`jpd-cli`) |
| `extension/` | Single-source MV3 WebExtension (Chromium & Firefox × Full & Store-Safe) |

---

## Dependencies & Licenses

Just Press Download is released under the **[MIT License](LICENSE)**.

| Dependency | License | Role |
| --- | --- | --- |
| `Pillow` | MIT-CMU | High-DPI icon/UI compositing |
| `requests` (+ `urllib3`, `charset-normalizer`, `idna`, `certifi`) | Apache-2.0 / MIT / BSD-3-Clause / MPL-2.0 | HTTP Range & streaming client |
| `yt-dlp` | The Unlicense | Optional streaming media extraction |
| `pystray` | **LGPL-3.0-or-later** | System tray icon (binary releases use `--onedir` layout for LGPLv3 relinkability) |
| `FFmpeg` *(optional external CLI)* | LGPL-2.1+ / LGPL-3.0+ *(unbundled)* | External subprocess media muxing |

See [`THIRD_PARTY_NOTICES.txt`](THIRD_PARTY_NOTICES.txt) for complete attributions and license obligations.

---

## Security & Privacy

- Security policy & private vulnerability reporting: [`SECURITY.md`](SECURITY.md)
- Technical security architecture: [`docs/SECURITY.md`](docs/SECURITY.md)
- Privacy policy (local-only operation, zero telemetry): [`docs/PRIVACY.md`](docs/PRIVACY.md)
- Contributing & running tests: [`CONTRIBUTING.md`](CONTRIBUTING.md)
