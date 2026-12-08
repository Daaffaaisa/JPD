# Just Press Download — Panduan Instalasi Ekstensi Multi-Browser (`docs/EXTENSION_INSTALL.md`)

Ekstensi **JPD Integration Module (`v1.4.0`)** dibangun dari satu basis kode (`extension/`) menggunakan lapisan kompatibilitas tipis `compat.js`, lalu dikemas oleh `scripts/build_extensions.py` menjadi **4 paket target (2×2)** plus arsip `.zip` siap unggah di `dist/`.

### Changelog Ekstensi — `v1.4.0` (`2026-12-07`)
- **Sinkronisasi aturan `file_types` & `exceptions` secara langsung (`GET /api/rules`):** Ekstensi mengambil daftar jenis berkas dan pengecualian situs dari aplikasi desktop lewat endpoint lokal ber-token `GET /api/rules` (setelah verifikasi bukti kepemilikan HMAC `/api/ping?nonce=...`), menyimpannya di penyimpanan lokal ekstensi (`storage.local`), dan tetap menggunakan daftar bawaan satu sumber (`DEFAULT_FILE_TYPES` dari `jpd_core/rules.py`) bila aplikasi desktop tidak sedang berjalan.
- **Perbaikan penghapusan unduhan saat browser dinonaktifkan atau host belum terdaftar:** Ketika sakelar browser dimatikan di *Settings* (`browser_disabled` / HTTP `403`) atau host Native Messaging HKCU belum terdaftar (`hostMissing`), ekstensi tidak lagi memanggil `downloads.cancel()` / `erase()` sehingga browser mengunduh berkas secara normal.
- **Perbaikan stabilitas handshake:** Memperbaiki reset `inFlightRulesPromise` / `inFlightTokenPromise` pada `.finally()` serta memastikan handshake dingin memakai penuh `NATIVE_TOKEN_TIMEOUT_MS` (`3500 ms`).
- **Kompatibilitas mundur:** Tetap kompatibel dengan `minExtensionVersion: "1.3.0"`.
- **Instruksi muat ulang dari `v1.3.0` → `v1.4.0`:**
  1. Bangun ulang paket (`.\.venv\Scripts\python.exe scripts\build_extensions.py`) dan pastikan host terdaftar (`.\.venv\Scripts\python.exe scripts\register_extension.py`).
  2. Di halaman ekstensi browser (`chrome://extensions`, `edge://extensions`, `brave://extensions`, `opera://extensions`), jika ID ekstensi sudah **`kajaphghkilckiohejdgmogjkhamomnb`**, cukup klik ikon **Reload (`⟳`)** dan pastikan versi berubah menjadi **`1.4.0`**. *(Jika ID berbeda, klik **Remove** lalu **Load unpacked** dari `dist/extension-chromium`).*
  3. Di **Firefox**, muat ulang `dist/extension-firefox/manifest.json` via `about:debugging` atau pasang ulang arsip `.xpi` hasil `dist/extension-firefox.zip`.

> **ID Permanen Firefox:**  
> ID Add-on Firefox (`{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}`) dikelola di satu sumber konfigurasi tunggal (`manifests/extension_allowlist.json`) dan dibaca otomatis oleh `extension_allowlist.py`, `extension_packager.py`, `register_extension.py`, dan `host_app.py`. Untuk instalasi permanen di Firefox Release, unggah `dist/extension-firefox.zip` ke Mozilla AMO (self-distributed / listed) untuk mendapatkan arsip `.xpi` bertanda tangan Mozilla.

---

## 1. Status Dukungan Browser (Matriks Kejujuran Verifikasi — `2026-12-05`)

> **Pembagian Jujur Otomatis vs Manual (`2026-12-05`):**
> - **Otomatis jalur positif (klik tautan → dialog *New download* → unduhan selesai SHA-256):** **Chrome for Testing / Playwright Chromium (`chromium-1223`)** dan **Microsoft Edge (`158.0.4370.45`)**. *(Catatan: Chrome bermerek sejak versi `137` tidak lagi menerima flag `--load-extension`, sehingga jalur positif otomatis dijalankan pada Chrome for Testing/Chromium dan Edge).*
> - **Otomatis tes serangan lintas-origin & keamanan IPC:** **Google Chrome (`158.0.8127.108`)**, **Brave (`158.1.100.62`)**, **Microsoft Edge (`158.0.4370.45`)**, dan **Chrome for Testing (`chromium-1223`)**.
> - **Manual oleh pemelihara (`2026-12-05`, versi terpasang di mesin pengembangan):** **Google Chrome (`158.0.8127.108`)**, **Brave (`158.1.100.62`)**, **Microsoft Edge (`158.0.4370.45`)**, **Mozilla Firefox (`161.0.1`)**, dan **Opera (`141.0.6089.55`)** — termasuk jalur positif penangkapan unduhan klik pertama di **Firefox** dan **Opera**.
> - **Belum terverifikasi:** **Vivaldi** dan **Arc**. **Di luar lingkup:** **Safari** dan browser mobile.

| Browser | Mesin & Target Paket | ID Ekstensi / Add-on | Status Verifikasi | Versi Terpasang & Cakupan Uji (`2026-12-05`) |
|---|---|---|---|---|
| **Chrome for Testing / Chromium** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi Otomatis** | **`chromium-1223`** — jalur positif penuh otomatis (`--load-extension`: klik tautan → *New download* → selesai SHA-256) & keamanan lintas-origin. |
| **Microsoft Edge** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi Otomatis & Manual** | **Edge `158.0.4370.45`** — jalur positif penuh otomatis (`--load-extension` → *New download* → SHA-256), serangan lintas-origin otomatis, & uji manual pemelihara. |
| **Google Chrome** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi Otomatis (Keamanan) & Manual (Jalur Positif)** | **Chrome `158.0.8127.108`** — tes serangan lintas-origin otomatis + uji manual pemelihara (muat, persistensi restart, penangkapan unduhan). Chrome bermerek ≥ 137 menolak `--load-extension`. |
| **Brave** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi Otomatis (Keamanan) & Manual (Jalur Positif)** | **Brave `158.1.100.62`** — tes serangan lintas-origin otomatis + uji manual pemelihara (muat dari `dist/extension-chromium/`, bertahan lintas restart, penangkapan unduhan). |
| **Mozilla Firefox** | Firefox MV3 (`dist/extension-firefox`) | `{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}` | **Terverifikasi Manual oleh Pemelihara** | **Firefox `161.0.1`** (`2026-12-05`) — uji manual jalur positif (`about:debugging`, `downloads.onCreated`, Native Messaging, popup, penangkapan unduhan klik pertama, tombol video) + simulasi Node VM + `web-ext lint` (**0 errors, 0 warnings**). |
| **Opera / Opera GX** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi Manual oleh Pemelihara** | **Opera `141.0.6089.55`** (`2026-12-05`) — uji manual jalur positif (`opera://extensions`, penangkapan unduhan klik pertama, Native Messaging). |
| **Vivaldi / Arc** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Belum Terverifikasi** | Kompatibel arsitektur Chromium MV3 (`other_chromium`); **belum diuji di instalasi nyata**. |
| **Safari / Browser Mobile** | WebKit / iOS / Android | — | **Di Luar Lingkup** | Tidak mendukung Native Messaging Windows & loopback desktop JPD. |

> **Catatan `strict_min_version: "142.0"` untuk Firefox:**  
> Nilai `"strict_min_version": "142.0"` ditetapkan karena `web-ext lint` (AMO linter) mewajibkan minimum `142.0` saat kunci `browser_specific_settings.gecko.data_collection_permissions` dideklarasikan agar validasi lintas-target bersih (`0 errors, 0 warnings`). **Konsekuensi:** **Firefox ESR 140 tidak didukung** (pengguna memerlukan Firefox `142.0` atau lebih baru).

---

## 2. Membangun Paket Ekstensi (2×2 Target + ZIP Siap Unggah)

Jalankan perintah berikut dari root repositori:

```powershell
.\.venv\Scripts\python.exe scripts\build_extensions.py
```

Artefak yang dihasilkan di `dist/` (folder + berkas `.zip` siap unggah toko & AMO *unlisted*):
1. **`dist/extension-chromium/` + `extension-chromium.zip`** — **Full Edition Chromium MV3** (penggunaan harian & distribusi GitHub: intersepsi berkas + tombol unduh video mengambang YouTube/TikTok/streaming, kunci RSA tetap `kajaphghkilckiohejdgmogjkhamomnb`).
2. **`dist/extension-firefox/` + `extension-firefox.zip`** — **Full Edition Firefox MV3** (`background.scripts` event page + `browser_specific_settings.gecko.id`, `strict_min_version: 142.0`, `data_collection_permissions` akurat, intersepsi via `downloads.onCreated` + tombol video mengambang; `.zip` siap unggah ke AMO *unlisted*).
3. **`dist/extension-store-chromium/` + `extension-store-chromium.zip`** — **Store-Safe Edition Chromium MV3** (untuk Chrome Web Store / Edge Add-ons / Opera Add-ons: tanpa `content.js`, `webRequest`, `<all_urls>`, maupun `"key"`).
4. **`dist/extension-store-firefox/` + `extension-store-firefox.zip`** — **Store-Safe Edition Firefox MV3** (untuk pengajuan publik Mozilla AMO *listed*).

Pastikan host Native Messaging Windows juga terdaftar (cukup sekali setelah instalasi atau rebuild `.exe`):

```powershell
.\.venv\Scripts\python.exe scripts\register_extension.py
```

---

## 3. Langkah Instalasi per Browser

### Penting: `Reload` vs `Remove + Load unpacked`
- Jika ekstensi **sudah terpasang dengan ID tetap `kajaphghkilckiohejdgmogjkhamomnb`**, cukup klik ikon **Reload (`⟳`)** setelah pembaruan kode/build.
- Jika kartu lama memiliki **ID berbeda** (mis. dari versi pra-`"key"`), tombol **Reload tidak akan mengubah ID** sehingga server IPC menolak `403`. Wajib klik **Remove** lalu **Load unpacked** satu kali dari `dist/extension-chromium`.

### Catatan Gelembung *Developer Mode* di Chromium (Chrome / Brave / Edge / Opera)
Browser berbasis Chromium terkadang menampilkan gelembung/banner *"Disable developer mode extensions"* saat dibuka. **Jangan klik "Disable"** jika masih menggunakan edisi *unpacked* lokal — cukup tutup notifikasi (X) atau abaikan agar ekstensi tidak dinonaktifkan.

### A. Google Chrome (`chrome://extensions`)
1. Buka `chrome://extensions` dan aktifkan **Developer mode** di pojok kanan atas.
2. Jika ada kartu lama *JPD Integration Module* dengan ID selain `kajaphghkilckiohejdgmogjkhamomnb`, klik **Remove**.
3. Klik **Load unpacked** dan pilih folder **`dist/extension-chromium`**.
4. Pastikan tampil versi **`1.4.0`**, ID **`kajaphghkilckiohejdgmogjkhamomnb`**, dan `0 errors`.

### B. Brave (`brave://extensions`)
1. Buka `brave://extensions` dan aktifkan **Developer mode** di pojok kanan atas.
2. Jika ada kartu lama *JPD Integration Module* (terutama yang memuat dari folder sumber `extension/` sebelum ada `"key"`), klik **Remove** agar tidak terjadi bentrok ID di `Secure Preferences`.
3. Klik **Load unpacked** dan pilih folder **`dist/extension-chromium`**.
4. Tutup Brave seluruhnya lalu buka kembali — pastikan ekstensi tetap terpasang dan popup menampilkan **Terhubung (Port 19900)**.

### C. Microsoft Edge (`edge://extensions`)
1. Buka `edge://extensions` dan aktifkan **Developer mode**.
2. Hapus kartu versi lama bila ID-nya berbeda, lalu klik **Load unpacked** → pilih **`dist/extension-chromium`**.
3. Pastikan ID `kajaphghkilckiohejdgmogjkhamomnb` dan status popup hijau.

### D. Mozilla Firefox (`about:debugging` / `.xpi` AMO)
Firefox **Release** mewajibkan add-on permanen ditandatangani Mozilla Add-ons (AMO):
- **Uji sementara (hilang saat Firefox ditutup):**
  1. Buka `about:debugging#/runtime/this-firefox`.
  2. Klik **Load Temporary Add-on...** dan pilih **`dist/extension-firefox/manifest.json`**.
  3. Di `about:addons` → *JPD Integration Module* → tab **Permissions**, pastikan izin situs aktif agar *content script* & loopback bekerja.
  4. *(Perilaku bawaan Firefox: add-on sementara otomatis dihapus saat Firefox ditutup).*
- **Pemasangan permanen di Firefox:**
  - **Opsi 1 — AMO *Unlisted* (Gratis, untuk semua Firefox Release):** Unggah **`dist/extension-firefox.zip`** ke [addons.mozilla.org](https://addons.mozilla.org/developers/) dengan pilihan distribusi *On your own (unlisted)* untuk menerima berkas `.xpi` bertanda tangan Mozilla secara gratis, lalu seret `.xpi` ke jendela Firefox.
  - **Opsi 2 — Firefox Developer Edition / Nightly:** Buka `about:config`, ubah `xpinstall.signatures.required` menjadi `false`, lalu pasang berkas `dist/extension-firefox.zip` sebagai `.xpi`.
- **Perilaku khusus Firefox MV3:**
  - Intersepsi berkas otomatis memakai `downloads.onCreated` + deduplikasi ID + `cancel`/`erase` (karena Firefox tidak mengimplementasikan `downloads.onDeterminingFilename`).
  - Saat mengklik **Include login for this site** di popup, dialog izin Firefox dapat menutup popup sementara; buka kembali popup untuk melihat status `✓ Login situs disertakan`.

### E. Opera (*Terverifikasi Manual*) & Vivaldi / Arc (*Belum Terverifikasi*)
1. Buka halaman ekstensi (`opera://extensions`, `vivaldi://extensions`, atau `arc://extensions`).
2. Aktifkan **Developer mode**, klik **Load unpacked**, lalu pilih **`dist/extension-chromium`**.
3. Pastikan chip browser terkait aktif di **Settings → General → Browser Integration** aplikasi desktop JPD.

---

## 4. Pemecahan Masalah (*Troubleshooting*)

| Gejala | Penyebab Umum | Solusi |
|---|---|---|
| **Ekstensi hilang setelah restart Firefox** | Dimuat melalui `about:debugging` (*Load Temporary Add-on*). | Gunakan `.xpi` bertanda tangan dari AMO (*unlisted*, gratis) atau Firefox Developer Edition / Nightly (`xpinstall.signatures.required = false`). |
| **Ekstensi hilang atau error setelah restart Chromium / Brave** | (1) Folder sumber `dist/extension-chromium` dipindah/dihapus; (2) mengklik *Disable* pada gelembung *Developer mode*; (3) membuka profil browser berbeda; atau (4) sisa entri lama pra-`"key"` di `Secure Preferences` bentrok pada path yang sama. | Pertahankan lokasi folder tetap, aktifkan kembali *Developer mode*, pastikan profil browser sama, dan hapus kartu lama sebelum *Load unpacked* dari `dist/extension-chromium`. |
| **Popup menampilkan `Token belum ada — Muat ulang ekstensi`** | ID ekstensi berubah atau *service worker* belum selesai handshake token Native Messaging. | Klik **Reload (`⟳`)** pada kartu ekstensi; jika ID bukan `kajaphghkilckiohejdgmogjkhamomnb`, lakukan **Remove → Load unpacked**. |
| **Popup menampilkan `Izin akses lokal (127.0.0.1) dicabut`** | Izin akses situs ekstensi dimatikan manual di halaman ekstensi browser. | Buka detail ekstensi di browser dan aktifkan kembali izin akses situs (*Site access* / *Permissions*). |
| **Popup menampilkan `Server tidak terverifikasi — Port 19900 sedang dipakai program lain`** | Program lain menduduki `127.0.0.1:19900` (verifikasi HMAC `/api/ping?nonce=...` gagal). | Tutup program bentrok di port `19900` lalu mulai ulang Just Press Download. Ekstensi sengaja memblokir pengiriman URL & Cookie demi keamanan. |

---

## 5. Arti 7 Kondisi Status di Popup Ekstensi

| Warna & Kondisi | Pesan (ID / EN) | Arti & Tindakan |
|---|---|---|
| **Hijau — Terhubung** | `Just Press Download (JPD) Terhubung (Port 19900)` / `Connected (Port 19900)` | Aplikasi desktop berjalan, bukti kepemilikan HMAC sah, token valid, dan versi ekstensi sesuai. |
| **Hijau — Aplikasi belum berjalan (Host siap)** | `Aplikasi belum berjalan (Native Host siap membuka JPD)` / `App not running (Native Host ready to launch JPD)` | Aplikasi desktop sedang tertutup, namun Native Host terdaftar dan akan meluncurkan JPD otomatis saat unduhan dimulai. |
| **Merah — Aplikasi tidak berjalan** | `Aplikasi Belum Aktif (Buka Just Press Download)` / `Application Offline (Launch Just Press Download)` | Aplikasi desktop tidak berjalan dan Native Host tidak merespons. Jalankan `JustPressDownload.exe`. |
| **Merah — Token belum ada** | `Token belum ada — Muat ulang ekstensi (Reload the extension)` / `Token missing — Reload the extension` | Handshake token tidak menghasilkan token sah atau ID ekstensi tidak cocok allowlist. Klik **Reload** (atau *Remove → Load unpacked*). |
| **Merah — Server tidak terverifikasi** | `Server tidak terverifikasi — Port 19900 sedang dipakai program lain` / `Unverified server — Port 19900 is in use by another program` | Port `19900` dipakai proses lain; pengiriman URL/Cookie diblokir keras. |
| **Merah — Browser dinonaktifkan** | `Integrasi browser ini dinonaktifkan di Pengaturan JPD` / `Integration for this browser is disabled in JPD Settings` | Chip browser terkait sedang dimatikan di *Settings → General → Browser Integration*. |
| **Merah — Izin loopback dicabut** | `Izin akses lokal (127.0.0.1) dicabut — ...` / `Loopback permission (127.0.0.1) revoked — ...` | Izin host `http://127.0.0.1:19900/*` dicabut pengguna di halaman ekstensi browser. |
| **Merah — Ekstensi usang** | `Ekstensi usang — Perbarui atau muat ulang ekstensi JPD` / `Extension outdated — Update or reload the JPD extension` | Versi `manifest.json` ekstensi lebih lama daripada `minExtensionVersion` yang diminta aplikasi desktop. |

---

## 6. Alat Pengujian Pengembangan (Tanpa Dependensi Produksi)
- **Playwright Chromium / Chrome for Testing (`chromium-1223`):** Dipakai untuk uji E2E muat ekstensi `--load-extension` secara otomatis karena Chrome bermerek ≥ 137 menonaktifkan flag tersebut. Memperoleh: `npx playwright install chromium` (hanya di mesin pengembang, tidak dibundel ke aplikasi).
- **Mozilla `web-ext` linter:** Memvalidasi paket `dist/extension-firefox` dan `dist/extension-store-firefox` terhadap aturan AMO terbaru. Menjalankan tanpa instalasi permanen:
  ```powershell
  npx --yes web-ext lint --source-dir dist\extension-firefox
  npx --yes web-ext lint --source-dir dist\extension-store-firefox
  ```
