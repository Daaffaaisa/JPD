# Contributing to Just Press Download

Thank you for your interest in contributing to **Just Press Download**!

## Development Setup (Windows)

Requirements:
- Windows 10 or Windows 11
- Python 3.14+ (with Tcl/Tk)
- Node.js 20+ (for browser extension tests and `web-ext lint`)
- Optional: `ffmpeg` / `ffprobe` on `PATH` for Stream HD muxing tests

Install dependencies into a local virtual environment:
```powershell
uv sync
# or:
python -m venv .venv
.venv\Scripts\pip install -e .
```

Run the desktop app from source:
```powershell
.venv\Scripts\python.exe main_app.py
```

Build the 4 multi-browser extension packages (`dist/extension-*`):
```powershell
.venv\Scripts\python.exe scripts\build_extensions.py
npx --yes web-ext lint --source-dir dist\extension-firefox
npx --yes web-ext lint --source-dir dist\extension-store-firefox
```

## Running Tests & Pytest Markers

Run the CI-safe test suite (excludes interactive foreground focus, load-sensitive wall-clock timing, and local-machine installation tests):
```powershell
.venv\Scripts\python.exe -m pytest tests -m "not desktop_focus and not timing and not local_only"
```

Run the full local suite (requires an unlocked interactive Windows desktop, prebuilt executables, registered HKCU host keys, and installed browsers):
```powershell
.venv\Scripts\python.exe -m pytest tests
```

### Marker Policy
- `@pytest.mark.desktop_focus`: Win32 `SC_SIZE` / `SetWinEventHook` tests that enter native OS modal drag loops and depend on active foreground desktop focus. Excluded in headless CI; run locally before merging UI shell changes.
- `@pytest.mark.timing`: Wall-clock animation/settle latency tests sensitive to shared CI runner jitter. Excluded in headless CI; run locally on an idle desktop.
- `@pytest.mark.local_only`: Tests that inspect live HKCU installation keys, prebuilt local `.exe` artifacts, deep git history (`ff1aa6b` pixel parity), or locally installed browsers/Playwright. Excluded in CI; run locally before release.
- `@pytest.mark.unit_stub`: Isolated unit test using stubs/mocks.

### Real-App E2E Rule
Any behavior change to Settings, download lifecycle, security guards, or browser IPC **must** be verified by a real-app E2E test (`JPDApp`, real `LocalDownloadServer` on an OS-assigned ephemeral port, or real browser / Node VM harness). Do not rely solely on `unit_stub` tests, and never hardcode port `19900` inside tests.

## Pull Request Checklist
- Write a failing test (RED) before implementing a fix or feature (GREEN).
- Keep extension `security.py` rules single-source (run `scripts/build_extensions.py` and verify `web-ext lint` reports `0 errors, 0 warnings`).
- Never weaken existing test assertions without explicit explanation in the PR description.
- Never commit secrets, personal paths, private screenshots, or third-party proprietary assets.
