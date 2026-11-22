# Baseline Test Notes (`feature/redesign-final-main-ui` from commit `75f37cc`)

Baseline observed BEFORE Stage A code edits (`.\.venv\Scripts\python.exe -m pytest tests`):

## 1. Existing Failures on Baseline (3 tests)
1. `tests/test_main_window_ui.py::test_main_window_toolbar_responsive_overflow` (line 62)
   - Fails `assert not is_packed` (`btn_overflow.pack_info()` remains packed at `width=850`).
   - Category: **Gagal lama (pre-existing)** — deprecated toolbar behavior before Stage B redesign replaces toolbar.
2. `tests/test_main_window_ui.py::test_main_window_table_modern_layout_and_tags` (line 197)
   - Fails `assert '🎬' in row_vals[0]` (`row_vals[0]` is `"video.mp4"` without leading emoji).
   - Category: **Gagal lama (pre-existing)** — contract updates further in Stage C.
3. `tests/test_language_switch_comprehensive.py::test_main_window_full_language_switching` (line 121)
   - Fails `assert "Clear" in app.overflow_menu.entrycget(1, "label")` (observed label `'⏸ ⏸ Pause Download'`).
   - Verified on baseline commit `75f37cc` (`1 failed, 4 deselected in 0.94s`) via isolated worktree — confirmed **pre-existing baseline failure**, not a Stage A regression.
   - Category: **Gagal lama (pre-existing)** — overflow menu contract replaced in Stage B.

## 2. Hanging Tests on Baseline (2 tests — now guarded with `@pytest.mark.timeout(...)` in `tests/conftest.py`)
1. `tests/test_gui.py::test_gui_app_initialization`
   - Timeout added: `@pytest.mark.timeout(8)`.
   - Root cause: **Terbukti disebabkan oleh setup mock pada tes** (ditambah guard HWND di kode): tes sebelumnya mem-patch `tkinter.Tk` lalu mengoper `mock_root = MagicMock()` ke `IDMGUIApp(mock_root)` tanpa stub `winfo_id() -> int`, sehingga `ctypes.windll.user32.GetDpiForWindow(mock_obj)` terjebak lalu `tk.StringVar(self)` berputar selamanya pada rantai `.master` `MagicMock`.
   - Status: **Diperbaiki di pembersihan Tahap A** — `test_gui_app_initialization` memakai instance `tk.Tk()` tersembunyi (`root.withdraw()`) + spy `root.after` dengan teardown bersih.
2. `tests/test_part_progress_streaming.py::test_engine_invokes_part_progress_callback`
   - Timeout added: `@pytest.mark.timeout(10)`.
   - Root cause: **Interaksi antar-tes / Tkinter GC lintas thread (bukan infinite loop di `DownloadEngine`)**. Tes ini lulus dalam ~2.1s saat dijalankan tersendiri, namun hang saat dijalankan setelah tes GUI Tkinter (`test_memory_optimization.py`, `test_options_dialog.py`) karena objek `tk.Variable`/`tk.Image` yatim dari tes sebelumnya dikoleksi GC di dalam thread worker `ThreadPoolExecutor`, memicu `tkinter.Variable.__del__` memanggil `self._tk.call(...)` dari thread non-Tcl dan menyebabkan deadlock pada interpreter lock `_tkinter` C (terlihat pula sebagai `PytestUnraisableExceptionWarning` pada `test_advanced_features.py::test_engine_granular_per_thread_progress_callback`). `gc.collect()` di akhir fixture teardown main thread di `tests/conftest.py` mencegah deadlock GC lintas-thread ini.

## 3. Collection Error on Bare `pytest` (1 script)
- Running `.\.venv\Scripts\python.exe -m pytest` without path argument scans `scripts/` and executes `scripts/test_modals.py` top-level code (`add_url_top.grab_set()` -> `_tkinter.TclError: grab failed: another application has grab`).
- Standard verification command: `.\.venv\Scripts\python.exe -m pytest tests`.
