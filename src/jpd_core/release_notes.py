"""Structured bilingual release notes & support contact constants for Just Press Download."""

from __future__ import annotations

from typing import Any

SUPPORT_GITHUB_ISSUES_URL = "https://github.com/Daaffaaisa/JPD/issues/new/choose"
SUPPORT_DISCORD_PM_URL = "https://discord.com/users/394395732842512384"
SUPPORT_EMAIL = "daffakurama1@gmail.com"
RELEASES_TAG_BASE_URL = "https://github.com/Daaffaaisa/JPD/releases/tag/v"

RELEASE_NOTES: dict[str, dict[str, Any]] = {
    "1.0.2": {
        "title": {
            "id": "Apa yang Baru di v1.0.2",
            "en": "What's New in v1.0.2",
        },
        "subtitle": {
            "id": "Pembaruan otomatis kini terus aktif berkala saat aplikasi standby di baki sistem (tray) dengan indikator progres yang jelas.",
            "en": "Auto-updates now run periodically even while minimized to the system tray, complete with a subtle status bar progress indicator.",
        },
        "highlights": {
            "id": [
                (
                    "Auto-Update Berkala di System Tray (Hemat CPU & RAM)",
                    "Selain mengecek 8 detik setelah dibuka, JPD kini otomatis memeriksa pembaruan GitHub tiap 30 menit saat standby di tray memakai HTTP ETag (304 Not Modified), sehingga nol beban saat idle.",
                ),
                (
                    "Cek Ringan Saat Dibuka dari Tray",
                    "Membuka kembali JPD dari ikon baki sistem setelah jeda minimal 15 menit akan memicu pemeriksaan pembaruan cepat di latar belakang tanpa mengganggu aktivitasmu.",
                ),
                (
                    "Indikator Pembaruan di Status Bar Bawah",
                    "Status kecil di bilah bawah kini menampilkan progres unduh pembaruan, status menunggu jika masih ada unduhan aktif, hingga status pemasangan otomatis.",
                ),
                (
                    "Perbaikan Tata Letak 150% DPI & Konsistensi Bahasa",
                    "Label pengaturan notifikasi kini rapi tanpa terpotong di skala layar 150% DPI, dan istilah Bahasa Indonesia di seluruh bantuan '?' diseragamkan.",
                ),
            ],
            "en": [
                (
                    "Periodic System Tray Auto-Updates (Zero Idle Overhead)",
                    "In addition to checking 8 seconds after launch, JPD now periodically checks GitHub every 30 minutes while parked in the system tray using HTTP ETag (304 Not Modified).",
                ),
                (
                    "Smart Re-Check on Tray Restore",
                    "Restoring JPD from the system tray after at least 15 minutes since the last check automatically runs a lightweight background update check.",
                ),
                (
                    "Subtle Status Bar Update Indicator",
                    "Shows live background update download progress, waiting state when active downloads are running, and installing state right in the bottom status bar.",
                ),
                (
                    "150% DPI Polish & Terminology Consistency",
                    "Fixed notification label width clipping at 150% DPI and standardized Indonesian help terminology across all Settings tooltips.",
                ),
            ],
        },
    },
    "1.0.1": {
        "title": {
            "id": "Apa yang Baru di v1.0.1",
            "en": "What's New in v1.0.1",
        },
        "subtitle": {
            "id": "Pembaruan ini membuat pemasangan ekstensi, pengaturan teknis, dan pelaporan masalah jauh lebih mudah dipahami.",
            "en": "This update makes extension setup, technical settings, and bug reporting much easier to understand.",
        },
        "highlights": {
            "id": [
                (
                    "Panduan Ekstensi Visual Step-by-Step",
                    "Dilengkapi ilustrasi langkah demi langkah untuk Chrome/Edge/Brave/Opera dan Firefox, plus muncul otomatis saat instalasi baru dengan opsi 'Jangan tampilkan lagi'.",
                ),
                (
                    "Bantuan '?' Bahasa Sehari-hari di Settings",
                    "Arahkan kursor ke ikon '?' di samping setiap pengaturan teknis untuk melihat penjelasan singkat yang mudah dipahami siapa saja.",
                ),
                (
                    "Tombol Feedback & Lapor Bug (Hybrid)",
                    "Laporkan bug atau kirim saran langsung lewat GitHub Issues, Discord PM, atau Email, lengkap dengan tombol 'Salin info sistem' sekali klik.",
                ),
                (
                    "Popup 'Apa yang Baru' Setelah Update",
                    "Setelah aplikasi berhasil diperbarui, ringkasan fitur & perbaikan terbaru otomatis tampil sekali dan bisa dibuka ulang kapan saja di Settings.",
                ),
            ],
            "en": [
                (
                    "Visual Step-by-Step Extension Guide",
                    "Includes clear step-by-step illustrations for Chrome/Edge/Brave/Opera and Firefox, automatically shown on fresh install with a 'Don't show again' option.",
                ),
                (
                    "Plain-Language '?' Help Tooltips in Settings",
                    "Hover over the '?' icon next to any technical setting to see a friendly, jargon-free explanation.",
                ),
                (
                    "Hybrid Feedback & Bug Report Dialog",
                    "Send feedback or report bugs via GitHub Issues, Discord PM, or Email, complete with a 1-click 'Copy system info' helper.",
                ),
                (
                    "Post-Update 'What's New' Popup",
                    "Automatically shows a summary of new features and fixes right after an update, and can be reopened anytime from Settings.",
                ),
            ],
        },
    },
    "1.0.0": {
        "title": {
            "id": "Just Press Download v1.0.0",
            "en": "Just Press Download v1.0.0",
        },
        "subtitle": {
            "id": "Rilis publik pertama untuk Windows dengan UI Liquid Glass High-DPI, installer per-user, dan auto-updater.",
            "en": "First public Windows release featuring High-DPI Liquid Glass UI, per-user installer, and built-in auto-updater.",
        },
        "highlights": {
            "id": [
                (
                    "Unduhan Multi-Koneksi & Video HD",
                    "Mendukung unduhan paralel cepat, jeda/lanjut, serta unduhan video HD dengan deteksi/unduh FFmpeg otomatis.",
                ),
                (
                    "Tampilan Tajam di 1080p, 2K, & 4K",
                    "Skala DPI native PerMonitorV2 dan penggunaan memori idle yang ringan.",
                ),
                (
                    "Installer & Uninstaller 2 Mode",
                    "Instalasi tanpa hak Administrator dan opsi hapus aplikasi saja atau hapus bersih menyeluruh.",
                ),
            ],
            "en": [
                (
                    "Multi-Connection & HD Video Downloads",
                    "Fast parallel range downloads with pause/resume and HD stream support with smart FFmpeg detection/download.",
                ),
                (
                    "Sharp High-DPI Liquid Glass UI",
                    "Native PerMonitorV2 scaling for 1080p, 2K, and 4K displays with low idle memory footprint.",
                ),
                (
                    "Per-User Installer & 2-Mode Uninstaller",
                    "No Administrator rights required, plus App-Only vs Complete Clean Uninstall options.",
                ),
            ],
        },
    },
}


def get_whats_new_content(version: str, lang: str = "en") -> dict[str, Any]:
    """Returns localized title, subtitle, highlights list, and GitHub release URL for `version`."""
    norm_ver = str(version or "1.0.2").strip().lstrip("vV") or "1.0.2"
    loc = "id" if str(lang or "").lower().startswith("id") else "en"
    entry = RELEASE_NOTES.get(norm_ver)
    if entry is None:
        latest_key = next(iter(RELEASE_NOTES))
        entry = RELEASE_NOTES[latest_key]
    title = entry["title"].get(loc, entry["title"]["en"])
    if norm_ver not in RELEASE_NOTES:
        title = f"Apa yang Baru di v{norm_ver}" if loc == "id" else f"What's New in v{norm_ver}"
    return {
        "version": norm_ver,
        "title": title,
        "subtitle": entry["subtitle"].get(loc, entry["subtitle"]["en"]),
        "highlights": list(entry["highlights"].get(loc, entry["highlights"]["en"])),
        "release_url": f"{RELEASES_TAG_BASE_URL}{norm_ver}",
    }
