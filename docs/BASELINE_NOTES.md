# Test Baseline & Stabilization Notes

## Pre-S2b Baseline (`7b970be`, isolated git worktree)
Ran 3 full pytest passes in an isolated detached worktree (`Just Press Download.exe` is gitignored/untracked so absent there):
- Run 1: `208 passed, 1 failed` (`test_standalone_executable_exists` only; **0** GUI/timing failures) — `146.03s`
- Run 2: `208 passed, 1 failed` (`test_standalone_executable_exists` only; **0** GUI/timing failures) — `137.86s`
- Run 3: `208 passed, 1 failed` (`test_standalone_executable_exists` only; **0** GUI/timing failures) — `137.73s`

## Pre-Fix `HEAD` Baseline (`5ab7fcf`, after S2b + Step 5)
Ran 3 full pytest passes on unmodified `5ab7fcf`:
- Run 1: `225 passed, 0 failed` — `171.74s`
- Run 2: `225 passed, 0 failed` — `170.26s`
- Run 3: `225 passed, 0 failed` — `174.69s`

**Reproducibility Assessment:**
The earlier intermittent timing/pixel flakes seen on `859d15d` (`test_real_modal_drag_settled_matches_fresh_render_pixel_diff`, `test_long_modal_drag_5s_live_download_and_selection_changes`, `test_details_animations_slide_delay_crossfade_stress_and_reduced_motion`) **did NOT reproduce** across the 3 pre-fix `HEAD` (`5ab7fcf`) runs. Consequently, the suspected cause (accumulated Tk/timer leaks from E2E tests) remains **unproven** as the trigger for those specific historical flakes, although genuine lifecycle leaks (`LocalDownloadServer.thread`, uncancelled widget timers, cross-root `AmbientMeshEngine` photo caches) and a real off-thread `PIL.ImageTk.PhotoImage.__del__` Tcl deadlock in worker threads were directly observed and fixed in `57f79b4`.

## Post-Fix Baseline (`57f79b4`)
- Run 1: `226 passed, 0 failed` — `206.40s`
- Run 2: `226 passed, 0 failed` — `205.84s`
- Run 3: `226 passed, 0 failed` — `206.54s`

## Pre-Kelompok 3 Full Suite Including `desktop_focus` (`369bed4`) & DWM `after_max_restore` Fix (`3dc4d13`)
Ran 3 consecutive full pytest passes **without** `-m "not desktop_focus"` on `369bed4`:
- Run 1: `274 passed, 1 xfailed` — `359.74s` (all 3 `desktop_focus` Win32 modal drag tests passed)
- Run 2: `274 passed, 1 xfailed` — `351.75s` (all 3 `desktop_focus` Win32 modal drag tests passed)
- Run 3: `273 passed, 1 failed, 1 xfailed` — `354.54s` (all 3 `desktop_focus` tests passed; 1 failure in `test_real_clicks_hamburger_and_all_main_controls[after_max_restore]`: `assert not app._resize_overlay.active`)

**Root Cause & Fix (`after_max_restore`):**
- **Cause:** On Windows DWM, transitioning a window from `zoomed` back to `normal` emits a trailing `<Configure>` event near the end of the `350 ms` test pump window. With the standard `125 ms` interactive drag settle delay, `_resize_settle_id` had not fired yet when `assert not app._resize_overlay.active` ran.
- **Fix (`3dc4d13`):** In `JPDApp._on_root_configure` (`src/jpd_gui/app.py`), `zoomed <-> normal` window-state transitions now use a `40 ms` settle timer (interactive edge-dragging keeps `125 ms`).
- **Post-Kelompok 3 Verification (`3dc4d13`, 3x consecutive full suite including `desktop_focus`):**
  - Run 1: `279 passed, 1 xfailed` — `311.22s`
  - Run 2: `279 passed, 1 xfailed` — `309.93s`
  - Run 3: `279 passed, 1 xfailed` — `310.75s`

## Post-Kelompok 4–5 Stabilization & Suite Verification
During pre-commit full-suite verification after Kelompok 4 (`c9eac98`), several root-cause issues were diagnosed, proven, and fixed:
1. **Off-thread `tkfont.Font.__del__` / `PIL.ImageTk.BitmapImage.__del__` Tcl Panic (`0x80000003` / `0xC0000005` at test #281) & `Tcl_Interp` Retention:**
   - **Cause:** `install_threadsafe_tk_gc()` in `src/jpd_gui/theme.py` wrapped `tk.Image.__del__`, `tk.Variable.__del__`, and `PIL.ImageTk.PhotoImage.__del__`, but missed `tkfont.Font.__del__` and `PIL.ImageTk.BitmapImage.__del__`. When background threads (`LocalDownloadServer.serve_forever`, `pystray`, or download workers) triggered Python cyclic GC after modal dialogs (`OptionsDialog` / `AddUrlDialog`) closed, `tkfont.Font.__del__` invoked `self._tk.call("font", "delete", ...)` off the main thread concurrently with `Canvas.itemconfigure`. Additionally, `StringVar.trace_add` callbacks and uncancelled `after` timers on `root.tk` prevented destroyed `JPDApp` / `tk.Tk` instances from being garbage-collected across the 284-test session.
   - **Fix:** Wrapped `tkfont.Font.__del__` and `PIL.ImageTk.BitmapImage.__del__` in `install_threadsafe_tk_gc()`, and wrapped `self.root.destroy` in `JPDApp.__init__` to cancel remaining `after` timers and delete numeric Python command bindings on `root.tk` after teardown (`weakref(app)() is None` and `weakref(root)() is None` verified immediately after destroy).
2. **Worker Callback Enqueue Ordering (`_enqueue_main_callback` before `_release_active_worker`):**
   - **Cause:** Releasing `active_threads[task_id]` before appending `_finish_failed_http` / `_finish_paused_http` to `_main_cb_queue` opened a race window when `self.root.after(0, ...)` waited in `_tkinter`'s `WaitForMainloop` (`1.0s` when `mainloop()` is not active), allowing callers polling `task.status == FAILED and tid not in active_threads` to observe completion before `_resume_notice_full_text` was queued.
   - **Fix:** Split `_post_to_main` into non-blocking `O(1)` `_enqueue_main_callback` (executed *before* `_release_active_worker()`) + `_wake_main_callbacks()` (executed *after* `_release_active_worker()`).
3. **Loopback `TCP RST` Buffer Purge in `test_k4_item11` & Temp Path Glyph Width in `test_stage_f1_new_download_dialog`:**
   - On Windows loopback (`127.0.0.1`), sending `SO_LINGER(1, 0)` (`TCP RST`) immediately after `wfile.write` purges unread bytes in the client socket's `SO_RCVBUF` before `iter_content` reads the first chunk (`bytes_downloaded == 0`); pacing `MidDropHandler` and dropping at `min(drop_limit, len(view) // 2)` makes partial mid-stream failure deterministic across retries.
   - **New download (`DownloadInfoDialog`) Fixed Width & Long Folder Path (`TAMBAHAN 3`):** Reverted the `"dl"` -> `"d"` fixture change in `tests/test_stage_f1_new_download_dialog.py`, locked `DownloadInfoDialog` horizontal geometry strictly to `scale_px(568, scale=s)` (`dialogs.py` & `GlassCheckBox._fit_suffix` in `dialog_widgets.py`) so window width never depends on path length, and added `test_f1a_long_folder_path_middle_ellipsis_tooltip_and_fixed_window_width` testing 200+ character deeply nested folder names with wide glyphs (`W`/`M`) across EN/ID and 100%/125% DPI (middle ellipsis + full-path tooltip). Note: in `test_f1a_rest_state_pixel_parity_with_reference_commit`, `ref` loads historical commit `ff1aa6b:src/jpd_gui/dialogs.py` via `git show`; `HEAD` (`cur`) is always strictly `568 px`, whereas `ff1aa6b` predated `_fit_suffix` bounding and could widen by 1–3 px if `TemporaryDirectory()` randomly generated many wide `W`/`M` characters.
4. **Full Suite Runs (Unlocked Desktop vs Windows Lock Screen):**
   - **Unlocked desktop (`GetForegroundWindow() != 0`, `GetCursorPos() != 0` — full 284-test suite WITHOUT `-m` filter, including all 4 `desktop_focus` Win32 `SC_SIZE` tests):**
     - `task-11936` Run 1: `283 passed, 1 xfailed` — `323.01s`
     - `task-11980` Run 1: `283 passed, 1 xfailed` — `336.65s`
     - `task-11980` Run 2: `283 passed, 1 xfailed` — `377.81s`
     - *(Note: `after(16, _step)` added temporarily during K5 was reverted back to `after(0, _step)` in Pra-S3c per TAMBAHAN 2, recording `_details_slide_t0` so production animation starts immediately without artificial 16 ms delay.)*
   - **Locked Windows screen (`GetForegroundWindow() == 0`, `GetCursorPos() == 0` after ~22:50 WIB, which blocks Win32 `WM_SYSCOMMAND` `SC_SIZE` input-desktop access on the 4 `@pytest.mark.desktop_focus` tests — 3x consecutive `-m "not desktop_focus"` on K5):**
     - Run 1: `279 passed, 4 deselected, 1 xfailed` — `368.26s` (`exit=0`)
     - Run 2: `279 passed, 4 deselected, 1 xfailed` — `365.58s` (`exit=0`)
     - Run 3: `279 passed, 4 deselected, 1 xfailed` — `365.68s` (`exit=0`)

## Pre-S3c Final Verification (Central Slot Scheduler + `TAMBAHAN 1–3`)
- **Proven Server-Side Root Causes of Prioritas 0 (`6625969` -> `9c2a7dd`) & User Manual Retest:**
  - Server-side measurements (`SlowRealNetHandler`) proved two concrete causes on pre-fix code (`6625969`): (1) multi-selection `Start`/`Resume` (`start_selected` / `resume_selected`) bypassed concurrency checks completely (`peak_body_files = 7` on 7 selected items), and (2) starting batch downloads while initial `HEAD` probes were in flight (`start_download` / `import_from_text_file` + `Start all`) observed `DOWNLOADING == 0` during slow probes and launched past the cap (`peak_concurrent_files = 6`).
  - Manual retest in the real desktop app passed all scenarios (`Start all (7)`, `Ctrl+A` then `Start`, `Resume all` from tray, automatic queue advance on completion, `"Max simultaneous downloads" = 1`, and `Connection` tab UI).
- Additional production fixes verified during full-suite stabilization:
- Removed duplicate second `_force_win32_repaint()` in `_WindowResizeOverlay.finish` (`src/jpd_gui/app.py`), cutting post-drag Win32 synchronous `RedrawWindow` time in half (`settle_ms < 250 ms`).
- Changed `yt-dlp` `concurrent_fragment_downloads` from `4` to `1` (`src/jpd_gui/app.py`) after full-suite Run 2 caught `FragmentFD`'s multi-thread `frag_progress_hook` overwriting `ctx['fragment_index']` in `.ytdl` ahead of appended `.part` fragments during HLS Pause + Resume (which silently dropped 2 unappended HLS segments on resume).
- Made worker slot release (`_free_my_slot`) atomic with terminal `TaskStatus` transitions (`COMPLETED` / `FAILED` / `PAUSED`) under `_task_ctrl_lock`.
- **3x Consecutive Full Pytest Suite WITHOUT `-m` Filter (`WTS SessionFlags == 1`, all 289 tests including all 4 `desktop_focus` Win32 modal drag tests):**
  - Run 1: `288 passed, 1 xfailed` — `356.38s` (`exit=0`)
  - Run 2: `288 passed, 1 xfailed` — `358.29s` (`exit=0`)
  - Run 3: `288 passed, 1 xfailed` — `358.98s` (`exit=0`)

## Protocol If Flakiness Recurs & CI Marker Policy (`desktop_focus`, `timing`, `local_only`)
- **Marker `@pytest.mark.timing` (`pyproject.toml`):** Tes berbasis jam dinding ketat (*wall-clock*) — misalnya sampel animasi `< 75 ms` pada `test_details_animations_slide_delay_crossfade_stress_and_reduced_motion`, watchdog `300 ms` pada `test_native_sizemove_hook_and_300ms_watchdog`, dan batas *settle* `< 250 ms` pada `test_long_modal_drag_5s_live_download_and_selection_changes` — ditandai `@pytest.mark.timing` tanpa melonggarkan asersi perilakunya.
- **Marker `@pytest.mark.local_only` (`pyproject.toml`):** Tes yang bergantung pada lingkungan mesin lokal — biner `.exe` hasil build lokal (`test_standalone_executable_exists`), kunci HKCU nyata (`test_hkcu_registry_entries_point_to_existing_canonical_binaries`, `test_brave_browser_native_messaging_registration`), riwayat git dalam `ff1aa6b` (`test_f1a_rest_state_pixel_parity_with_reference_commit`, yang juga otomatis `pytest.skip` pada klon dangkal), atau browser/Playwright lokal (`test_s3c2_attack1_*`, `test_s3d_dist_chromium_loads_in_real_installed_edge_with_fixed_id`, `test_s3d_real_browser_positive_download_flow_chromium_and_edge`).
- **Strategi CI vs Lokal:** GitHub Actions (`windows-latest`) menjalankan `pytest tests -m "not desktop_focus and not timing and not local_only"` (seluruh logika inti, keamanan, IPC, UI non-modal, ekstensi Node VM, dan pemindaian ekspor publik), sedangkan verifikasi rilis lokal menjalankan seluruh suite penuh tanpa filter `-m` pada desktop Windows interaktif.

If any timing-sensitive or desktop-focus test fails intermittently in future runs:
1. Capture the exact run number, command, failing test name, assertion values, and timestamp.
2. Record machine load / active foreground window state (Win32 `SC_SIZE` / `SetWinEventHook` tests are marked `@pytest.mark.desktop_focus`; strict wall-clock frame/settle tests are marked `@pytest.mark.timing`).
3. Re-check `-m desktop_focus` / `-m timing` vs `-m "not desktop_focus and not timing"` before modifying thresholds.

## Observed Intermittent `desktop_focus` Failure — `(c4)` Run 3 (`2026-12-06`)
- **Test:** `tests/test_resize_performance_contract.py::test_real_modal_drag_settled_matches_fresh_render_pixel_diff` (`@pytest.mark.desktop_focus`).
- **Context:** Observed once on Run 3 of the 3× full-suite pass prior to commit `89efdcb` (Runs 1 and 2 passed `394/394`).
- **Environment:** Windows 11 1920×1080 interactive desktop (DPI 100%, Python 3.14.7, pytest 9.1.1).
- **Failure symptom:** `[zigzag_end] Pixels outside panels differ after settle` at `x = 1892..1901, y = 0` (`11884` pixels), consistent with an interactive desktop focus shift / Aero Snap window maximize occurring during Win32 `WM_SYSCOMMAND(SC_SIZE_BR)` synthetic drag injection.
- **Re-check:** Passed immediately on standalone re-run (`5.89s`) and passed `394/394` on the clean full-suite Run 3 (`550.17s`), as well as `396/396` on commit `95dc6d7`. No threshold was weakened.
