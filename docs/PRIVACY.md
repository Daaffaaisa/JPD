# Privacy Policy — JPD Integration Module (Draft)

**Effective Date / Last Updated:** 2026-12-07  
**Product Placeholder Name:** Just Press Download (`JPD`) & JPD Integration Module Browser Extension  

---

## 1. Summary (Prominent Disclosure)

**JPD Integration Module** is a local browser companion extension for the **Just Press Download (JPD)** desktop download manager on Windows.

- **Local-Only Processing:** When you download a supported file or click **"Download with JPD"**, the extension transmits the download URL and minimal request metadata **exclusively to the Just Press Download desktop application installed on your own computer** (`127.0.0.1` loopback IPC or operating-system Native Messaging `stdio` pipe).
- **Zero External Servers:** Neither the extension nor the desktop application collects telemetry, analytics, browsing history, crash dumps, or personal data on any developer-operated or third-party external server.
- **Two Distribution Editions (`Full` vs `Store-Safe`):**
  - The **Store-Safe Edition** (`--build-store-package`) runs **zero** content scripts (`<all_urls>`) and **zero** `webRequest` listeners, using only `downloads`, `contextMenus`, `activeTab`, `storage`, `notifications`, `nativeMessaging`, and `http://127.0.0.1:19900/*`.
  - The **Full Edition** (`extension/`, distributed directly / via GitHub) additionally runs a local in-page `<video>` button (`content.js`) and local tab media URL detector (`webRequest`) so users can click **"Download with JPD"** directly on video players; detected URLs stay strictly in local browser memory until you click download, and are never sent to any external server.
- **Optional Per-Site Cookies Only With Your Explicit Consent:** Session cookies are **never** accessed by default. Cookies for a specific site are read **only** if you explicitly click **"Include login for this site"** in the extension popup and approve the browser's permission prompt for that origin.

---

## 2. Data Flow Table (What Leaves the Browser & Where It Goes)

| Data Element | Store Policy Category | When Accessed | Destination | External Server Transmission |
| :--- | :--- | :--- | :--- | :--- |
| **`url`** (Direct file URL being downloaded) | Web History / Browsing Activity | Only when an eligible file download starts or you click *"Download with JPD"* / *"Send to JPD"* | Local JPD desktop app on `127.0.0.1` / Native Messaging `stdio` | **None (0 bytes)** |
| **`referer`** (Page URL initiating the download) | Web History / Browsing Activity | Only during an intercepted or user-triggered download (required by many CDNs/mirrors to authorize direct file links) | Local JPD desktop app on `127.0.0.1` / Native Messaging `stdio` | **None (0 bytes)** |
| **`user_agent`** (Browser User-Agent string) | Technical Request Header | Sent alongside a download task so origin file servers receive a consistent client header | Local JPD desktop app on `127.0.0.1` / Native Messaging `stdio` | **None (0 bytes)** |
| **`title` & `file_size`** (Suggested filename and byte size) | Website Content / File Metadata | Provided by `downloads.DownloadItem` or active tab title when queuing a download | Local JPD desktop app on `127.0.0.1` / Native Messaging `stdio` | **None (0 bytes)** |
| **`cookie`** (`Cookie` header strictly for the download URL's origin) | Authentication Information | **Disabled by default.** Read **only** if you explicitly grant per-origin permission via *"Include login for this site"* in the popup | Local JPD desktop app on `127.0.0.1` (to authenticate your file download directly with the origin server) | **None (0 bytes)** |
| **Extension Preferences** (`jpd_language`, `jpd_blacklist_domains`, `jpd_blacklist_pages`) | User Settings | Stored locally inside `chrome.storage.local` / `browser.storage.local` | Stays inside your browser profile | **None (0 bytes)** |
| **Synced Filter Rules** (`file_types`, `exceptions` via `GET /api/rules`) | User Settings | Fetched from the local JPD desktop app (`127.0.0.1`, token-authenticated `X-JPD-Token`) to decide which downloads to intercept | Cached locally inside extension storage (`chrome.storage.local` / `browser.storage.local`); stays on your computer | **None (0 bytes)** |

---

## 3. Optional Per-Origin Cookie Permission & Impact on Authenticated Downloads

1. **Default State (Zero Cookie Access):**
   - Upon installation, the extension holds **no** host permissions for websites and **no** active `cookies` access.
   - Public file downloads (ISO images, software installers, GitHub releases, public archives, and pre-signed cloud storage links whose authorization token is in the URL) work immediately **without** cookies.
2. **Enabling Login Cookies for a Specific Site (User-Gesture Flow):**
   - If you download a file from a private portal that requires an active browser login session (for example, a private corporate intranet, university portal, or private cloud drive), open the extension popup on that tab and click **"Include login for this site"**.
   - This button invokes `permissions.request({ permissions: ["cookies"], origins: ["https://<site-domain>/*"] })` directly from your click gesture, prompting the browser's native permission dialog scoped strictly to that single origin.
   - Clicking the same button again revokes the origin permission immediately via `permissions.remove()`.
3. **What Happens If You Do Not Grant Cookie Permission on a Login-Required Download:**
   - The extension **still forwards the download URL without failing or blocking**.
   - However, because no session `Cookie` header is attached, a server that enforces cookie-based authentication may reply with `401 Unauthorized`, `403 Forbidden`, or redirect to an HTML login page instead of serving the private file. Granting login access for that site and retrying resolves this.

---

## 4. Local Security Controls & Desktop Clipboard Privacy

- All local loopback communication (`http://127.0.0.1:19900`) rejects cross-origin browser requests (`Origin` / `Host` validation, no CORS wildcard, no Private Network Access allowance) and requires a per-installation cryptographic token (`X-JPD-Token`) issued only through the operating-system Native Messaging channel to allowlisted extension IDs.
- Rules synchronization (`GET /api/rules`) transfers only `file_types` and `exceptions` from the local desktop app to the extension using the authenticated loopback channel and stores them strictly locally in extension storage (`chrome.storage.local` / `browser.storage.local`) for offline fallback.
- Application logs and NTFS Mark-of-the-Web (`Zone.Identifier`) metadata strip URL query strings and credentials so temporary download tokens are never persisted in logs or alternate data streams.
- **Desktop Clipboard Monitoring (`monitor_clipboard`, OFF by default):**
  - Opt-in only after an explicit consent prompt in Settings. Reads only `CF_UNICODETEXT` bounded to 4,096 characters locally in memory, never stores or logs clipboard text, and never transmits it externally.
  - **Sensitive Clipboard Content Exclusion:** The monitor automatically skips clipboard items marked sensitive/private by the source application (such as password managers or private browser sessions), honoring the official Windows [Cloud Clipboard and Clipboard History Formats](https://learn.microsoft.com/en-us/windows/win32/dataxchg/clipboard-formats#cloud-clipboard-and-clipboard-history-formats) and password-manager conventions:
    - `ExcludeClipboardContentFromMonitorProcessing` (any data present)
    - `CanIncludeInClipboardHistory` (`DWORD` value `0`)
    - `CanUploadToCloudClipboard` (`DWORD` value `0`)
    - `Clipboard Viewer Ignore` (any data present; KeePass, Bitwarden, 1Password convention)

---

## 5. Firefox Add-ons (AMO) Built-in Data Consent Declaration

Mozilla Firefox (`140+`) treats data sent from an extension to a local `nativeMessaging` host under the same disclosure framework as external data transmission ([Firefox Built-in Data Consent](https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/)). When building the Firefox manifest package (S3d), include the following `browser_specific_settings.gecko` declaration:

```json
{
  "browser_specific_settings": {
    "gecko": {
      "id": "{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}",
      "strict_min_version": "140.0",
      "data_collection_permissions": {
        "required": [
          "browsingActivity",
          "websiteContent"
        ],
        "optional": [
          "authenticationInfo"
        ]
      }
    }
  }
}
```

- **`browsingActivity` & `websiteContent` (`required`):** Covers transmitting the file download `url`, `referer`, and suggested `filename` to the local JPD desktop application when a download is intercepted or sent by the user.
- **`authenticationInfo` (`optional`):** Covers reading and forwarding per-origin `Cookie` headers **only** when the user explicitly grants optional cookie + origin permission for a site.

---

## 6. Contact & Data Deletion

Because all settings, download history, and files reside solely on your own Windows device (`%LOCALAPPDATA%\JustPressDownload` and your chosen download folders), uninstalling the browser extension and deleting `%LOCALAPPDATA%\JustPressDownload` permanently removes all stored data.
