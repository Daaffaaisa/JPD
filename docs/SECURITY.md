# Just Press Download — Arsitektur Keamanan & Panduan Muat Ulang Ekstensi (`docs/SECURITY.md`)

Dokumen ini menjelaskan model ancaman, batas kepercayaan, kontrak keamanan antarmuka lokal (IPC loopback, Native Messaging Host, dan protokol `justpressdownload://`), perlindungan penulisan berkas, serta langkah pemutakhiran ekstensi browser (`v1.4.0`).

---

## 1. Model Ancaman (*Threat Model*) & Batas Kepercayaan

Just Press Download beroperasi sebagai aplikasi desktop pengguna lokal yang menerima instruksi unduhan dari ekstensi browser melalui dua saluran lokal: **Native Messaging** (`host_app.py` / `JustPressDownloadHost.exe`) dan **Server HTTP Loopback** (`127.0.0.1:19900`).

Ancaman yang dimitigasi secara berlapis:
1. **Situs web berbahaya di browser pengguna (*Cross-Origin / Private Network Access / CSRF*):** Halaman web mencoba memanggil `http://127.0.0.1:19900/api/download` atau membaca daftar riwayat unduhan dari `/api/status`.
2. **Pembajakan port lokal (*Local Port Hijacking / Impostor Server*):** Proses lain milik pengguna yang sama telah lebih dulu menduduki `127.0.0.1:19900` untuk memanen `Cookie`, URL bertanda tangan, atau token IPC dari ekstensi.
3. **Penyalahgunaan proses lokal bukan browser atau browser yang dinonaktifkan:** Skrip lokal mencoba meminta token ke Native Messaging Host atau menggunakan token milik browser yang sedang dimatikan di *Settings*.
4. **Penulisan berkas ke lokasi sensitif (*Path Traversal, NTFS ADS, & Junction TOCTOU*):** Server jarak jauh atau payload `/api/download` mencoba menyuntikkan `..\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\evil.bat`, nama perangkat Windows (`CON`, `NUL`), karakter bidi/kontrol Unicode, atau menukar folder unduhan menjadi *NTFS junction* tepat sebelum berkas dibuka.
5. **Injeksi argumen pada handler protokol `justpressdownload://`:** Tautan web jahat mencoba mengeksekusi `.bat` shell (`cmd.exe` metacharacter) atau menyisipkan flag tambahan (`--autostart`, `--xyz`) pada peluncuran aplikasi.
6. **Kebocoran rahasia di berkas log & *Mark of the Web*:** Query string bertanda tangan (`?sig=...&token=...`), kredensial `user:pass@`, header `Cookie` / `Authorization`, maupun `X-JPD-Token` bocor ke log diagnostik atau metadata NTFS.

---

## 2. Pengamanan Server IPC Loopback (`127.0.0.1:19900`)

### 2.1 Bind Eksklusif & Penolakan Port Sibuk (Tanpa Port Acak)
- `LocalDownloadServer` hanya mengikat ke `127.0.0.1` dengan `allow_reuse_address = False` dan `SO_EXCLUSIVEADDRUSE = 1` di Windows sehingga dua proses tidak pernah dapat berbagi port `19900` secara diam-diam.
- **Tidak ada fallback ke port acak:** Bila `127.0.0.1:19900` sedang dipakai proses lain (bukan instans Just Press Download milik pengguna), server melempar `PortInUseError`, aplikasi tetap berjalan dalam mode aman terdegradasi, dan menampilkan peringatan merah di bilah status:
  - EN: `Port 19900 is in use by another program`
  - ID: `Port 19900 sedang dipakai program lain`

### 2.2 Bukti Kepemilikan Server HMAC (`/api/ping?nonce=...`) Sebelum Mengirim Cookie
Untuk mencegah server palsu di `19900` mencuri `Cookie` maupun `X-JPD-Token`:
1. **Pemisahan Domain Kriptografis (*Domain Separation*):** Rahasia per instalasi `%LOCALAPPDATA%\JustPressDownload\ipc_secret.key` (dibuat atomik dengan ACL khusus SID pengguna saat ini) menurunkan `proofKey` secara terpisah dari token otentikasi:
   - `proofKey = HMAC-SHA256(ipc_secret, "jpd-server-proof-v1")` (khusus verifikasi kepemilikan server `/api/ping`, tidak pernah dapat dipakai sebagai `X-JPD-Token`).
   - `X-JPD-Token` diturunkan dengan domain berbeda `HMAC-SHA256(ipc_secret, "jpd-ipc-v1|<browser>|<ts_hex>")`.
   - `proofKey` hanya dibagikan melalui saluran Native Messaging (`get_token`) dan **tidak pernah** dikirim ke *content script* maupun halaman web.
2. **Nonce Acak Sekali Pakai Berumur Singkat (*Single-Use Nonce + TTL 60 dtk*):** Sebelum mengirim `Cookie`, URL, atau `X-JPD-Token`, ekstensi (`background.js`, `popup.js`), `host_app.py`, dan peluncur single-instance `main_app.py` membangkitkan nonce acak 128-bit (`16` byte CSPRNG) dan memanggil `GET /api/ping?nonce=<random_hex>` **tanpa** menyertakan rahasia apa pun.
3. **Penolakan Replay Nonce di Sisi Server:** `LocalDownloadServer` menyimpan cache nonce terikat (`_NonceReplayGuard`, TTL `60` detik, batas `4096` entri) dan **menolak pengiriman ulang nonce yang sama dengan HTTP `403 nonce_replayed`**.
4. **Pengiriman Token & Cookie Hanya Setelah Bukti Valid:** Klien memverifikasi bahwa respons JSON memuat `proof == hex(HMAC-SHA256(proofKey, "jpd-pong-v1|" + nonce))` dalam waktu konstan. Hanya setelah bukti server valid, `X-JPD-Token`, URL, dan cookie (bila diizinkan per situs) dikirim ke `POST /api/download`. Bila verifikasi gagal, pengiriman dibatalkan keras dan popup menampilkan peringatan merah `Port 19900 is occupied by another program! Refusing to send cookies or URLs.`
5. **Isolasi *Content Script* (Full Edition):** Token IPC, `proofKey`, bukti server, dan cookie hanya disimpan di *background service worker / event page* dan tidak pernah diteruskan ke `content.js` atau halaman web (balasan `runtime.onMessage` disaring dengan daftar izin ketat). Seluruh pesan dari *content script* divalidasi `sender.id === runtime.id`, skema URL ketat `http:`/`https:`, dan tidak pernah dipercaya untuk memaksa `auto_start = true`.

### 2.3 Kontrak Endpoint, Header, Ukuran Body, & Rate Limit

| Endpoint | Metode | Syarat Otentikasi & Header | Perilaku & Batas |
|---|---|---|---|
| `/api/ping` | `GET` | `Host: 127.0.0.1:<port>`; parameter query opsional hanya `nonce` alfanumerik (`8..128` karakter). | Tanpa rahasia; mengembalikan `{"status": "ok"}` (ditambah `nonce` & `proof` HMAC bila `nonce` dikirim). |
| `/api/download` | `POST` | `Host` loopback tepat, `Origin` di daftar izin ekstensi (`chrome-extension://kajaphghkilckiohejdgmogjkhamomnb` atau `moz-extension://<uuid>`), `Content-Type: application/json`, `X-JPD-Token` valid (`hmac.compare_digest`), chip browser aktif di *Settings*. | Ukuran body maksimal **`65536` byte (64 KB)**; timeout soket `10 dtk`; max koneksi konkuren `32`; token-bucket `20 req/dtk` (*burst* `30`, selebihnya `429`); field `folder` dari klien diabaikan. |
| `/api/rules` | `GET` | Sama dengan `/api/download` (`Host`, `Origin` terdaftar, `X-JPD-Token` valid, chip browser aktif; klien memverifikasi bukti `/api/ping?nonce=...` terlebih dahulu). | Hanya mengembalikan aturan `fileTypes`, `exceptions`, pola ter-normalisasi (`fileTypePatterns`, `exceptionPatterns`), dan `rulesVersion` — tanpa daftar tugas, path lokal, maupun setelan lain. Ekstensi menyimpan salinan aturan ini secara **lokal saja** di penyimpanan ekstensi (`chrome.storage.local` / `browser.storage.local`) dan tidak pernah mengirimnya keluar perangkat. |
| `/api/status` | `GET` | Sama dengan `/api/download` (`Host`, `Origin` terdaftar, `X-JPD-Token` valid, chip browser aktif). | Hanya mengembalikan `id`, `filename`, `status`, `progress`, `speed`, `error` tersanitasi, dan `url` yang sudah dibersihkan dari query/fragment/userinfo (tanpa path berkas lokal). |
| `*` (Preflight) | `OPTIONS` | Ditolak keras (`403 cors_forbidden`) untuk seluruh pemanggil. | **Tidak pernah** mengirim `Access-Control-Allow-Origin` maupun `Access-Control-Allow-Private-Network: true`; ekstensi sah mengakses loopback langsung lewat `host_permissions`. |

---

## 3. Daftar Izin Ekstensi Satu Sumber & Identifikasi Browser

- **Satu Sumber Kebenaran (`manifests/extension_allowlist.json`):**
  - ID Chromium tetap: `kajaphghkilckiohejdgmogjkhamomnb` (diturunkan secara deterministik dari kunci publik RSA 2048-bit `"key"` di `extension/manifest.json`).
  - ID Add-on Firefox: `{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}`.
  - Seluruh komponen (`scripts/register_extension.py`, `src/jpd_server/server.py`, dan `src/jpd_core/extension_allowlist.py`) membaca berkas tunggal ini; tidak ada duplikasi konstanta ID di kode.
- **Identifikasi Rantai Proses Induk (`src/jpd_core/browser_ident.py`):**
  - Saat browser menjalankan `JustPressDownloadHost.exe` / `host_app.py`, host menelusuri pohon proses induk Windows (`CreateToolhelp32Snapshot` + `QueryFullProcessImageNameW`), melewati pembungkus konsol transparan (`cmd.exe`, `conhost.exe`), dan mengklasifikasikan biner browser pemanggil (`chrome`, `edge`, `brave`, `opera`, `firefox`, `other_chromium`, atau `unknown`).
  - Token yang diterbitkan berbentuk `v1.<browser>.<ts_hex>.<mac>`. Bila pengguna mematikan chip browser terkait di `Settings -> General -> Browser Integration`, baik `host_app.py` maupun `LocalDownloadServer` langsung menolak permintaan dari browser tersebut secara *real-time*.

---

## 4. Perlindungan Sistem Berkas, Protokol `justpressdownload://`, & Pembersihan Log

1. **Sanitasi Nama Berkas & Anti-TOCTOU Junction (`src/jpd_core/security.py`):**
   - Semua pintu masuk (`/api/download`, broker Native Messaging, protokol `justpressdownload://`, CLI, dan impor daftar) memakai modul sanitasi tunggal: membuang pemisah direktori, karakter kontrol/bidi Unicode, nama cadangan DOS (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`), titik/spasi ekor, dan aliran NTFS ADS (`:stream`).
   - Direktori tujuan hanya berasal dari 7 kategori kanonik aplikasi (`validate_client_category`).
   - Sebelum berkas dibuat **dan sesudah** berkas dibuka (`verify_open_file_handle` via `os.path.realpath` pada handle/path terbuka), aplikasi memverifikasi bahwa target nyata tidak melompat keluar dari folder kategori melalui *NTFS junction* atau *symlink*.
2. **Peringatan Ekstensi Berbahaya & Mark of the Web (`Zone.Identifier`):**
   - 32 ekstensi eksekusi/skrip berbahaya (`.exe`, `.msi`, `.bat`, `.cmd`, `.ps1`, `.vbs`, `.js`, `.hta`, `.scr`, `.lnk`, `.reg`, `.dll`, `.jar`, dll.) serta ketidakcocokan ekstensi ganda (`invoice.pdf.exe`) selalu memicu lencana peringatan keamanan dan menolak mulai otomatis tanpa konfirmasi pengguna.
   - Setiap unduhan yang selesai (multi-part, satu koneksi, Stream HD, dan CLI) menulis aliran NTFS `:Zone.Identifier` secara eksklusif (`"xb"`, tidak menimpa aliran yang sudah ada) dengan `ZoneId=3` dan `HostUrl`/`ReferrerUrl` yang telah dibersihkan dari query string dan userinfo.
3. **Protokol `justpressdownload://` Khusus `.exe`:**
   - `scripts/register_extension.py` dan pengaturan *Launch on Windows startup* hanya mau mendaftarkan biner `.exe` yang benar-benar ada di disk. Bila diberikan `.bat`/`.cmd` atau biner tidak ditemukan, pendaftaran ditolak keras dan kunci registri `HKCU\Software\Classes\justpressdownload` warisan yang menunjuk ke `.bat`/`.cmd` dicadangkan ke `.reg` lalu dihapus.
   - `parse_protocol_argv(sys.argv)` mewajibkan tepat satu argumen URI (`len(argv) == 2`), panjang `<= 2048`, tanpa spasi mentah/kutip/metakarakter shell, tanpa `%` rusak, otoritas tepat `download`, hanya kunci query `url`/`title`/`referer` tanpa duplikasi, skema target `http`/`https`, serta selalu membuka dialog konfirmasi `DownloadInfoDialog` (`auto_start = False`).
4. **Pembersihan Rahasia Terpusat pada Seluruh Log (`install_global_log_scrubber`):**
   - Pabrik `LogRecord` global dan filter `SecretScrubbingLogFilter` secara otomatis menghapus query string (`?...`), fragment (`#...`), dan kredensial `user:pass@` dari semua URL (termasuk target baris HTTP relatif milik `urllib3.connectionpool`), serta menyensor nilai `X-JPD-Token`, `proofKey`, `ipc_secret`, `Cookie`, `Set-Cookie`, dan `Authorization` sebelum pesan log diformat ke handler mana pun.

---

## 5. Panduan Muat Ulang Ekstensi (`v1.4.0`) Satu per Satu di Chrome, Edge, dan Brave

- **Versi Ekstensi Saat Ini:** **`1.4.0`** (`extension/manifest.json`; kompatibel mundur dengan `minExtensionVersion: 1.3.0`)
- **ID Ekstensi Tetap (Wajib Cocok):** **`kajaphghkilckiohejdgmogjkhamomnb`**
- **Folder Sumber Unpacked (Full Edition dengan Tombol Video Mengambang YouTube):**
  `<repo>\dist\extension-chromium`

> **PENTING — Mengapa Harus *Remove* Lalu *Load unpacked* Satu Kali:**
> Bila profil browser sebelumnya memuat ekstensi *unpacked* lama (sebelum kunci `"key"` ditambahkan ke `manifest.json`), menekan tombol **Reload (`⟳`) saja akan tetap mempertahankan ID acak lama** berbasis hash path folder sehingga ditolak `403` oleh allowlist server IPC. Lakukan **Remove -> Load unpacked** satu kali per browser agar browser mengadopsi ID tetap `kajaphghkilckiohejdgmogjkhamomnb`.

### A. Google Chrome
1. Buka tab baru dan ketik `chrome://extensions` lalu tekan **Enter**.
2. Pastikan sakelar **Developer mode** (*Mode pengembang*) di pojok kanan atas dalam keadaan **Aktif (ON)**.
3. Bila kartu **Just Press Download** versi lama sudah ada dan ID-nya **bukan** `kajaphghkilckiohejdgmogjkhamomnb`, klik **Remove** (*Hapus*) dan konfirmasi. *(Bila ID-nya sudah `kajaphghkilckiohejdgmogjkhamomnb`, cukup klik ikon **Reload `⟳`** pada kartu tersebut dan lompat ke langkah 5).*
4. Klik tombol **Load unpacked** (*Muat yang belum dikemas*) di kiri atas, lalu pilih folder `<repo>\dist\extension-chromium`.
5. Pastikan kartu menampilkan **Just Press Download `1.4.0`** dengan `ID: kajaphghkilckiohejdgmogjkhamomnb`, lalu klik ikon popup ekstensi di toolbar dan pastikan berstatus hijau **Connected to Desktop App**.

### B. Microsoft Edge
1. Buka tab baru dan ketik `edge://extensions` lalu tekan **Enter**.
2. Aktifkan sakelar **Developer mode** (*Mode pengembang*) pada panel kiri (atau kanan atas).
3. Bila **Just Press Download** versi lama sudah terpasang dengan ID selain `kajaphghkilckiohejdgmogjkhamomnb`, klik **Remove** (*Hapus*) dan konfirmasi. *(Bila ID-nya sudah `kajaphghkilckiohejdgmogjkhamomnb`, cukup klik **Reload**).*
4. Klik tombol **Load unpacked** (*Muat yang tidak dikemas*), lalu pilih folder `<repo>\dist\extension-chromium`.
5. Pastikan kartu menampilkan versi **`1.4.0`** dan `ID: kajaphghkilckiohejdgmogjkhamomnb`, lalu buka popup ekstensi untuk memastikan status **Connected to Desktop App**.

### C. Brave Browser
1. Buka tab baru dan ketik `brave://extensions` lalu tekan **Enter**.
2. Aktifkan sakelar **Developer mode** di pojok kanan atas.
3. Bila kartu **Just Press Download** lama memiliki ID selain `kajaphghkilckiohejdgmogjkhamomnb`, klik **Remove** lalu konfirmasi. *(Bila ID-nya sudah `kajaphghkilckiohejdgmogjkhamomnb`, cukup klik ikon **Reload `⟳`**).*
4. Klik **Load unpacked** di kiri atas dan pilih folder `<repo>\dist\extension-chromium`.
5. Pastikan kartu menampilkan versi **`1.4.0`** dan `ID: kajaphghkilckiohejdgmogjkhamomnb`, lalu buka popup ekstensi untuk memastikan status **Connected to Desktop App** dan tombol unduh video mengambang tampil saat membuka halaman tonton YouTube.

---

## 6. Catatan Migrasi Konfigurasi (`%LOCALAPPDATA%\JustPressDownload`)

- Mulai Langkah 0b / S3c, lokasi konfigurasi resmi di Windows berpindah dari `~/.idm_clone` ke `%LOCALAPPDATA%\JustPressDownload` (`settings.json`, `tasks.json`, dan `ipc_secret.key`).
- Saat startup pertama, `SettingsManager` memigrasikan berkas dari `~/.idm_clone` secara non-destruktif (menyalin tanpa menghapus cadangan lama) dan menulis penanda `.migrated_to_localappdata`.
- Untuk mendaftarkan ulang kunci Native Messaging Host dan protokol `justpressdownload://` ke biner `.exe` terbaru kapan saja, jalankan:
  ```powershell
  .\.venv\Scripts\python.exe scripts\register_extension.py
  ```
