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
- **Fix (`3dc4d13`):** In `IDMGUIApp._on_root_configure` (`src/idm_gui/app.py`), `zoomed <-> normal` window-state transitions now use a `40 ms` settle timer (interactive edge-dragging keeps `125 ms`).
- **Post-Kelompok 3 Verification (`3dc4d13`, 3x consecutive full suite including `desktop_focus`):**
  - Run 1: `279 passed, 1 xfailed` — `311.22s`
  - Run 2: `279 passed, 1 xfailed` — `309.93s`
  - Run 3: `279 passed, 1 xfailed` — `310.75s`

## Protocol If Flakiness Recurs
If any timing-sensitive or desktop-focus test fails intermittently in future runs:
1. Capture the exact run number, command, failing test name, assertion values, and timestamp.
2. Record machine load / active foreground window state (Win32 `SC_SIZE` / `SetWinEventHook` tests are marked `@pytest.mark.desktop_focus`).
3. Re-check `-m desktop_focus` vs `-m "not desktop_focus"` before modifying thresholds.
