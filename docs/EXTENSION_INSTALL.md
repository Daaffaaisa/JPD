# Just Press Download — Panduan Instalasi Ekstensi Multi-Browser (`docs/EXTENSION_INSTALL.md`)

Ekstensi **JPD Integration Module (`v1.3.0`)** dibangun dari satu basis kode (`extension/`) menggunakan lapisan kompatibilitas tipis `compat.js`, lalu dikemas oleh `scripts/build_extensions.py` menjadi 4 artefak target yang bersih di `dist/`.

---

## 1. Status Dukungan Browser (Matriks Kejujuran Verifikasi)

| Browser | Mesin & Target Paket | ID Ekstensi / Add-on | Status Verifikasi | Catatan |
|---|---|---|---|---|
| **Google Chrome** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi** | Diuji pada Chrome 158; bertahan normal lintas restart; *Native Messaging* & IPC HMAC teruji. |
| **Microsoft Edge** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi** | Diuji otomatis *headless* (`--load-extension`) & *Native Messaging* HKCU pada Edge 158. |
| **Brave** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Terverifikasi** | Diuji pada Brave 158; muat dari `dist/extension-chromium/` agar bebas bentrok dengan profil lama. |
| **Mozilla Firefox** | Firefox MV3 (`dist/extension-firefox`) | `justpressdownload@extensions.org` | **Belum Terverifikasi** | Kontrak `browser.*` Promise, `downloads.onCreated`, skema notifikasi tanpa `priority`, dan manifest Gecko teruji via simulasi Node VM; **belum diuji di instalasi Firefox nyata** (menunggu instalasi pengguna). |
| **Opera / Opera GX** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Belum Terverifikasi** | Kompatibel arsitektur Chromium MV3 & pemetaan proses `opera.exe`/`opera_gx.exe`; **belum diuji di instalasi Opera nyata**. |
| **Vivaldi / Arc** | Chromium MV3 (`dist/extension-chromium`) | `kajaphghkilckiohejdgmogjkhamomnb` | **Belum Terverifikasi** | Kompatibel arsitektur Chromium MV3 (`other_chromium`); **belum diuji di instalasi nyata**. |
| **Safari / Browser Mobile** | WebKit / iOS / Android | — | **Di Luar Lingkup** | Tidak mendukung Native Messaging Windows & loopback desktop JPD. |

---

## 2. Membangun Paket Ekstensi (2×2 Target)

Jalankan perintah berikut dari root repositori `idm_clone`:

```powershell
.\.venv\Scripts\python.exe scripts\build_extensions.py
```

Artefak yang dihasilkan di `dist/` (beserta berkas `.zip` siap unggah):
1. **`dist/extension-chromium/`** — **Full Edition Chromium MV3** (penggunaan harian & distribusi GitHub: intersepsi berkas + tombol unduh video mengambang YouTube/TikTok/streaming, kunci tetap `kajaphghkilckiohejdgmogjkhamomnb`).
2. **`dist/extension-firefox/`** — **Full Edition Firefox MV3** (`background.scripts` + `browser_specific_settings.gecko.id = justpressdownload@extensions.org`, intersepsi via `downloads.onCreated` + tombol video mengambang).
3. **`dist/extension-store-chromium/`** — **Store-Safe Edition Chromium MV3** (untuk Chrome Web Store / Edge Add-ons / Opera Add-ons: tanpa `content.js`, `webRequest`, `<all_urls>`, maupun `"key"`).
4. **`dist/extension-store-firefox/`** — **Store-Safe Edition Firefox MV3** (untuk pengajuan publik Mozilla AMO *listed*).

Pastikan host Native Messaging Windows juga terdaftar (cukup sekali setelah instalasi atau rebuild `.exe`):

```powershell
.\.venv\Scripts\python.exe scripts\register_extension.py
```

---

## 3. Langkah Instalasi per Browser

### A. Google Chrome (`chrome://extensions`)
1. Buka `chrome://extensions` dan aktifkan **Developer mode** di kanan atas.
2. Jika ada kartu lama *JPD Integration Module* dengan ID selain `kajaphghkilckiohejdgmogjkhamomnb`, klik **Remove**.
3. Klik **Load unpacked** dan pilih folder **`dist/extension-chromium`** (atau `extension/`).
4. Pastikan tampil versi **`1.3.0`**, ID **`kajaphghkilckiohejdgmogjkhamomnb`**, dan `0 errors`.

### B. Brave (`brave://extensions`)
1. Buka `brave://extensions` dan aktifkan **Developer mode** di kanan atas.
2. Jika ada kartu lama *JPD Integration Module*, klik **Remove**.
3. Klik **Load unpacked** dan pilih folder **`dist/extension-chromium`** *(disarankan memakai `dist/extension-chromium` daripada folder sumber lama agar bebas bentrok bila profil Brave pernah memuat versi pra-key di folder `extension/`)*.
4. Tutup Brave seluruhnya lalu buka kembali — pastikan ekstensi tetap terpasang dan popup menampilkan **Terhubung (Port 19900)**.

### C. Microsoft Edge (`edge://extensions`)
1. Buka `edge://extensions` dan aktifkan **Developer mode**.
2. Hapus kartu versi lama bila ID-nya berbeda, lalu klik **Load unpacked** -> pilih **`dist/extension-chromium`**.
3. Pastikan ID `kajaphghkilckiohejdgmogjkhamomnb` dan status popup hijau.

### D. Mozilla Firefox (`about:debugging` / `.xpi` AMO) — *Belum Terverifikasi di Browser Nyata*
Firefox **Release** mewajibkan ekstensi permanen ditandatangani oleh Mozilla Add-ons (AMO — baik jalur *listed* maupun *unlisted* self-distribution):
- **Uji sementara (semua edisi Firefox):**
  1. Buka `about:debugging#/runtime/this-firefox`.
  2. Klik **Load Temporary Add-on...** dan pilih berkas **`dist/extension-firefox/manifest.json`**.
  3. *(Catatan: add-on sementara otomatis terhapus saat Firefox ditutup — ini perilaku bawaan `about:debugging` Firefox).*
- **Pemasangan permanen di Firefox:**
  - Unggah `dist/extension-firefox.zip` (atau `dist/extension-store-firefox.zip`) ke AMO (jalur *unlisted* untuk distribusi GitHub atau *listed* untuk publik) untuk memperoleh berkas `.xpi` bertanda tangan Mozilla, lalu seret `.xpi` ke jendela Firefox; atau gunakan Firefox Developer Edition / Nightly dengan `xpinstall.signatures.required = false`.
- **Perilaku khusus Firefox MV3:**
  - Intersepsi berkas otomatis menggunakan `downloads.onCreated` (karena Firefox tidak menyediakan `downloads.onDeterminingFilename`).
  - Saat mengklik **Include login for this site** di popup, dialog izin Firefox dapat menutup popup sementara; buka kembali popup untuk melihat status `✓ Login situs disertakan`.

### E. Opera / Vivaldi / Arc — *Belum Terverifikasi di Browser Nyata*
1. Buka halaman ekstensi (`opera://extensions`, `vivaldi://extensions`, atau `arc://extensions`).
2. Aktifkan **Developer mode**, klik **Load unpacked**, lalu pilih **`dist/extension-chromium`**.
3. Pastikan chip browser terkait aktif di **Settings -> General -> Browser Integration** aplikasi desktop JPD.

---

## 4. Arti Pesan Status di Popup Ekstensi

| Warna & Status | Arti & Tindakan |
|---|---|
| **Hijau — Terhubung (Port 19900)** | Aplikasi desktop JPD berjalan, bukti kepemilikan HMAC `/api/ping?nonce=...` sah, siap menerima unduhan. |
| **Hijau — Host Terhubung (Native IPC)** | Aplikasi desktop belum terbuka (atau izin host `127.0.0.1` dibatasi browser), namun Native Messaging Host siap meluncurkan JPD otomatis saat unduhan dimulai. |
| **Merah — Port 19900 sedang dipakai program lain** | Ada program lain menduduki port `19900` (verifikasi HMAC gagal). Ekstensi **memblokir pengiriman Cookie & URL** demi keamanan; tutup program bentrok di port `19900` lalu mulai ulang JPD. |
| **Merah — Integrasi browser ini dinonaktifkan di Pengaturan JPD** | Chip browser sedang dimatikan di *Settings -> General -> Browser Integration*. Aktifkan kembali chip browser terkait. |
| **Merah — Native Host Belum Terdaftar** | Kunci registri `com.justpressdownload.host` belum terdaftar untuk browser ini. Jalankan `scripts/register_extension.py` atau installer JPD. |
| **Merah — Aplikasi Belum Aktif** | Aplikasi desktop JPD belum berjalan dan host tidak merespons. Jalankan `JustPressDownload.exe`. |
