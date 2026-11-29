# IDM Clone - Full Desktop App & Browser Extension

A high-performance download manager replicating the architecture of **Internet Download Manager (IDM)**, equipped with a **Desktop GUI**, **Browser Extension (Chrome/Edge/Firefox)**, and a **Multipart Range Acceleration Engine**, developed strictly with **Test-Driven Development (TDD)**.

---

## 🏛 Architecture Mapping (IDM Binaries -> IDM Clone Modules)

Based on the static inspection and binary disassembly of `C:\Program Files (x86)\Internet Download Manager`:

| IDM Shipped Binary / Component | IDM Clone Architecture Module | Responsibility & Features |
|---|---|---|
| `IDMan.exe` (Core Engine) | `idm_core.engine:DownloadEngine` | HTTP Range probing (`Accept-Ranges: bytes`), multi-part segmented downloading, parallel chunks via `ThreadPoolExecutor`, and byte reassembly. |
| `IDMVMPrs.dll` (Video Media Parser) | `idm_media.parser:StreamParser` | Streaming playlist & manifest parsing (HLS `.m3u8` playlists and MPEG-DASH `.mpd` XML). |
| `idmvconv.dll` (Media Muxer) | `idm_media.muxer:StreamMuxer` | Transmuxing, segment concatenation, and combining segmented media into continuous containers (`.ts`, `.mp4`). |
| `IDMMsgHost.exe` & `idmBroker.exe` | `idm_broker.broker:NativeMessageBroker` | Browser integration via WebExtension standard Native Messaging (length-prefixed JSON stdio protocol for Chrome, Edge, and Firefox). |
| IDM Scheduler (`scheduler.chm` & `idmindex.dll`) | `idm_scheduler.queue:DownloadQueue` | Thread-safe task scheduler, priority queue, pause/resume state machine (`QUEUED`, `DOWNLOADING`, `COMPLETED`, `PAUSED`, `FAILED`). |
| `IDMIntegrator64.exe` & manifests | `scripts/register_extension.py` & `manifests/` | Windows Registry integration for Native Messaging host registrations in Chrome, Edge, and Firefox. |
| User Interface & CLI | `idm_clone.cli:main` | Command-line interface with `download`, `stream`, `broker`, and queue control. |

---

## 🚀 Quick Start Guide

### 1. Jalankan Desktop GUI (Mirip IDM)
Cukup klik dua kali berkas:
```text
run_gui.bat
```
Atau via terminal:
```bash
uv run idm-gui
```
Fitur GUI:
- **Toolbar Kontekstual (ID / EN)**:
  - `+ Tambah URL` / `+ Add URL` (`Ctrl+N`) — Tooltip: *"Tambah URL Baru (Ctrl+N)"* / *"Add New URL (Ctrl+N)"*
  - `Jeda` / `Lanjutkan` / `Mulai` / `Coba lagi` (`Pause` / `Resume` / `Start` / `Retry`, pintasan `Space`) — Tooltip kontekstual mencantumkan `(Space)` di kedua bahasa.
  - `Hapus` / `Remove` (`Del`) — Tooltip: *"Hapus Unduhan Terpilih (Del)"* / *"Delete Selected Download (Del)"*
  - `Bersihkan selesai (N)` / `Clear finished (N)` — Tooltip: *"Hapus semua unduhan yang selesai dari daftar"* / *"Remove all finished downloads from the list"*
  - `Mulai semua (N)` / `Start all (N)` — Aktif selama ada tugas berstatus `Queued` (`N > 0`) di seluruh antrean tanpa bergantung pada seleksi baris (`disabled` saat `N = 0`). Seluruh pemicu massal dan otomatis (`Start all (N)`, `Start`/`Resume` pada multi-seleksi `> 1` item, `Start All Queued`, `Resume All` di menu & system tray, impor berkas teks, serta item antrean yang maju otomatis) melewati **Penjadwal Slot Pusat** sesuai setelan **Maks. unduhan bersamaan (mulai massal dan otomatis) / Max simultaneous downloads (batch and automatic starts)** (`1–5`, bawaan `3` di *Settings -> Connection*): slot dipesan secara atomik sebelum *probe*/pekerja dimulai dan dilepas saat selesai, gagal, dijeda (`Paused`), dibatalkan, atau dihapus. Item yang menunggu slot bertooltip *"Menunggu slot kosong"* / *"Waiting for a free slot"*, dan status bar menampilkan *"Memulai K dari N, M menunggu"* / *"Started K of N, M waiting"* yang diperbarui otomatis saat antrean maju. **Aturan aksi eksplisit satu item:** menjalankan `Start`, `Resume`, atau `Retry` secara eksplisit pada **satu** item (maupun *Start download* pada dialog *New download*) selalu langsung dijalankan karena merupakan niat langsung pengguna, dan tetap dihitung sebagai 1 slot terpakai di penjadwal pusat sehingga antrean massal/otomatis menunggu hingga jumlah slot aktif turun di bawah batas. Pada lebar tengah sempit (`< 680 px`, mis. jendela minimum `840x500`), tombol otomatis tampil sebagai ikon kompak sambil mempertahankan tooltip penuh *"Mulai semua unduhan dalam antrean"* / *"Start all queued downloads"*.
  - Tombol Hamburger (`☰`) — Tooltip: *"Klik kiri: buka/tutup bilah sisi, Klik kanan: menu"* / *"Left click: toggle sidebar, Right click: menu"* (`Pause all`, `Resume all`, `Stop all`).
- **Tabel Unduhan**: Nama file, Ukuran, Status (dengan tooltip alasan *resume/restart*), Persentase Progress, Transfer Rate (Speed/s), dan URL.
- **Kategori**: All Downloads, Compressed, Documents, Programs, Video, Music, Pictures, Finished, In Progress, Failed.
- **Add URL & New Download Dialog**: Input URL dengan clipboard auto-detection, opsi *Start* atau *Download later* (`Queued`), browse lokasi simpan, dan koneksi paralel (8/16/24/32 bagian).

### Pintasan Keyboard & Interaksi Tabel (ID / EN)
| Tombol / Aksi | Perilaku pada Tabel Unduhan (ID / EN) |
|---|---|
| `Space` | `Jeda` / `Lanjutkan` / `Mulai` (`Pause` / `Resume` / `Start`) mengikuti aturan toolbar kontekstual, termasuk seleksi campuran |
| `Enter` / Klik dua kali (`Completed`) | Membuka berkas hasil unduhan (*Open File*) |
| `Enter` / Klik dua kali (`Queued`) | Memulai unduhan terpilih (`Mulai` / `Start`) |
| `Enter` / Klik dua kali (`Paused` / `Failed`) | Melanjutkan atau mencoba ulang unduhan (`Lanjutkan` / `Coba lagi` — `Resume` / `Retry`) |
| `Enter` / Klik dua kali (`Downloading`) | Membuka atau menutup panel `Details` (tidak membuka folder tujuan) |
| `Delete` | Menghapus unduhan terpilih dari daftar (`Hapus` / `Remove`) |
| `Ctrl+A` / `Esc` | Memilih semua baris / menghapus seleksi & menutup panel `Details` |
| `Ctrl+N` / `Ctrl+,` | Membuka dialog *Unduhan baru* (*New download*) / *Pengaturan* (*Settings*) |

### 2. Pasang Ekstensi Browser (Chrome / Edge / Firefox)
1. Daftarkan host ke Windows Registry dengan mengklik dua kali:
   ```text
   register_browser.bat
   ```
2. Buka `chrome://extensions/` atau `edge://extensions/`.
3. Aktifkan **Developer mode** di pojok kanan atas.
4. Klik **Load unpacked** dan pilih folder:
   ```text
   F:\Hermes Project\REA\idm_clone\extension
   ```
5. Ekstensi aktif dengan tombol melayang *"Download Video"* dan klik kanan *"Download with IDM Clone"*.

---

## 💻 CLI Usage

### 1. Multi-Part Segmented Download (Parallel HTTP Range Chunks)
```bash
uv run idm-clone download https://example.com/largefile.zip -o myfile.zip -p 8
```
- `-p, --parts`: Number of concurrent connections/threads (default: 4).
- Checks whether remote server supports HTTP Range; automatically falls back to single-stream if not supported.

### 2. Stream Media Download (HLS & MPEG-DASH)
```bash
uv run idm-clone stream https://example.com/live/playlist.m3u8 -o movie.ts
```
- Automatically parses all segments from `.m3u8` or `.mpd` manifests.
- Downloads segments concurrently and concatenates them using `StreamMuxer`.

### 3. Native Messaging Broker Mode (For Browser Extensions)
```bash
uv run idm-clone broker
```
- Runs in stdio mode listening for binary length-prefixed JSON packets from Chrome, Edge, or Firefox.

### 4. Register Browser Integration
```bash
uv run python scripts/register_extension.py
```
- Registers `com.idmclone.host` in Windows Registry (`HKCU\Software\Google\Chrome\NativeMessagingHosts`, `HKCU\Software\Microsoft\Edge\NativeMessagingHosts`, and `HKCU\Software\Mozilla\NativeMessagingHosts`).

---

## 🧪 Test-Driven Development (TDD) Verification

All seams were tested red-to-green:
- `tests/test_download_engine.py`: Unit tests for range probing, multipart chunks, and data integrity against mock HTTP server.
- `tests/test_stream_media.py`: Unit tests for HLS m3u8 and MPEG-DASH manifest parsing and segment concatenation.
- `tests/test_native_broker.py`: Unit tests for 32-bit length prefix encoding/decoding and IPC command dispatching.
- `tests/test_scheduler_queue.py`: Unit tests for priority queueing, task status tracking, and engine integration.
- `tests/test_integration.py`: End-to-end integration test verifying Browser Command -> Queue -> Engine -> Assembly.
- `tests/test_cli.py`: CLI parsing and command execution tests.
- **Verifikasi Klik Nyata Desktop Interaktif (Satu Perintah):**
  ```powershell
  uv run python repro_s3b_real_clicks.py
  ```
  Lihat panduan lengkap (prasyarat, jaminan keamanan `settings.json` asli, cara membaca laporan, dan checklist uji manual 10 langkah) di [`docs/REPRO_S3B_README.md`](docs/REPRO_S3B_README.md).
