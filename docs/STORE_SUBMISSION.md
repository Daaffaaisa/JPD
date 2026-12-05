# Browser Extension Store Submission Guide & Manual Verification Checklist

> [!IMPORTANT]
> **Arsitektur Dua Varian Paket (`Full Edition` vs `Store-Safe Edition`):**
> - **Folder `extension/` (Full Edition — Penggunaan Harian & Distribusi Langsung/GitHub):** Mempertahankan penuh tombol unduh video mengambang (`content.js` + deteksi aliran media) di YouTube (`/watch` & `/shorts`), TikTok, dan pemutar `<video>` situs web umum, ditambah pengamanan token HMAC S3c-2 dan izin cookie opsional per-origin.
> - **Paket `dist/extension-store/` (Store-Safe Edition — Khusus Pengajuan Chrome Web Store / Edge Add-ons):** Dihasilkan otomatis lewat `python scripts/register_extension.py --build-store-package` tanpa `content.js`, tanpa `webRequest`, tanpa `<all_urls>`, dan tanpa kode khusus YouTube/streaming agar 100% patuh terhadap larangan YouTube di Chrome Web Store.
> - **Status Verifikasi Peramban (`2026-12-05`):**
>   - **Otomatis jalur positif (klik tautan → *New download* → selesai SHA-256):** Chrome for Testing (`chromium-1223`) dan Microsoft Edge (`158.0.4370.45`). *(Chrome bermerek ≥ 137 menolak `--load-extension`).*
>   - **Otomatis tes serangan lintas-origin:** Google Chrome (`158.0.8127.108`), Brave (`158.1.100.62`), Microsoft Edge (`158.0.4370.45`), dan Chrome for Testing (`chromium-1223`).
>   - **Manual oleh pemelihara (`2026-12-05`):** Chrome (`158.0.8127.108`), Brave (`158.1.100.62`), Edge (`158.0.4370.45`), Mozilla Firefox (`161.0.1`), dan Opera (`141.0.6089.55`) — termasuk jalur positif di Firefox & Opera. Vivaldi dan Arc belum terverifikasi.
>   - ID Firefox (`justpressdownload@extensions.org`) ditahan sementara di satu sumber `manifests/extension_allowlist.json` (**`TODO(firefox-id)`** sebelum publikasi AMO). Deklarasi `data_collection_permissions` Firefox ditetapkan jujur: `required: ["browsingActivity", "websiteContent"]`, `optional: ["authenticationInfo"]` dengan `strict_min_version: "142.0"` (ditetapkan agar `web-ext lint` 0 peringatan; konsekuensinya **Firefox ESR 140 tidak didukung**).

---

## 1. Tabel Kebijakan Resmi per Toko Ekstensi

| Topik Kebijakan | Chrome Web Store (CWS) | Microsoft Edge Add-ons *(belum diverifikasi pengguna)* | Mozilla Firefox AMO *(belum diverifikasi pengguna)* | Opera Add-ons *(belum diverifikasi pengguna)* |
| :--- | :--- | :--- | :--- | :--- |
| **1. Pengunduhan YouTube / Situs Streaming** | **Dilarang keras.** Ekstensi yang memfasilitasi unduhan YouTube atau menyembunyikan fungsi tersebut di aplikasi pendamping melanggar ToS/IP & klausul *Enforcement Circumvention*. | **Dilarang** untuk konten berhak cipta tanpa izin, *paywall*, atau pembobolan DRM (§ 2.1 & § 2.2). | Mengizinkan pengunduh media HTTP umum selama mematuhi hukum hak cipta, namun **melarang keras pembobolan DRM** (§ 2). | Mengizinkan pengunduh berkas umum sesuai *One Goal Policy*, melarang pembobolan DRM & pelanggaran hak cipta. |
| **2. Aplikasi Desktop Pendamping (`nativeMessaging`)** | Diizinkan bila diungkap jelas di deskripsi toko, UI popup tetap informatif saat aplikasi belum terpasang, dan tautan installer disertakan di *Test instructions*. | Diizinkan bila ketergantungan perangkat lunak dijelaskan di deskripsi (§ 1.2.3) dan tautan installer diberikan di *Notes for certification* (§ 1.3). | Diizinkan bila diungkap tanpa kejutan (§ 1 *No Surprises*) dan tautan aplikasi disertakan di *Notes for Reviewers* (§ 3). | Diizinkan dengan moderasi manual penuh; wajib mencantumkan penjelasan jelas & langkah uji untuk moderator. |
| **3. Prinsip Izin Minimum & `cookies`** | Wajib *Least Privilege*: tidak boleh meminta `<all_urls>` bila `downloads` + `activeTab` + `optional_host_permissions` mencukupi. | Hanya boleh meminta izin minimum untuk fungsi yang diimplementasikan saat ini (§ 1.6). | Wajib meminimalkan izin (§ 4) dan memakai `activeTab` / `permissions.request()` per situs. | Menolak izin redundan atau izin yang tidak terpakai di kode. |
| **4. Kebijakan Privasi & Pengungkapan Data** | **Wajib** mencantumkan URL Kebijakan Privasi + *Prominent Disclosure* bahwa URL unduhan dikirim ke aplikasi desktop lokal. | **Wajib** mencantumkan URL Kebijakan Privasi yang akurat (§ 1.5.2). | **Wajib** Kebijakan Privasi + deklarasi `data_collection_permissions` di `manifest.json` (§ 6 mencakup `nativeMessaging`). | **Wajib** transparan dan hanya dengan otorisasi pengguna. |
| **5. Larangan Peniruan Merek (*Impersonation*)** | **Dilarang keras** memakai nama, singkatan menyesatkan, atau aset visual `"IDM"` / `"Internet Download Manager"` / `"Tonec"`. | **Dilarang** memakai logo pihak ketiga atau *keyword stuffing* merek pesaing (§ 1.1.4 & § 2.2). | **DilarANG** menyiratkan afiliasi dengan vendor lain (§ 1 & § 2). | **Dilarang** menyiratkan ekstensi dibuat/didukung vendor pihak ketiga. |

### Tautan Sumber Resmi & Tanggal Pengambilan (`2026-11-30` / `2026-12-03`)
- **Chrome Web Store:**
  - [Developer Program Policies](https://developer.chrome.com/docs/webstore/program-policies/policies) (diambil `2026-11-30`)
  - [Use of Permissions](https://developer.chrome.com/docs/webstore/program-policies/permissions) (diambil `2026-11-30`)
  - [Quality Guidelines — Companion Software](https://developer.chrome.com/docs/webstore/program-policies/quality) (diambil `2026-11-30`)
  - [User Data Privacy & Prominent Disclosure FAQ](https://developer.chrome.com/docs/webstore/program-policies/user-data-faq) (diambil `2026-11-30`)
  - [Impersonation & Intellectual Property](https://developer.chrome.com/docs/webstore/program-policies/impersonation) (diambil `2026-11-30`)
- **Microsoft Edge Add-ons *(belum diverifikasi pengguna)*:**
  - [Microsoft Edge Add-ons Developer Policies](https://learn.microsoft.com/en-us/microsoft-edge/extensions-developer/policy/developer-policies) (diambil `2026-11-30`)
  - [Publish a Microsoft Edge Extension — Certification Notes](https://learn.microsoft.com/en-us/microsoft-edge/extensions-developer/publish/publish-extension) (diambil `2026-11-30`)
- **Mozilla Firefox Add-ons / AMO *(belum diverifikasi pengguna)*:**
  - [Firefox Add-on Policies](https://extensionworkshop.com/documentation/publish/add-on-policies/) (diambil `2026-11-30`)
  - [Firefox Built-in Data Consent (`data_collection_permissions`)](https://extensionworkshop.com/documentation/develop/firefox-builtin-data-consent/) (diambil `2026-11-30`)
  - [Request the Right Permissions](https://extensionworkshop.com/documentation/develop/request-the-right-permissions/) (diambil `2026-11-30`)
- **Opera Add-ons *(belum diverifikasi pengguna)*:**
  - [Opera Extensions Acceptance Criteria](https://dev.opera.com/extensions/acceptance-criteria/) (diambil `2026-11-30`)
  - [Opera Publishing Guidelines](https://dev.opera.com/extensions/publishing-guidelines/) (diambil `2026-11-30`)

---

## 2. Draf Deskripsi Listing Toko (Jujur & Memenuhi *Prominent Disclosure*)

### English Store Listing Draft
> **Summary (<= 132 chars):**  
> Official browser companion for the Just Press Download desktop app on Windows — sends file downloads to your local download manager.
>
> **Detailed Description:**  
> **Just Press Download Companion** connects your web browser with the **Just Press Download** desktop application for Windows so direct HTTP/HTTPS file downloads (archives, installers, ISO images, documents, and direct media files) can be managed and resumed with multi-connection acceleration in the desktop app.
>
> **REQUIREMENT — DESKTOP COMPANION APP:**  
> This extension requires the **Just Press Download for Windows** desktop application installed on your computer. Without the desktop app installed, the popup displays an offline status indicator and normal browser downloads remain unaffected.
>
> **PRIVACY & DATA DISCLOSURE (LOCAL-ONLY TRANSMISSION):**  
> - When an eligible file download begins or when you click **"Download with JPD"** / **"+ Send to Just Press Download"**, this extension sends the file's download URL, referring page URL, suggested filename, file size, and User-Agent **solely to the Just Press Download desktop application running locally on your computer** (`127.0.0.1` loopback / OS Native Messaging).  
> - **Zero external servers:** No browsing data, URLs, or personal data are ever sent to developer servers, analytics providers, or third parties.  
> - **No global page scripts:** The extension does not inject scripts into websites or monitor general browsing traffic.  
> - **Optional per-site login cookies:** Session cookies are **never** accessed by default. Only if you click **"Include login for this site"** in the popup for a specific portal does the browser request permission for that single domain so authenticated file downloads can complete locally.
>
> **Key Features:**  
> - Automatic handoff of standard file downloads (`.zip`, `.7z`, `.iso`, `.exe`, `.pdf`, etc.) with one-click per-site exclusion toggle.  
> - Right-click context menu (**"Download with JPD"**) on direct file links.  
> - Optional per-site login cookie authorization revocable in one click.

---

## 3. Tabel Justifikasi Tiap Izin (Untuk Formulir Peninjauan Toko)

| Permission / Key | Exact Usage in Extension | Justification Text for Store Reviewers |
| :--- | :--- | :--- |
| `downloads` | `background.js` (`downloads.onDeterminingFilename`, `cancel`, `erase`) | Required to detect when a standard direct file download starts, cancel the duplicate built-in browser transfer, and hand the file URL to the user's local Just Press Download desktop app. |
| `contextMenus` | `background.js` (`contextMenus.create` `"jpd_download_link"`) | Adds a single *"Download with JPD"* right-click menu item on links and direct media elements so users can explicitly send a link to the desktop app. |
| `nativeMessaging` | `background.js` & `popup.js` (`sendNativeMessage("com.justpressdownload.host", ...)`) | Required to perform cryptographic IPC token handshake with the local Windows companion app and launch the local app when a download is triggered while the app is closed. |
| `storage` | `background.js` & `popup.js` (`storage.local`) | Stores user preferences locally in the browser (UI language ID/EN and the list of user-excluded domains/pages where downloads should stay in the browser). |
| `activeTab` | `popup.js` (`tabs.query({ active: true, currentWindow: true })`) | Used only when the user opens the toolbar popup or clicks the context menu, to display the current tab's domain for the per-site exclusion switch and per-site optional login button — avoiding broad `<all_urls>` host access. |
| `notifications` | `background.js` (`notifications.create`) | Displays brief confirmation notifications when a file download has been handed off to the local desktop app. |
| `host_permissions`: `http://127.0.0.1:19900/*` | `background.js` & `popup.js` (`fetch("http://127.0.0.1:19900/...")`) | Scoped strictly to localhost port `19900` to communicate with the authenticated local Just Press Download desktop app IPC endpoint; grants zero access to external websites. |
| `optional_permissions`: `cookies` + `optional_host_permissions`: `http://*/*`, `https://*/*` | `popup.js` (`permissions.request`) & `background.js` (`permissions.contains` + `cookies.getAll`) | Requested **only** on explicit user click of *"Include login for this site"* for a single origin (`https://example.com/*`), enabling the local desktop app to download files located behind an authenticated browser session. |

---

## 4. Instruksi Uji untuk Peninjau Toko (*Notes for Reviewers*)

Salin templat berikut ke kolom **Test instructions / Notes for certification / Notes for Reviewers** (isi URL rilis resmi dan hash SHA-256 sebelum submit):

```text
COMPANION DESKTOP APP TEST INSTRUCTIONS (Windows 10 / 11 x64):

1. Standalone Extension Check (No Desktop App Installed):
   - Click the extension toolbar icon.
   - Verify the popup opens cleanly without errors and displays "Application Offline (Launch Just Press Download)".
   - Download any file (e.g. https://proof.ovh.net/files/1Mb.dat) and verify when the site toggle is disabled or desktop app is absent, no crash occurs.

2. Full End-to-End Companion App Check:
   - Download the per-user Windows installer (no Administrator rights required):
     URL: https://github.com/<ORG>/<REPO>/releases/download/v<VERSION>/JustPressDownload-Setup-<VERSION>.exe
     SHA-256: <SHA256_HEX_OF_INSTALLER>
   - Run the installer and launch "Just Press Download".
   - Click the extension toolbar icon -> verify green status "Connected (Port 19900)".
   - Right-click any direct file link (e.g. https://proof.ovh.net/files/10Mb.dat) -> select "Download with JPD".
   - Verify the "New download" dialog opens in the local desktop app with the file URL and size, and zero network requests are made by the extension to any external server.
```

---

## 5. Daftar Uji Manual Pengguna untuk Firefox & Opera (Saat Sudah Dipasang)

Jalankan langkah berikut setelah memasang **Mozilla Firefox** dan **Opera** di Windows:

1. **Verifikasi Registri & Manifest Lokal:**
   ```powershell
   cd "f:\Antigravity Project\REA\idm_clone"
   .\.venv\Scripts\python.exe scripts\register_extension.py --verify
   ```
   Pastikan `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.justpressdownload.host` (dibaca Opera) dan `HKCU\Software\Mozilla\NativeMessagingHosts\com.justpressdownload.host` (dibaca Firefox) mengarah ke berkas manifest yang ada dan valid.
2. **Mozilla Firefox (`about:debugging#/runtime/this-firefox`):**
   - Klik **Load Temporary Add-on...** dan pilih paket Firefox hasil build (di S3d: `dist/extension-firefox/manifest.json` dengan `browser_specific_settings.gecko.id = "justpressdownload@extensions.org"`).
   - Buka aplikasi desktop Just Press Download, pastikan chip **Mozilla Firefox** aktif di *Settings -> General*.
   - Buka popup ekstensi di Firefox -> pastikan status **Terhubung** dan `host_app` mengenali proses induk `firefox.exe`.
   - Matikan chip **Mozilla Firefox** di *Settings* lalu klik *Save* -> coba kirim tautan dari Firefox -> pastikan ditolak (`403` / dinonaktifkan) tanpa memengaruhi Chrome/Brave.
3. **Opera (`opera://extensions` -> Mode Pengembang -> *Load unpacked*):**
   - Muat folder ekstensi Chromium (`extension/` atau `dist/extension-chromium/`), catat bahwa ID ekstensi 32-karakter sama persis dengan Chrome/Brave/Edge berkat `"key"` tetap.
   - Di *Settings -> General*, aktifkan chip **Opera Browser** (bawaan `False`!).
   - Klik kanan tautan berkas di Opera -> *Download dengan JPD* -> pastikan dialog unduhan muncul di aplikasi desktop dan proses induk dikenali sebagai `opera.exe`.
   - Matikan chip **Opera Browser** sementara chip **Google Chrome** tetap hidup -> pastikan unduhan dari Opera ditolak meskipun Opera membaca kunci registri Chrome yang sama!
