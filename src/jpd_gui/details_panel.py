"""Liquid Glass Details Panel (Stage E) + single-source overlay renderer."""

from __future__ import annotations

import math
import os
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Callable, Optional

from jpd_gui.glass_table import _ICON_PREFIX_RE, _STATUS_PREFIX_RE, extract_ext_label
from jpd_gui.i18n import tr
from jpd_gui.layout_metrics import (
    DETAILS_CENTER_MIN_W,
    DETAILS_DOCK_MIN_WIN_W,
    DETAILS_PANEL_WIDTH,
    scale_dim,
)
from jpd_gui.theme import (
    FONT_CODE,
    FONT_DISPLAY,
    FONT_FAMILY,
    GLASS_BORDER_RGBA,
    GLASS_FILL_RGBA,
    RADIUS_BTN,
    RADIUS_PANEL,
    RADIUS_SM,
    RADIUS_TILE,
    THEME,
    Tooltip,
    get_hd_icon_image,
    get_widget_root_coords,
    get_window_dpi,
    interpolate_color,
    is_opaque_mode,
    render_button_rgba,
    round_rectangle_points,
)
from jpd_scheduler.queue import TaskStatus

_TILE_PIL_CACHE: dict[tuple[str, int, Optional[int]], Any] = {}
_BTN_PIL_CACHE: dict[tuple[Any, ...], Any] = {}
_PIL_FONT_CACHE: dict[tuple[str, int, str, int], Any] = {}
_PIL_FONT_KEY_BY_ID: dict[int, tuple[str, int, str, int]] = {}
_FONT_MEASURE_CACHE: dict[tuple[Any, str], int] = {}
_WRAP_CACHE: dict[tuple[str, int, Any, int], tuple[str, ...]] = {}


def _hex_rgba(hx: str, a: int = 255) -> tuple[int, int, int, int]:
    c = hx.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), max(0, min(255, int(a))))


def _get_pil_font(family: str, pt: int, weight: str = "normal", dpi: int = 96) -> Any:
    from PIL import ImageFont

    key = (family, int(pt), weight, int(dpi))
    f = _PIL_FONT_CACHE.get(key)
    if f is not None:
        return f
    px_sz = max(9, int(round(pt * max(72, dpi) / 72.0)))
    if "Consolas" in family or "Courier" in family or "mono" in family.lower():
        ttf = "consolab.ttf" if weight == "bold" else "consola.ttf"
    elif weight == "bold":
        ttf = "segoeuib.ttf"
    else:
        ttf = "segoeui.ttf"
    try:
        f = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", ttf), px_sz)
    except Exception:
        f = ImageFont.load_default()
    if len(_PIL_FONT_CACHE) > 64:
        _PIL_FONT_CACHE.clear()
        _PIL_FONT_KEY_BY_ID.clear()
    _PIL_FONT_CACHE[key] = f
    _PIL_FONT_KEY_BY_ID[id(f)] = key
    return f


class _PilFontMeas:
    """Adapter exposing .measure(str) -> int for PIL ImageFont inside wrap_lines_to_width."""

    def __init__(self, pil_font: Any):
        self._f = pil_font
        self._det_cache_key = ("pil", _PIL_FONT_KEY_BY_ID.get(id(pil_font), (getattr(pil_font, "path", id(pil_font)), getattr(pil_font, "size", 0))))

    def measure(self, s: str) -> int:
        try:
            return int(round(self._f.getlength(s)))
        except Exception:
            return len(s) * 7


def warm_details_fonts(dpi: int = 96):
    """Pre-warm PIL fonts at startup so first Details bitmap render avoids cold TTF disk reads."""
    for fam, pt, wt in (
        (FONT_DISPLAY, 7, "bold"),
        (FONT_DISPLAY, 9, "normal"),
        (FONT_DISPLAY, 9, "bold"),
        (FONT_DISPLAY, 10, "bold"),
        (FONT_DISPLAY, 11, "bold"),
        (FONT_FAMILY, 9, "normal"),
        (FONT_CODE[0], FONT_CODE[1], "normal"),
    ):
        _get_pil_font(fam, pt, wt, dpi)


def _format_bytes_compact(num_bytes: int) -> str:
    n = max(0, int(num_bytes))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{n / (1024 * 1024 * 1024):.2f} GB"


def _format_eta_compact(rem_bytes: int, speed_bps: float) -> str:
    if speed_bps <= 0.0 or rem_bytes <= 0:
        return "—"
    secs = max(1, int(rem_bytes / speed_bps))
    if secs < 60:
        inner = tr("eta_sec", v=secs)
    elif secs < 3600:
        inner = tr("eta_min", v=max(1, secs // 60))
    else:
        hrs = secs // 3600
        mins = (secs % 3600) // 60
        inner = f"{tr('eta_hr', v=hrs)} {tr('eta_min', v=mins)}" if mins else tr("eta_hr", v=hrs)
    return f"~{inner}"


def _format_save_to_short(folder_path: str) -> str:
    norm = os.path.normpath(folder_path).replace("\\", "/").strip("/")
    parts = [p for p in norm.split("/") if p and not p.endswith(":")]
    if len(parts) >= 2:
        return f"{parts[-2]}/{parts[-1]}"
    if parts:
        return parts[-1]
    return folder_path or "Downloads"


def get_large_ext_tile_pil(ext_label: str, size: int = 52, badge_count: Optional[int] = None) -> Any:
    """Generates and caches a crisp 4x-SSAA extension or multi-select tile PIL RGBA image."""
    from PIL import Image, ImageDraw, ImageFont

    label = (ext_label or "FILE").upper()[:4]
    key = (label, size, badge_count)
    cached = _TILE_PIL_CACHE.get(key)
    if cached is not None:
        return cached

    scale = 4
    s = size * scale
    rad = max(6, round(12 * (size / 44.0))) * scale
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    if badge_count is not None:
        d.rounded_rectangle(
            [0, 0, s - 1, s - 1],
            radius=rad,
            fill=(86, 204, 242, 34),
            outline=(86, 204, 242, 92),
            width=scale,
        )
        disp = str(badge_count) if badge_count <= 999 else "999+"
        px_sz = (20 if len(disp) <= 2 else 16) * scale
        txt_col = (86, 204, 242, 255)
    else:
        d.rounded_rectangle(
            [0, 0, s - 1, s - 1],
            radius=rad,
            fill=(255, 255, 255, 18),
            outline=(255, 255, 255, 26),
            width=scale,
        )
        disp = label
        px_sz = round((13 if len(disp) <= 3 else 11) * (size / 44.0)) * scale
        txt_col = (186, 196, 212, 255)

    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    font_obj = None
    for fname in ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf"):
        fp = os.path.join(win_fonts, fname)
        if os.path.exists(fp):
            try:
                font_obj = ImageFont.truetype(fp, px_sz)
                break
            except Exception:
                pass
    if font_obj is None:
        font_obj = ImageFont.load_default()

    try:
        d.text((s // 2, s // 2), disp, font=font_obj, fill=txt_col, anchor="mm")
    except Exception:
        d.text((s // 4, s // 3), disp, font=font_obj, fill=txt_col)

    out = im.resize((size, size), Image.Resampling.LANCZOS)
    if len(_TILE_PIL_CACHE) > 96:
        _TILE_PIL_CACHE.clear()
    _TILE_PIL_CACHE[key] = out
    return out


def _font_cache_key(font_obj: Any) -> Any:
    ck = getattr(font_obj, "_det_cache_key", None)
    if ck is not None:
        return ck
    if isinstance(font_obj, _PilFontMeas):
        return font_obj._det_cache_key
    if hasattr(font_obj, "actual"):
        try:
            act = font_obj.actual()
            tk_obj = getattr(font_obj, "_tk", None) or getattr(font_obj, "tk", None)
            scaling = round(float(tk_obj.call("tk", "scaling")), 3) if tk_obj is not None else 1.0
            return ("tk", act.get("family"), act.get("size"), act.get("weight"), act.get("slant"), scaling)
        except Exception:
            pass
    return None


def _measure_text_cached(text: str, fk: Any, font_obj: Any) -> int:
    if fk is not None:
        mkey = (fk, text)
        hit = _FONT_MEASURE_CACHE.get(mkey)
        if hit is not None:
            return hit
    try:
        val = int(font_obj.measure(text))
    except Exception:
        val = len(text) * 7
    if fk is not None:
        if len(_FONT_MEASURE_CACHE) > 4096:
            _FONT_MEASURE_CACHE.clear()
        _FONT_MEASURE_CACHE[mkey] = val
    return val


def wrap_lines_to_width(text: str, max_px: int, font_obj: Any, max_lines: int = 3) -> list[str]:
    """Wraps text cleanly on word boundaries, splitting long tokens char-by-char."""
    raw = (text or "").strip()
    if not raw or max_px <= 16 or max_lines <= 0:
        return [raw] if raw else [""]

    fk = _font_cache_key(font_obj)
    wkey = (raw, int(max_px), fk, int(max_lines)) if fk is not None else None
    if wkey is not None:
        cached = _WRAP_CACHE.get(wkey)
        if cached is not None:
            return list(cached)

    def _meas(s: str) -> int:
        return _measure_text_cached(s, fk, font_obj)

    lines: list[str] = []
    cur = ""
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        cand = cur + ch
        if _meas(cand) <= max_px or not cur:
            cur = cand
            i += 1
            continue
        # Prefer breaking at last whitespace inside cur
        sp = cur.rfind(" ")
        if sp > 0:
            lines.append(cur[:sp].rstrip())
            cur = cur[sp + 1 :]
        else:
            lines.append(cur)
            cur = ""
        if len(lines) >= max_lines:
            break

    if len(lines) < max_lines and cur:
        lines.append(cur)

    # If remaining unconsumed chars exist, add ellipsis to final line
    if i < n and lines:
        last = lines[-1]
        while last and _meas(last + "…") > max_px:
            last = last[:-1]
        lines[-1] = (last + "…") if last else "…"
    out = lines or [""]
    if wkey is not None:
        if len(_WRAP_CACHE) > 1024:
            _WRAP_CACHE.clear()
        _WRAP_CACHE[wkey] = tuple(out)
    return out


def build_details_snapshot(app: Any, tasks: list[Any], lang: str = "en") -> dict[str, Any]:
    """Builds the pure data view-model for single, multi, or hidden Details panel state."""
    if not tasks:
        return {"mode": "hidden", "sel_sig": ()}

    if len(tasks) == 1:
        t = tasks[0]
        raw_name = os.path.basename(t.output_path) if t.output_path else (t.url or "download")
        fname = _ICON_PREFIX_RE.sub("", raw_name).strip() or "download"
        ext_label = extract_ext_label(fname, t.url or "")

        st = t.status
        if st == TaskStatus.DOWNLOADING:
            st_lbl = _STATUS_PREFIX_RE.sub("", tr("status_downloading", lang=lang)).strip()
            st_col = THEME["status_downloading"]
            kind = "downloading"
        elif st == TaskStatus.COMPLETED:
            st_lbl = _STATUS_PREFIX_RE.sub("", tr("status_completed", lang=lang)).strip()
            st_col = THEME["status_completed"]
            kind = "completed"
        elif st == TaskStatus.PAUSED:
            st_lbl = _STATUS_PREFIX_RE.sub("", tr("status_paused", lang=lang)).strip()
            st_col = THEME["status_paused"]
            kind = "paused"
        elif st == TaskStatus.FAILED:
            st_lbl = _STATUS_PREFIX_RE.sub("", tr("status_failed", lang=lang)).strip()
            st_col = THEME["status_failed"]
            kind = "failed"
        elif st == TaskStatus.CANCELLED:
            st_lbl = _STATUS_PREFIX_RE.sub("", tr("status_failed", lang=lang)).strip()
            st_col = THEME["status_failed"]
            kind = "cancelled"
        else:
            st_lbl = _STATUS_PREFIX_RE.sub("", tr("status_queued", lang=lang)).strip()
            st_col = THEME["status_queued"]
            kind = "queued"

        tot = max(0, int(getattr(t, "total_bytes", 0) or 0))
        done = max(0, int(getattr(t, "bytes_downloaded", 0) or 0))
        if st == TaskStatus.COMPLETED and tot > 0:
            done = tot
            pct = 1.0
        elif st == TaskStatus.COMPLETED:
            pct = 1.0
        elif tot > 0:
            pct = max(0.0, min(1.0, done / tot))
        else:
            pct = 0.0

        speed_bps = float(app.task_speeds.get(t.task_id, 0.0)) if st == TaskStatus.DOWNLOADING else 0.0
        speed_txt = f"{_format_bytes_compact(int(speed_bps))}/s" if st == TaskStatus.DOWNLOADING else "—"
        eta_txt = _format_eta_compact(tot - done, speed_bps) if (st == TaskStatus.DOWNLOADING and tot > done and speed_bps > 0.0) else "—"
        size_txt = _format_bytes_compact(tot) if tot > 0 else "—"
        if tot > 0:
            prog_sub = tr("det_progress_of", lang=lang, done=_format_bytes_compact(done), total=_format_bytes_compact(tot))
        elif done > 0:
            prog_sub = _format_bytes_compact(done)
        else:
            prog_sub = "—"

        raw_dir = os.path.dirname(t.output_path) if t.output_path else ""
        if not raw_dir and hasattr(app, "settings") and hasattr(app, "_detect_category"):
            cat = app._detect_category(t.url or "", fname)
            raw_dir = app.settings.get_category_path(cat)
        elif not raw_dir and hasattr(app, "settings"):
            raw_dir = app.settings.get_category_path("General")
        save_short = _format_save_to_short(raw_dir)

        if st == TaskStatus.DOWNLOADING:
            primary_mode = "pause"
        elif st == TaskStatus.QUEUED:
            primary_mode = "start"
        elif st in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
            primary_mode = "resume"
        elif st == TaskStatus.FAILED:
            primary_mode = "retry"
        else:
            primary_mode = "disabled"

        raw_ev = str(getattr(t, "resume_notice", None) or "").strip()
        if raw_ev and hasattr(app, "_translate_resume_notice"):
            last_event_txt = str(app._translate_resume_notice(raw_ev, lang=lang) or "").strip()
        elif st == TaskStatus.FAILED and getattr(t, "error", None):
            raw_err = str(getattr(t, "error", None) or "").strip()
            if hasattr(app, "_translate_user_error"):
                last_event_txt = str(app._translate_user_error(raw_err, lang=lang) or "").strip()
            else:
                from jpd_core.error_messages import format_user_error

                last_event_txt = format_user_error(raw_err, lang=lang)
        else:
            last_event_txt = raw_ev

        return {
            "mode": "single",
            "lang": lang,
            "sel_sig": ("single", t.task_id),
            "task_id": t.task_id,
            "filename": fname,
            "ext_label": ext_label,
            "kind": kind,
            "status_text": st_lbl,
            "status_color": st_col,
            "pct_frac": pct,
            "progress_sub": prog_sub,
            "speed_text": speed_txt,
            "time_left_text": eta_txt,
            "size_text": size_txt,
            "save_to_full": raw_dir,
            "save_to_short": save_short,
            "last_event_text": last_event_txt,
            "has_last_event": bool(last_event_txt),
            "source_url": t.url or "",
            "primary_mode": primary_mode,
            "hdr_title": tr("det_title", lang=lang),
            "lbl_speed": tr("det_speed", lang=lang),
            "lbl_eta": tr("det_time_left", lang=lang),
            "lbl_size": tr("det_size", lang=lang),
            "lbl_save": tr("det_save_to", lang=lang),
            "lbl_last_event": tr("det_last_event", lang=lang),
            "lbl_source": tr("det_source", lang=lang),
            "lbl_pause": tr("tb_pause", lang=lang),
            "lbl_start": tr("det_btn_start", lang=lang),
            "lbl_retry": tr("btn_retry", lang=lang),
            "lbl_resume": tr("tb_resume", lang=lang),
            "lbl_folder": tr("det_folder", lang=lang),
            "lbl_show_progress": tr("det_show_progress", lang=lang),
            "lbl_copied": tr("det_copied", lang=lang),
        }

    # Multi-select summary
    tot_all = sum(max(0, int(getattr(t, "total_bytes", 0) or 0)) for t in tasks)
    done_all = sum(
        max(0, int(getattr(t, "total_bytes", 0) or 0))
        if t.status == TaskStatus.COMPLETED and (getattr(t, "total_bytes", 0) or 0) > 0
        else max(0, int(getattr(t, "bytes_downloaded", 0) or 0))
        for t in tasks
    )
    cnt_dl = sum(1 for t in tasks if t.status == TaskStatus.DOWNLOADING)
    cnt_queued = sum(1 for t in tasks if t.status == TaskStatus.QUEUED)
    cnt_paused = sum(1 for t in tasks if t.status == TaskStatus.PAUSED)
    cnt_failed = sum(1 for t in tasks if t.status in (TaskStatus.FAILED, TaskStatus.CANCELLED))
    cnt_done = sum(1 for t in tasks if t.status == TaskStatus.COMPLETED)

    parts_summary = []
    if cnt_dl:
        parts_summary.append(tr("det_multi_active", lang=lang, count=cnt_dl))
    if cnt_queued:
        parts_summary.append(tr("det_multi_queued", lang=lang, count=cnt_queued))
    if cnt_paused:
        parts_summary.append(tr("det_multi_paused", lang=lang, count=cnt_paused))
    if cnt_failed:
        parts_summary.append(tr("det_multi_failed", lang=lang, count=cnt_failed))
    if cnt_done:
        parts_summary.append(tr("det_multi_completed", lang=lang, count=cnt_done))

    if cnt_dl > 0:
        primary_mode = "pause"
    elif cnt_queued > 0:
        primary_mode = "start"
    elif cnt_failed > 0 and cnt_paused == 0:
        primary_mode = "retry"
    elif (cnt_paused + cnt_failed) > 0:
        primary_mode = "resume"
    else:
        primary_mode = "disabled"

    return {
        "mode": "multi",
        "lang": lang,
        "sel_sig": ("multi", tuple(t.task_id for t in tasks)),
        "count": len(tasks),
        "title_text": tr("sel_count", lang=lang, count=len(tasks)),
        "subtitle_text": " · ".join(parts_summary) if parts_summary else "",
        "total_size_text": _format_bytes_compact(tot_all) if tot_all > 0 else "—",
        "downloaded_text": _format_bytes_compact(done_all),
        "primary_mode": primary_mode,
        "hdr_title": tr("det_title", lang=lang),
        "lbl_total_size": tr("det_multi_total_size", lang=lang),
        "lbl_downloaded": tr("det_multi_downloaded", lang=lang),
        "lbl_hint": tr("det_multi_hint", lang=lang),
        "lbl_pause": tr("tb_pause", lang=lang),
        "lbl_start": tr("det_btn_start", lang=lang),
        "lbl_retry": tr("btn_retry", lang=lang),
        "lbl_resume": tr("tb_resume", lang=lang),
        "lbl_remove": tr("tb_remove", lang=lang),
    }


def _primary_btn_spec(snap: dict[str, Any]) -> tuple[str, str, str]:
    pmode = snap.get("primary_mode", "disabled")
    if pmode == "start":
        return snap.get("lbl_start", "Start"), "resume", "normal"
    if pmode == "retry":
        return snap.get("lbl_retry", "Retry"), "resume", "normal"
    if pmode == "resume":
        return snap.get("lbl_resume", "Resume"), "resume", "normal"
    if pmode == "pause":
        return snap.get("lbl_pause", "Pause"), "pause", "normal"
    return snap.get("lbl_pause", "Pause"), "pause", "disabled"


def _fade_hex(col_hex: str, alpha: float, base_hex: str = THEME["surface"]) -> str:
    if alpha >= 0.999:
        return col_hex
    return interpolate_color(base_hex, col_hex, max(0.0, min(1.0, alpha)))


def _get_faded_tile_photo(canvas: tk.Canvas, cache: dict[Any, Any], ext_label: str, size: int, alpha: float, badge_count: Optional[int]) -> Any:
    from PIL import ImageTk

    ab = round(max(0.0, min(1.0, float(alpha))), 2)
    key = ("tile", ext_label, size, ab, badge_count)
    ph = cache.get(key)
    if ph is not None:
        return ph
    pil = get_large_ext_tile_pil(ext_label, size=size, badge_count=badge_count)
    if ab < 0.99:
        pil = pil.copy()
        r_ch, g_ch, b_ch, a_ch = pil.split()
        a_ch = a_ch.point(lambda p: int(p * ab))
        pil.putalpha(a_ch)
    ph = ImageTk.PhotoImage(pil, master=canvas)
    if len(cache) > 128:
        cache.clear()
    cache[key] = ph
    return ph


def _get_faded_btn_photo(
    canvas: tk.Canvas,
    cache: dict[Any, Any],
    w: int,
    h: int,
    r: int,
    kind: str,
    text: str,
    icon_name: Optional[str],
    state: str,
    dpi: int,
    hovered: bool,
    alpha: float,
) -> Any:
    from PIL import ImageTk

    ab = round(max(0.0, min(1.0, float(alpha))), 2)
    key = ("btn", w, h, r, kind, text, icon_name, state, dpi, hovered, ab)
    ph = cache.get(key)
    if ph is not None:
        return ph
    pil = render_button_rgba(w, h, r, kind, text, icon_name, state=state, dpi=dpi, hovered=hovered, fade_alpha=ab)
    ph = ImageTk.PhotoImage(pil, master=canvas)
    if len(cache) > 128:
        cache.clear()
    cache[key] = ph
    return ph


def _ensure_details_pool(canvas: tk.Canvas, state: dict[str, Any], tags: str):
    if state.get("items"):
        return
    f_hdr = (FONT_DISPLAY, 7, "bold")
    f_name = (FONT_DISPLAY, 11, "bold")
    f_stat = (FONT_DISPLAY, 9)
    f_sub = (FONT_FAMILY, 9)
    f_kv_v = (FONT_DISPLAY, 9, "bold")
    f_code = FONT_CODE

    it: dict[str, Any] = {
        "hdr_lbl": canvas.create_text(0, 0, text="", fill=THEME["text_tertiary"], font=f_hdr, anchor=tk.NW, state="hidden", tags=tags),
        "btn_close": canvas.create_image(0, 0, anchor=tk.NW, state="hidden", tags=tags),
        "hero_tile": canvas.create_image(0, 0, anchor=tk.NW, state="hidden", tags=tags),
        "hero_title": canvas.create_text(0, 0, text="", fill=THEME["text_primary"], font=f_name, anchor=tk.NW, state="hidden", tags=tags),
        "hero_dot": canvas.create_oval(0, 0, 6, 6, fill=THEME["status_downloading"], outline="", state="hidden", tags=tags),
        "hero_status": canvas.create_text(0, 0, text="", fill=THEME["status_downloading"], font=f_stat, anchor=tk.W, state="hidden", tags=tags),
        "prog_trough": canvas.create_polygon([0, 0, 10, 0, 10, 7, 0, 7], smooth=True, fill=THEME["progress_bg"], outline="", state="hidden", tags=tags),
        "prog_fill": canvas.create_polygon([0, 0, 10, 0, 10, 7, 0, 7], smooth=True, fill=THEME["status_downloading"], outline="", state="hidden", tags=tags),
        "prog_sub": canvas.create_text(0, 0, text="", fill=THEME["text_secondary"], font=f_sub, anchor=tk.NW, state="hidden", tags=tags),
        "div_line": canvas.create_line(0, 0, 10, 0, fill=THEME["glass_border"], width=1, state="hidden", tags=tags),
        "kv_lbls": [
            canvas.create_text(0, 0, text="", fill=THEME["text_muted"], font=f_sub, anchor=tk.NW, state="hidden", tags=tags)
            for _ in range(5)
        ],
        "kv_vals": [
            canvas.create_text(0, 0, text="", fill=THEME["text_primary"], font=f_kv_v, anchor=tk.NE, state="hidden", tags=tags)
            for _ in range(5)
        ],
        "src_hdr": canvas.create_text(0, 0, text="", fill=THEME["text_tertiary"], font=f_hdr, anchor=tk.NW, state="hidden", tags=tags),
        "copied_badge": canvas.create_text(0, 0, text="", fill=THEME["accent_primary"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.NE, state="hidden", tags=tags),
        "src_box": canvas.create_polygon([0, 0, 10, 0, 10, 10, 0, 10], smooth=True, fill=THEME["input_bg"], outline=THEME["glass_border"], width=1, state="hidden", tags=tags),
        "src_txt": canvas.create_text(0, 0, text="", fill=THEME["text_secondary"], font=f_code, anchor=tk.NW, state="hidden", tags=tags),
        "multi_hint": canvas.create_text(0, 0, text="", fill=THEME["text_muted"], font=f_sub, anchor=tk.NW, state="hidden", tags=tags),
        "btn_progress": canvas.create_image(0, 0, anchor=tk.NW, state="hidden", tags=tags),
        "btn_primary": canvas.create_image(0, 0, anchor=tk.NW, state="hidden", tags=tags),
        "btn_secondary": canvas.create_image(0, 0, anchor=tk.NW, state="hidden", tags=tags),
        "btn_copy": canvas.create_image(0, 0, anchor=tk.NW, state="hidden", tags=tags),
    }
    state["items"] = it
    state.setdefault("photos", {})
    state.setdefault("fonts", {})


def _get_font(canvas: tk.Canvas, state: dict[str, Any], spec: tuple[Any, ...], dpi: int = 96) -> tkfont.Font:
    fonts = state.setdefault("fonts", {})
    key = (spec, int(dpi))
    f = fonts.get(key)
    if f is None:
        f = tkfont.Font(root=canvas, font=spec)
        f._det_cache_key = ("tks", id(canvas.tk), spec, int(dpi))  # type: ignore[attr-defined]
        fonts[key] = f
    return f


def _details_snap_sig(snap: dict[str, Any]) -> Any:
    mode = snap.get("mode", "hidden")
    if mode == "single":
        return (
            "single",
            snap.get("task_id"),
            snap.get("filename"),
            snap.get("ext_label"),
            snap.get("status_text"),
            snap.get("status_color"),
            round(float(snap.get("pct_frac", 0.0)), 4),
            snap.get("progress_sub"),
            snap.get("speed_text"),
            snap.get("time_left_text"),
            snap.get("size_text"),
            snap.get("save_to_short"),
            snap.get("last_event_text"),
            snap.get("source_url"),
            snap.get("primary_mode"),
            snap.get("hdr_title"),
            snap.get("lbl_speed"),
            snap.get("lbl_eta"),
            snap.get("lbl_size"),
            snap.get("lbl_save"),
            snap.get("lbl_last_event"),
            snap.get("lbl_show_progress"),
            snap.get("lbl_source"),
            snap.get("lbl_pause"),
            snap.get("lbl_resume"),
            snap.get("lbl_folder"),
            snap.get("lbl_copied"),
        )
    if mode == "multi":
        return (
            "multi",
            snap.get("count"),
            snap.get("title_text"),
            snap.get("subtitle_text"),
            snap.get("total_size_text"),
            snap.get("downloaded_text"),
            snap.get("primary_mode"),
            snap.get("hdr_title"),
            snap.get("lbl_total_size"),
            snap.get("lbl_downloaded"),
            snap.get("lbl_hint"),
            snap.get("lbl_pause"),
            snap.get("lbl_resume"),
            snap.get("lbl_remove"),
        )
    return ("hidden",)


def paint_details_surface(
    canvas: tk.Canvas,
    state: dict[str, Any],
    snap: dict[str, Any],
    *,
    ox: int,
    oy: int,
    pw: int,
    ph: int,
    dpi: int = 96,
    content_alpha: float = 1.0,
    overlay_mode: bool = False,
    copied_active: bool = False,
    hover_btn: Optional[str] = None,
    focus_btn: Optional[str] = None,
    tags: str = "det_fg",
) -> dict[str, tuple[int, int, int, int]]:
    """Single-source pure Canvas painter for Details Panel & Window Resize Overlay."""
    _ensure_details_pool(canvas, state, tags)
    it = state["items"]
    photos = state["photos"]
    bounds: dict[str, tuple[int, int, int, int]] = {}

    mode = snap.get("mode", "hidden")
    if mode == "hidden" or pw < 80 or ph < 120 or content_alpha <= 0.02:
        state["static_sig"] = None
        if state.get("prev_visible", True):
            for k, item in it.items():
                if isinstance(item, list):
                    for sub in item:
                        canvas.itemconfigure(sub, state="hidden")
                else:
                    canvas.itemconfigure(item, state="hidden")
            state["prev_visible"] = False
        return bounds

    a = max(0.0, min(1.0, float(content_alpha)))
    s = max(1.0, float(dpi) / 96.0)
    sp = lambda v: int(v) if abs(s - 1.0) < 0.01 else max(1, int(round(v * s)))
    ultra_v = ph < sp(315)
    compact_v = ph < sp(360)
    pad_x = sp(14) if ultra_v else (sp(16) if compact_v else sp(18))
    top_y = oy + (sp(10) if ultra_v else (sp(12) if compact_v else sp(18)))
    bot_pad = sp(10) if ultra_v else (sp(12) if compact_v else sp(18))
    in_x = ox + pad_x
    in_w = max(sp(40), pw - (pad_x * 2))

    # Bottom button dimensions (pinned cleanly at footer bottom)
    btn_h = sp(28) if ultra_v else (sp(30) if compact_v else sp(34))
    btn_y = (oy + ph) - bot_pad - btn_h
    prog_btn_h = sp(24) if ultra_v else (sp(26) if compact_v else sp(30))
    prog_gap = sp(6) if ultra_v else sp(8)
    prog_btn_y = btn_y - prog_btn_h - prog_gap

    static_sig = (
        tags,
        int(pw),
        ultra_v,
        compact_v,
        _details_snap_sig(snap),
        int(dpi),
        round(a, 3),
        bool(overlay_mode),
        bool(copied_active),
        hover_btn,
        focus_btn,
    )
    if state.get("prev_visible") and state.get("static_sig") == static_sig:
        dx = ox - state["prev_ox"]
        dy = oy - state["prev_oy"]
        if dx or dy:
            canvas.move(tags, dx, dy)
        btn_dy = btn_y - (state["prev_btn_y"] + dy)
        if btn_dy:
            canvas.move(it["btn_primary"], 0, btn_dy)
            canvas.move(it["btn_secondary"], 0, btn_dy)
            if mode == "single":
                canvas.move(it["btn_copy"], 0, btn_dy)
                canvas.move(it["btn_progress"], 0, btn_dy)
        if mode == "single":
            url_y = oy + state["url_rel_y"]
            box_max_bot = prog_btn_y - (sp(6) if ultra_v else (sp(8) if compact_v else sp(10)))
            avail_box_h = max(sp(24) if ultra_v else sp(30), box_max_bot - url_y)
            code_line_h = sp(13) if compact_v else sp(15)
            pad_box_v = sp(10) if ultra_v else sp(14)
            max_url_lines = max(1, min(3 if ultra_v else 5, (avail_box_h - pad_box_v) // code_line_h))
            if max_url_lines != state["prev_max_url_lines"]:
                f_code = _get_font(canvas, state, FONT_CODE, dpi=dpi)
                url_lines = wrap_lines_to_width(snap["source_url"], max(sp(40), in_w - sp(20)), f_code, max_lines=max_url_lines)
                state["prev_max_url_lines"] = max_url_lines
                state["prev_url_lines"] = url_lines
                canvas.itemconfigure(it["src_txt"], text="\n".join(url_lines))
            else:
                url_lines = state["prev_url_lines"]
            box_h = max(sp(24) if ultra_v else sp(30), min(avail_box_h, len(url_lines) * code_line_h + (sp(10) if ultra_v else sp(16))))
            if box_h != state["prev_box_h"]:
                box_pts = round_rectangle_points(in_x, url_y, in_x + in_w, url_y + box_h, sp(RADIUS_SM))
                canvas.coords(it["src_box"], *box_pts)
                state["prev_box_h"] = box_h
        for k, (rx0, ry0, rx1, ry1) in state["rel_bounds_top"].items():
            bounds[k] = (ox + rx0, oy + ry0, ox + rx1, oy + ry1)
        for k, (rx0, rx1) in state["rel_bounds_bot"].items():
            if k == "progress":
                bounds[k] = (ox + rx0, prog_btn_y, ox + rx1, prog_btn_y + prog_btn_h)
            else:
                bounds[k] = (ox + rx0, btn_y, ox + rx1, btn_y + btn_h)
        state["prev_ox"] = ox
        state["prev_oy"] = oy
        state["prev_btn_y"] = btn_y
        return bounds

    rel_bounds_top: dict[str, tuple[int, int, int, int]] = {}
    rel_bounds_bot: dict[str, tuple[int, int]] = {}

    # 1. Header ("DETAILS" + optional close X when overlay_mode)
    canvas.coords(it["hdr_lbl"], in_x, top_y)
    canvas.itemconfigure(
        it["hdr_lbl"],
        text=snap.get("hdr_title", "DETAILS"),
        fill=_fade_hex(THEME["text_tertiary"], a),
        state="normal",
    )
    if overlay_mode:
        cb_sz = sp(22) if ultra_v else sp(24)
        cx1 = ox + pw - pad_x - cb_sz
        cy1 = top_y - sp(4)
        c_ph = _get_faded_btn_photo(
            canvas, photos, cb_sz, cb_sz, sp(7), "secondary_card", "", "close", "normal", dpi, hover_btn == "close", a
        )
        canvas.coords(it["btn_close"], cx1, cy1)
        canvas.itemconfigure(it["btn_close"], image=c_ph, state="normal")
        bounds["close"] = (cx1, cy1, cx1 + cb_sz, cy1 + cb_sz)
        rel_bounds_top["close"] = (cx1 - ox, cy1 - oy, cx1 - ox + cb_sz, cy1 - oy + cb_sz)
    else:
        canvas.itemconfigure(it["btn_close"], state="hidden")

    cur_y = top_y + (sp(18) if ultra_v else (sp(20) if compact_v else sp(28)))

    if mode == "single":
        tile_sz = sp(36) if ultra_v else (sp(40) if compact_v else sp(52))
        t_ph = _get_faded_tile_photo(canvas, photos, snap["ext_label"], tile_sz, a, badge_count=None)
        canvas.coords(it["hero_tile"], in_x, cur_y)
        canvas.itemconfigure(it["hero_tile"], image=t_ph, state="normal")

        tx = in_x + tile_sz + (sp(10) if ultra_v else sp(12))
        t_avail_w = max(sp(40), (in_x + in_w) - tx)
        f_name_spec = (FONT_DISPLAY, 10 if compact_v else 11, "bold")
        f_name = _get_font(canvas, state, f_name_spec, dpi=dpi)
        name_lines = wrap_lines_to_width(snap["filename"], t_avail_w, f_name, max_lines=2 if compact_v else 3)
        name_txt = "\n".join(name_lines)
        canvas.coords(it["hero_title"], tx, cur_y + 1)
        canvas.itemconfigure(
            it["hero_title"],
            text=name_txt,
            font=f_name_spec,
            fill=_fade_hex(THEME["text_primary"], a),
            state="normal",
        )
        line_h = sp(15) if ultra_v else (sp(16) if compact_v else sp(19))
        st_y = cur_y + sp(2) + len(name_lines) * line_h + (sp(7) if ultra_v else sp(8))
        st_col = _fade_hex(snap["status_color"], a)
        dot_r = sp(3)
        canvas.coords(it["hero_dot"], tx, st_y - dot_r, tx + (dot_r * 2), st_y + dot_r)
        canvas.itemconfigure(it["hero_dot"], fill=st_col, state="normal")
        canvas.coords(it["hero_status"], tx + sp(11), st_y)
        canvas.itemconfigure(it["hero_status"], text=snap["status_text"], fill=st_col, state="normal")

        hero_bot = max(cur_y + tile_sz, st_y + (sp(6) if ultra_v else sp(8)))
        cur_y = hero_bot + (sp(6) if ultra_v else (sp(9) if compact_v else sp(15)))

        # Progress bar 7*s px + "105.0 MB of 200.0 MB"
        bar_h = sp(6) if ultra_v else sp(7)
        trough_pts = round_rectangle_points(in_x, cur_y, in_x + in_w, cur_y + bar_h, max(2, bar_h // 2))
        canvas.coords(it["prog_trough"], *trough_pts)
        canvas.itemconfigure(it["prog_trough"], fill=_fade_hex(THEME["progress_bg"], a), state="normal")

        pct = max(0.0, min(1.0, float(snap.get("pct_frac", 0.0))))
        if pct > 0.005:
            fw = max(sp(6), int(round(in_w * pct)))
            fill_pts = round_rectangle_points(in_x, cur_y, min(in_x + in_w, in_x + fw), cur_y + bar_h, max(2, bar_h // 2))
            canvas.coords(it["prog_fill"], *fill_pts)
            canvas.itemconfigure(it["prog_fill"], fill=st_col, state="normal")
        else:
            canvas.itemconfigure(it["prog_fill"], state="hidden")

        cur_y += bar_h + (sp(4) if ultra_v else (sp(5) if compact_v else sp(8)))
        canvas.coords(it["prog_sub"], in_x, cur_y)
        canvas.itemconfigure(
            it["prog_sub"],
            text=snap["progress_sub"],
            fill=_fade_hex(THEME["text_secondary"], a),
            state="normal",
        )
        cur_y += (sp(14) if ultra_v else (sp(17) if compact_v else sp(24)))

        # Hairline divider
        canvas.coords(it["div_line"], in_x, cur_y, in_x + in_w, cur_y)
        canvas.itemconfigure(it["div_line"], fill=_fade_hex(THEME["glass_border"], a), state="normal")
        cur_y += (sp(6) if ultra_v else (sp(8) if compact_v else sp(14)))

        # Key-value rows (Speed, Time left, Size, Save to, and optional Last event)
        f_lbl = _get_font(canvas, state, (FONT_FAMILY, 9), dpi=dpi)
        f_lbl_key = _font_cache_key(f_lbl)
        f_val = _get_font(canvas, state, (FONT_DISPLAY, 9, "bold"), dpi=dpi)
        kv_rows = [
            (snap["lbl_speed"], snap["speed_text"]),
            (snap["lbl_eta"], snap["time_left_text"]),
            (snap["lbl_size"], snap["size_text"]),
            (snap["lbl_save"], snap["save_to_short"]),
        ]
        if snap.get("has_last_event") and snap.get("last_event_text"):
            kv_rows.append((snap.get("lbl_last_event", "Last event"), snap["last_event_text"]))
        kv_step = (
            (sp(13) if ultra_v else (sp(16) if compact_v else sp(20)))
            if len(kv_rows) >= 5
            else (sp(15) if ultra_v else (sp(18) if compact_v else sp(24)))
        )
        for idx in range(5):
            if idx < len(kv_rows):
                kl, kv = kv_rows[idx]
                canvas.coords(it["kv_lbls"][idx], in_x, cur_y)
                canvas.itemconfigure(it["kv_lbls"][idx], text=kl, fill=_fade_hex(THEME["text_muted"], a), state="normal")
                kl_w = _measure_text_cached(kl, f_lbl_key, f_lbl)
                val_max_w = max(sp(40), in_w - kl_w - sp(12))
                disp_v = wrap_lines_to_width(kv, val_max_w, f_val, max_lines=1)[0]
                canvas.coords(it["kv_vals"][idx], in_x + in_w, cur_y)
                canvas.itemconfigure(it["kv_vals"][idx], text=disp_v, fill=_fade_hex(THEME["text_primary"], a), state="normal")
                if idx == 4:
                    bounds["last_event"] = (in_x, cur_y, in_x + in_w, cur_y + kv_step)
                    rel_bounds_top["last_event"] = (in_x - ox, cur_y - oy, in_x - ox + in_w, cur_y - oy + kv_step)
                cur_y += kv_step
            else:
                canvas.itemconfigure(it["kv_lbls"][idx], state="hidden", text="")
                canvas.itemconfigure(it["kv_vals"][idx], state="hidden", text="")

        cur_y += (sp(2) if ultra_v else (sp(4) if compact_v else sp(8)))
        canvas.itemconfigure(it["multi_hint"], state="hidden", text="")

        # SOURCE label + Copied badge + Sunken box with wrapped monospace URL
        canvas.coords(it["src_hdr"], in_x, cur_y)
        canvas.itemconfigure(
            it["src_hdr"],
            text=snap["lbl_source"],
            fill=_fade_hex(THEME["text_tertiary"], a),
            state="normal",
        )
        if copied_active:
            canvas.coords(it["copied_badge"], in_x + in_w, cur_y - 1)
            canvas.itemconfigure(
                it["copied_badge"],
                text=f"✓ {snap['lbl_copied']}",
                fill=_fade_hex(THEME["accent_primary"], a),
                state="normal",
            )
        else:
            canvas.itemconfigure(it["copied_badge"], state="hidden")

        cur_y += (sp(12) if ultra_v else (sp(14) if compact_v else sp(18)))
        state["url_rel_y"] = cur_y - oy
        box_max_bot = prog_btn_y - (sp(6) if ultra_v else (sp(8) if compact_v else sp(10)))
        avail_box_h = max(sp(24) if ultra_v else sp(30), box_max_bot - cur_y)
        f_code = _get_font(canvas, state, FONT_CODE, dpi=dpi)
        code_line_h = sp(13) if compact_v else sp(15)
        pad_box_v = sp(10) if ultra_v else sp(14)
        max_url_lines = max(1, min(3 if ultra_v else 5, (avail_box_h - pad_box_v) // code_line_h))
        url_lines = wrap_lines_to_width(snap["source_url"], max(sp(40), in_w - sp(20)), f_code, max_lines=max_url_lines)
        box_h = max(sp(24) if ultra_v else sp(30), min(avail_box_h, len(url_lines) * code_line_h + (sp(10) if ultra_v else sp(16))))
        state["prev_max_url_lines"] = max_url_lines
        state["prev_url_lines"] = url_lines
        state["prev_box_h"] = box_h
        box_pts = round_rectangle_points(in_x, cur_y, in_x + in_w, cur_y + box_h, sp(RADIUS_SM))
        canvas.coords(it["src_box"], *box_pts)
        canvas.itemconfigure(
            it["src_box"],
            fill=_fade_hex(THEME["input_bg"], a),
            outline=_fade_hex(THEME["glass_border"], a),
            state="normal",
        )
        canvas.coords(it["src_txt"], in_x + sp(10), cur_y + (sp(5) if ultra_v else sp(8)))
        canvas.itemconfigure(
            it["src_txt"],
            text="\n".join(url_lines),
            fill=_fade_hex(THEME["text_secondary"], a),
            state="normal",
        )

        # Show progress full-width action row above footer buttons
        prog_lbl = snap.get("lbl_show_progress") or tr("det_show_progress", lang=snap.get("lang"))
        rad_btn = sp(RADIUS_BTN)
        pg_ph = _get_faded_btn_photo(
            canvas, photos, in_w, prog_btn_h, rad_btn, "secondary_card", prog_lbl, None, "normal", dpi, hover_btn == "progress", a
        )
        canvas.coords(it["btn_progress"], in_x, prog_btn_y)
        canvas.itemconfigure(it["btn_progress"], image=pg_ph, state="normal")
        bounds["progress"] = (in_x, prog_btn_y, in_x + in_w, prog_btn_y + prog_btn_h)
        rel_bounds_bot["progress"] = (in_x - ox, in_x - ox + in_w)

        # Footer action buttons: Pause/Resume | Folder | Copy icon (34*s)
        copy_w = btn_h
        gap = sp(8)
        rem_w = max(sp(80), in_w - copy_w - (gap * 2))
        prim_w = rem_w // 2
        sec_w = rem_w - prim_w

        p_txt, p_icon, p_state = _primary_btn_spec(snap)

        p_ph = _get_faded_btn_photo(
            canvas, photos, prim_w, btn_h, rad_btn, "secondary_card", p_txt, p_icon, p_state, dpi, hover_btn == "primary", a
        )
        canvas.coords(it["btn_primary"], in_x, btn_y)
        canvas.itemconfigure(it["btn_primary"], image=p_ph, state="normal")
        if p_state != "disabled":
            bounds["primary"] = (in_x, btn_y, in_x + prim_w, btn_y + btn_h)
            rel_bounds_bot["primary"] = (in_x - ox, in_x - ox + prim_w)

        sec_x = in_x + prim_w + gap
        s_ph = _get_faded_btn_photo(
            canvas, photos, sec_w, btn_h, rad_btn, "secondary_card", snap["lbl_folder"], "folder", "normal", dpi, hover_btn == "secondary", a
        )
        canvas.coords(it["btn_secondary"], sec_x, btn_y)
        canvas.itemconfigure(it["btn_secondary"], image=s_ph, state="normal")
        bounds["secondary"] = (sec_x, btn_y, sec_x + sec_w, btn_y + btn_h)
        rel_bounds_bot["secondary"] = (sec_x - ox, sec_x - ox + sec_w)

        copy_x = sec_x + sec_w + gap
        copy_icon = "clear" if copied_active else "copy"
        cp_ph = _get_faded_btn_photo(
            canvas, photos, copy_w, btn_h, rad_btn, "secondary_card", "", copy_icon, "normal", dpi, hover_btn == "copy", a
        )
        canvas.coords(it["btn_copy"], copy_x, btn_y)
        canvas.itemconfigure(it["btn_copy"], image=cp_ph, state="normal")
        bounds["copy"] = (copy_x, btn_y, copy_x + copy_w, btn_y + btn_h)
        rel_bounds_bot["copy"] = (copy_x - ox, copy_x - ox + copy_w)

    else:
        # Multi-select summary view
        tile_sz = sp(40) if compact_v else sp(52)
        t_ph = _get_faded_tile_photo(canvas, photos, "", tile_sz, a, badge_count=snap["count"])
        canvas.coords(it["hero_tile"], in_x, cur_y)
        canvas.itemconfigure(it["hero_tile"], image=t_ph, state="normal")

        tx = in_x + tile_sz + sp(12)
        canvas.coords(it["hero_title"], tx, cur_y + sp(4))
        canvas.itemconfigure(
            it["hero_title"],
            text=snap["title_text"],
            font=(FONT_DISPLAY, 11, "bold"),
            fill=_fade_hex(THEME["text_primary"], a),
            state="normal",
        )
        canvas.itemconfigure(it["hero_dot"], state="hidden")
        sub_txt = snap.get("subtitle_text", "")
        if sub_txt:
            f_stat = _get_font(canvas, state, (FONT_DISPLAY, 9), dpi=dpi)
            sub_fit = wrap_lines_to_width(sub_txt, max(sp(40), (in_x + in_w) - tx), f_stat, max_lines=2)
            canvas.coords(it["hero_status"], tx, cur_y + sp(30))
            canvas.itemconfigure(
                it["hero_status"],
                text="\n".join(sub_fit),
                fill=_fade_hex(THEME["text_secondary"], a),
                state="normal",
            )
        else:
            canvas.itemconfigure(it["hero_status"], state="hidden")

        for k_hide in ("prog_trough", "prog_fill", "src_box", "btn_copy", "btn_progress"):
            canvas.itemconfigure(it[k_hide], state="hidden")
        for k_hide_txt in ("prog_sub", "src_hdr", "copied_badge", "src_txt"):
            canvas.itemconfigure(it[k_hide_txt], state="hidden", text="")

        cur_y += tile_sz + (sp(8) if ultra_v else (sp(12) if compact_v else sp(18)))
        canvas.coords(it["div_line"], in_x, cur_y, in_x + in_w, cur_y)
        canvas.itemconfigure(it["div_line"], fill=_fade_hex(THEME["glass_border"], a), state="normal")
        cur_y += (sp(8) if ultra_v else (sp(10) if compact_v else sp(14)))

        multi_kvs = [
            (snap["lbl_total_size"], snap["total_size_text"]),
            (snap["lbl_downloaded"], snap["downloaded_text"]),
        ]
        for idx in range(5):
            if idx < len(multi_kvs):
                kl, kv = multi_kvs[idx]
                canvas.coords(it["kv_lbls"][idx], in_x, cur_y)
                canvas.itemconfigure(it["kv_lbls"][idx], text=kl, fill=_fade_hex(THEME["text_muted"], a), state="normal")
                canvas.coords(it["kv_vals"][idx], in_x + in_w, cur_y)
                canvas.itemconfigure(it["kv_vals"][idx], text=kv, fill=_fade_hex(THEME["text_primary"], a), state="normal")
                cur_y += (sp(17) if ultra_v else (sp(20) if compact_v else sp(26)))
            else:
                canvas.itemconfigure(it["kv_lbls"][idx], state="hidden", text="")
                canvas.itemconfigure(it["kv_vals"][idx], state="hidden", text="")

        cur_y += (sp(4) if ultra_v else sp(6))
        f_hint = _get_font(canvas, state, (FONT_FAMILY, 9), dpi=dpi)
        hint_lines = wrap_lines_to_width(snap["lbl_hint"], in_w, f_hint, max_lines=2 if ultra_v else 3)
        canvas.coords(it["multi_hint"], in_x, cur_y)
        canvas.itemconfigure(
            it["multi_hint"],
            text="\n".join(hint_lines),
            fill=_fade_hex(THEME["text_muted"], a),
            state="normal",
        )

        # Footer: Pause/Resume | Remove (danger)
        gap = sp(8)
        rad_btn = sp(RADIUS_BTN)
        rem_w = max(sp(80), in_w - gap)
        prim_w = rem_w // 2
        sec_w = rem_w - prim_w
        p_txt, p_icon, p_state = _primary_btn_spec(snap)

        p_ph = _get_faded_btn_photo(
            canvas, photos, prim_w, btn_h, rad_btn, "secondary_card", p_txt, p_icon, p_state, dpi, hover_btn == "primary", a
        )
        canvas.coords(it["btn_primary"], in_x, btn_y)
        canvas.itemconfigure(it["btn_primary"], image=p_ph, state="normal")
        if p_state != "disabled":
            bounds["primary"] = (in_x, btn_y, in_x + prim_w, btn_y + btn_h)
            rel_bounds_bot["primary"] = (in_x - ox, in_x - ox + prim_w)

        sec_x = in_x + prim_w + gap
        r_ph = _get_faded_btn_photo(
            canvas, photos, sec_w, btn_h, rad_btn, "danger", snap["lbl_remove"], "delete", "normal", dpi, hover_btn == "secondary", a
        )
        canvas.coords(it["btn_secondary"], sec_x, btn_y)
        canvas.itemconfigure(it["btn_secondary"], image=r_ph, state="normal")
        bounds["secondary"] = (sec_x, btn_y, sec_x + sec_w, btn_y + btn_h)
        rel_bounds_bot["secondary"] = (sec_x - ox, sec_x - ox + sec_w)

    state["static_sig"] = static_sig
    state["prev_visible"] = True
    state["prev_ox"] = ox
    state["prev_oy"] = oy
    state["prev_btn_y"] = btn_y
    state["rel_bounds_top"] = rel_bounds_top
    state["rel_bounds_bot"] = rel_bounds_bot
    canvas.delete("det_focus_ring")
    if focus_btn and focus_btn in bounds:
        fx1, fy1, fx2, fy2 = bounds[focus_btn]
        fr = 6 if focus_btn == "close" else RADIUS_BTN
        pts = round_rectangle_points(fx1 - 2, fy1 - 2, fx2 + 2, fy2 + 2, fr + 1)
        canvas.create_polygon(
            *pts,
            smooth=True,
            fill="",
            outline=THEME["focus_ring"],
            width=2,
            tags=(tags, "det_focus_ring"),
        )
    return bounds


def render_details_bitmaps(
    snap: dict[str, Any],
    pw: int,
    ph: int,
    *,
    root_x: int = 0,
    root_y: int = 0,
    dpi: int = 96,
    overlay_mode: bool = False,
    copied_active: bool = False,
    fast: bool = False,
) -> tuple[Any, Any]:
    """Pre-renders Details panel rounded glass backdrop and full foreground into RGBA PIL bitmaps
    once before slide animations begin (wrapping URL/title off the frame loop)."""
    from PIL import Image, ImageDraw
    from jpd_gui.theme import AmbientMeshEngine

    pw = max(12, int(pw))
    ph = max(12, int(ph))
    r_use = min(RADIUS_PANEL, max(2, (min(pw, ph) - 2) // 2))
    base_tint = (12, 16, 25, 228) if overlay_mode else GLASS_FILL_RGBA
    base_border = (
        GLASS_BORDER_RGBA[0],
        GLASS_BORDER_RGBA[1],
        GLASS_BORDER_RGBA[2],
        34 if overlay_mode else GLASS_BORDER_RGBA[3],
    )
    engine = AmbientMeshEngine.get_shared()
    bg_pil = engine.create_glass_panel_pil(
        w=pw,
        h=ph,
        r=r_use,
        root_x=root_x,
        root_y=root_y,
        tint_rgba=base_tint,
        border_rgba=base_border,
        specular=True,
        caustic=False,
        fast=bool(fast),
        opaque_bg=None,
    )
    if bg_pil.mode != "RGBA":
        bg_pil = bg_pil.convert("RGBA")

    mode = snap.get("mode", "hidden")
    if mode == "hidden" or pw < 80 or ph < 120:
        return bg_pil, bg_pil.copy()

    fg = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg)

    s = max(1.0, float(dpi) / 96.0)
    sp = lambda v: int(v) if abs(s - 1.0) < 0.01 else max(1, int(round(v * s)))
    ultra_v = ph < sp(315)
    compact_v = ph < sp(360)
    pad_x = sp(14) if ultra_v else (sp(16) if compact_v else sp(18))
    top_y = sp(10) if ultra_v else (sp(12) if compact_v else sp(18))
    bot_pad = sp(10) if ultra_v else (sp(12) if compact_v else sp(18))
    in_x = pad_x
    in_w = max(sp(40), pw - (pad_x * 2))

    f_hdr = _get_pil_font(FONT_DISPLAY, 7, "bold", dpi)
    f_stat = _get_pil_font(FONT_DISPLAY, 9, "normal", dpi)
    f_sub = _get_pil_font(FONT_FAMILY, 9, "normal", dpi)
    f_kv_v = _get_pil_font(FONT_DISPLAY, 9, "bold", dpi)
    f_code = _get_pil_font(FONT_CODE[0], FONT_CODE[1], "normal", dpi)

    # 1. Header ("DETAILS" + optional close X when overlay_mode)
    d.text((in_x, top_y), snap.get("hdr_title", "DETAILS"), fill=_hex_rgba(THEME["text_tertiary"]), font=f_hdr, anchor="lt")
    if overlay_mode:
        cb_sz = sp(22) if ultra_v else sp(24)
        cx1 = pw - pad_x - cb_sz
        cy1 = top_y - sp(4)
        c_im = render_button_rgba(cb_sz, cb_sz, sp(7), "secondary_card", "", "close", state="normal", dpi=dpi)
        fg.alpha_composite(c_im, (cx1, cy1))

    cur_y = top_y + (sp(18) if ultra_v else (sp(20) if compact_v else sp(28)))
    btn_h = sp(28) if ultra_v else (sp(30) if compact_v else sp(34))
    btn_y = ph - bot_pad - btn_h
    rad_btn = sp(RADIUS_BTN)

    if mode == "single":
        tile_sz = sp(36) if ultra_v else (sp(40) if compact_v else sp(52))
        t_im = get_large_ext_tile_pil(snap["ext_label"], size=tile_sz, badge_count=None)
        fg.alpha_composite(t_im, (in_x, cur_y))

        tx = in_x + tile_sz + (sp(10) if ultra_v else sp(12))
        t_avail_w = max(sp(40), (in_x + in_w) - tx)
        f_name = _get_pil_font(FONT_DISPLAY, 10 if compact_v else 11, "bold", dpi)
        name_lines = wrap_lines_to_width(snap["filename"], t_avail_w, _PilFontMeas(f_name), max_lines=2 if compact_v else 3)
        line_h = sp(15) if ultra_v else (sp(16) if compact_v else sp(19))
        for idx_nl, nline in enumerate(name_lines):
            d.text((tx, cur_y + 1 + idx_nl * line_h), nline, fill=_hex_rgba(THEME["text_primary"]), font=f_name, anchor="lt")

        st_y = cur_y + sp(2) + len(name_lines) * line_h + (sp(7) if ultra_v else sp(8))
        st_col = _hex_rgba(snap["status_color"])
        dot_r = sp(3)
        d.ellipse([tx, st_y - dot_r, tx + (dot_r * 2), st_y + dot_r], fill=st_col)
        d.text((tx + sp(11), st_y), snap["status_text"], fill=st_col, font=f_stat, anchor="lm")

        hero_bot = max(cur_y + tile_sz, st_y + (sp(6) if ultra_v else sp(8)))
        cur_y = hero_bot + (sp(6) if ultra_v else (sp(9) if compact_v else sp(15)))

        bar_h = sp(6) if ultra_v else sp(7)
        d.rounded_rectangle([in_x, cur_y, in_x + in_w, cur_y + bar_h], radius=max(2, bar_h // 2), fill=_hex_rgba(THEME["progress_bg"]))
        pct = max(0.0, min(1.0, float(snap.get("pct_frac", 0.0))))
        if pct > 0.005:
            fw = max(sp(6), int(round(in_w * pct)))
            d.rounded_rectangle([in_x, cur_y, min(in_x + in_w, in_x + fw), cur_y + bar_h], radius=max(2, bar_h // 2), fill=st_col)

        cur_y += bar_h + (sp(4) if ultra_v else (sp(5) if compact_v else sp(8)))
        d.text((in_x, cur_y), snap["progress_sub"], fill=_hex_rgba(THEME["text_secondary"]), font=f_sub, anchor="lt")
        cur_y += sp(14) if ultra_v else (sp(17) if compact_v else sp(24))

        d.line([(in_x, cur_y), (in_x + in_w, cur_y)], fill=_hex_rgba(THEME["glass_border"]), width=1)
        cur_y += sp(6) if ultra_v else (sp(8) if compact_v else sp(14))

        m_lbl = _PilFontMeas(f_sub)
        m_val = _PilFontMeas(f_kv_v)
        kv_rows = [
            (snap["lbl_speed"], snap["speed_text"]),
            (snap["lbl_eta"], snap["time_left_text"]),
            (snap["lbl_size"], snap["size_text"]),
            (snap["lbl_save"], snap["save_to_short"]),
        ]
        if snap.get("has_last_event") and snap.get("last_event_text"):
            kv_rows.append((snap.get("lbl_last_event", "Last event"), snap["last_event_text"]))
        kv_step = (
            (sp(13) if ultra_v else (sp(16) if compact_v else sp(20)))
            if len(kv_rows) >= 5
            else (sp(15) if ultra_v else (sp(18) if compact_v else sp(24)))
        )
        for kl, kv in kv_rows:
            d.text((in_x, cur_y), kl, fill=_hex_rgba(THEME["text_muted"]), font=f_sub, anchor="lt")
            val_max_w = max(sp(40), in_w - m_lbl.measure(kl) - sp(12))
            disp_v = wrap_lines_to_width(kv, val_max_w, m_val, max_lines=1)[0]
            d.text((in_x + in_w, cur_y), disp_v, fill=_hex_rgba(THEME["text_primary"]), font=f_kv_v, anchor="rt")
            cur_y += kv_step

        cur_y += sp(2) if ultra_v else (sp(4) if compact_v else sp(8))
        d.text((in_x, cur_y), snap["lbl_source"], fill=_hex_rgba(THEME["text_tertiary"]), font=f_hdr, anchor="lt")
        if copied_active:
            f_cop = _get_pil_font(FONT_DISPLAY, 8, "bold", dpi)
            d.text((in_x + in_w, cur_y - 1), f"✓ {snap['lbl_copied']}", fill=_hex_rgba(THEME["accent_primary"]), font=f_cop, anchor="rt")

        cur_y += sp(12) if ultra_v else (sp(14) if compact_v else sp(18))
        prog_btn_h = sp(24) if ultra_v else (sp(26) if compact_v else sp(30))
        prog_gap = sp(6) if ultra_v else sp(8)
        prog_btn_y = btn_y - prog_btn_h - prog_gap
        box_max_bot = prog_btn_y - (sp(6) if ultra_v else (sp(8) if compact_v else sp(10)))
        avail_box_h = max(sp(24) if ultra_v else sp(30), box_max_bot - cur_y)
        code_line_h = sp(13) if compact_v else sp(15)
        pad_box_v = sp(10) if ultra_v else sp(14)
        max_url_lines = max(1, min(3 if ultra_v else 5, (avail_box_h - pad_box_v) // code_line_h))
        url_lines = wrap_lines_to_width(snap["source_url"], max(sp(40), in_w - sp(20)), _PilFontMeas(f_code), max_lines=max_url_lines)
        box_h = max(sp(24) if ultra_v else sp(30), min(avail_box_h, len(url_lines) * code_line_h + (sp(10) if ultra_v else sp(16))))
        d.rounded_rectangle(
            [in_x, cur_y, in_x + in_w, cur_y + box_h],
            radius=sp(RADIUS_SM),
            fill=_hex_rgba(THEME["input_bg"]),
            outline=_hex_rgba(THEME["glass_border"]),
            width=1,
        )
        url_pad_y = sp(5) if ultra_v else sp(8)
        for idx_ul, uline in enumerate(url_lines):
            d.text((in_x + sp(10), cur_y + url_pad_y + idx_ul * code_line_h), uline, fill=_hex_rgba(THEME["text_secondary"]), font=f_code, anchor="lt")

        prog_lbl = snap.get("lbl_show_progress") or tr("det_show_progress", lang=snap.get("lang"))
        pg_im = render_button_rgba(in_w, prog_btn_h, rad_btn, "secondary_card", prog_lbl, None, state="normal", dpi=dpi)
        fg.alpha_composite(pg_im, (in_x, prog_btn_y))

        copy_w = btn_h
        gap = sp(8)
        rem_w = max(sp(80), in_w - copy_w - (gap * 2))
        prim_w = rem_w // 2
        sec_w = rem_w - prim_w
        p_txt, p_icon, p_state = _primary_btn_spec(snap)

        p_im = render_button_rgba(prim_w, btn_h, rad_btn, "secondary_card", p_txt, p_icon, state=p_state, dpi=dpi)
        fg.alpha_composite(p_im, (in_x, btn_y))
        s_im = render_button_rgba(sec_w, btn_h, rad_btn, "secondary_card", snap["lbl_folder"], "folder", state="normal", dpi=dpi)
        fg.alpha_composite(s_im, (in_x + prim_w + gap, btn_y))
        copy_icon = "clear" if copied_active else "copy"
        cp_im = render_button_rgba(copy_w, btn_h, rad_btn, "secondary_card", "", copy_icon, state="normal", dpi=dpi)
        fg.alpha_composite(cp_im, (in_x + prim_w + gap + sec_w + gap, btn_y))
    else:
        tile_sz = sp(36) if ultra_v else (sp(40) if compact_v else sp(52))
        t_im = get_large_ext_tile_pil("", size=tile_sz, badge_count=snap["count"])
        fg.alpha_composite(t_im, (in_x, cur_y))
        tx = in_x + tile_sz + sp(12)
        f_title = _get_pil_font(FONT_DISPLAY, 11, "bold", dpi)
        d.text((tx, cur_y + sp(4)), snap["title_text"], fill=_hex_rgba(THEME["text_primary"]), font=f_title, anchor="lt")
        sub_txt = snap.get("subtitle_text", "")
        if sub_txt:
            sub_fit = wrap_lines_to_width(sub_txt, max(sp(40), (in_x + in_w) - tx), _PilFontMeas(f_stat), max_lines=2)
            for idx_sl, sline in enumerate(sub_fit):
                d.text((tx, cur_y + sp(30) + idx_sl * sp(16)), sline, fill=_hex_rgba(THEME["text_secondary"]), font=f_stat, anchor="lt")

        cur_y += tile_sz + (sp(8) if ultra_v else (sp(12) if compact_v else sp(18)))
        d.line([(in_x, cur_y), (in_x + in_w, cur_y)], fill=_hex_rgba(THEME["glass_border"]), width=1)
        cur_y += sp(8) if ultra_v else (sp(10) if compact_v else sp(14))

        for kl, kv in ((snap["lbl_total_size"], snap["total_size_text"]), (snap["lbl_downloaded"], snap["downloaded_text"])):
            d.text((in_x, cur_y), kl, fill=_hex_rgba(THEME["text_muted"]), font=f_sub, anchor="lt")
            d.text((in_x + in_w, cur_y), kv, fill=_hex_rgba(THEME["text_primary"]), font=f_kv_v, anchor="rt")
            cur_y += sp(17) if ultra_v else (sp(20) if compact_v else sp(26))

        cur_y += sp(4) if ultra_v else sp(6)
        hint_lines = wrap_lines_to_width(snap["lbl_hint"], in_w, _PilFontMeas(f_sub), max_lines=2 if ultra_v else 3)
        for idx_hl, hline in enumerate(hint_lines):
            d.text((in_x, cur_y + idx_hl * sp(15)), hline, fill=_hex_rgba(THEME["text_muted"]), font=f_sub, anchor="lt")

        gap = sp(8)
        rem_w = max(sp(80), in_w - gap)
        prim_w = rem_w // 2
        sec_w = rem_w - prim_w
        p_txt, p_icon, p_state = _primary_btn_spec(snap)
        p_im = render_button_rgba(prim_w, btn_h, rad_btn, "secondary_card", p_txt, p_icon, state=p_state, dpi=dpi)
        fg.alpha_composite(p_im, (in_x, btn_y))
        r_im = render_button_rgba(sec_w, btn_h, rad_btn, "danger", snap["lbl_remove"], "delete", state="normal", dpi=dpi)
        fg.alpha_composite(r_im, (in_x + prim_w + gap, btn_y))

    full_pil = Image.alpha_composite(bg_pil, fg)
    full_pil.putalpha(bg_pil.getchannel("A"))
    return bg_pil, full_pil


class LiquidGlassDetailsPanel(tk.Canvas):
    """Floating right-hand Liquid Glass Details panel with smooth slide, fade-in, and cross-fade."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        on_primary_action: Callable[[], Any],
        on_folder_action: Callable[[], Any],
        on_remove_action: Callable[[], Any],
        on_copy_action: Callable[[], Any],
        on_close_action: Callable[[], Any],
        on_progress_action: Optional[Callable[[], Any]] = None,
        render_bg_fn: Callable[..., bool],
        r: int = RADIUS_PANEL,
    ):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["bg_dark"]
        s = max(1.0, float(get_window_dpi(parent)) / 96.0)
        super().__init__(parent, bg=bg_col, highlightthickness=0, bd=0, width=scale_dim(DETAILS_PANEL_WIDTH, s), takefocus=False)
        self.r = r
        self._render_bg_fn = render_bg_fn
        self._on_primary = on_primary_action
        self._on_folder = on_folder_action
        self._on_remove = on_remove_action
        self._on_copy = on_copy_action
        self._on_close = on_close_action
        self._on_progress = on_progress_action

        self._snap: dict[str, Any] = {"mode": "hidden", "sel_sig": ()}
        self._paint_state: dict[str, Any] = {}
        self._panel_cache_key: Optional[tuple[Any, ...]] = None
        self._bg_alpha_key: Optional[float] = None
        self._hover_btn: Optional[str] = None
        self._pressed_btn: Optional[str] = None
        self._focused: bool = False
        self._focused_btn: Optional[str] = None
        self._button_bounds: dict[str, tuple[int, int, int, int]] = {}

        # Animation state
        self.cur_width: int = 0
        self.target_width: int = 0
        self.panel_alpha: float = 0.0
        self.content_alpha: float = 0.0
        self.overlay_mode: bool = False
        self._copied_until: float = 0.0
        self._copied_after_id: Optional[str] = None
        self._slide_after_id: Optional[str] = None
        self._xfade_after_id: Optional[str] = None
        self._anim_gen: int = 0
        self._xfade_gen: int = 0
        self._animating: bool = False
        self._redraw_after_id: Optional[str] = None
        self._last_canvas_size: tuple[int, int] = (0, 0)

        self.tooltip_obj = Tooltip(self, "")

        self.bind("<Configure>", self._on_configure, add="+")
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<FocusIn>", self._on_focus_in, add="+")
        self.bind("<FocusOut>", self._on_focus_out, add="+")
        self.bind("<Tab>", lambda _e: self._on_key_tab(1), add="+")
        self.bind("<Shift-Tab>", lambda _e: self._on_key_tab(-1), add="+")
        self.bind("<ISO_Left_Tab>", lambda _e: self._on_key_tab(-1), add="+")
        self.bind("<Left>", lambda _e: self._on_key_arrow(-1), add="+")
        self.bind("<Right>", lambda _e: self._on_key_arrow(1), add="+")
        self.bind("<Up>", lambda _e: self._on_key_arrow(-1), add="+")
        self.bind("<Down>", lambda _e: self._on_key_arrow(1), add="+")
        self.bind("<space>", self._on_key_activate, add="+")
        self.bind("<Return>", self._on_key_activate, add="+")
        self.bind("<Escape>", self._on_key_escape, add="+")
        self.bind("<Destroy>", self._on_destroy_cleanup, add="+")
        self._focus_refresh = self._redraw_fg

    def cancel_timers(self):
        for attr in ("_copied_after_id", "_slide_after_id", "_xfade_after_id", "_redraw_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        tip = getattr(self, "tooltip_obj", None)
        if tip is not None:
            try:
                tip._on_leave()
            except Exception:
                pass

    def _on_destroy_cleanup(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        self.cancel_timers()

    @property
    def copied_feedback_active(self) -> bool:
        return time.perf_counter() < self._copied_until

    @property
    def is_visible_target(self) -> bool:
        return self.target_width > 0 and self._snap.get("mode", "hidden") != "hidden"

    @property
    def button_bounds(self) -> dict[str, tuple[int, int, int, int]]:
        return dict(self._button_bounds)

    def get_snapshot(self) -> dict[str, Any]:
        return dict(self._snap)

    def _hit_button(self, x: int, y: int) -> Optional[str]:
        for name, (x1, y1, x2, y2) in self._button_bounds.items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return None

    def _on_motion(self, event):
        hit = self._hit_button(event.x, event.y)
        if hit != self._hover_btn:
            prev_btn = self._hover_btn
            self._hover_btn = hit
            is_clickable = hit in ("primary", "secondary", "copy", "close", "progress")
            self.configure(cursor="hand2" if is_clickable else "")
            self._update_hover_tooltip(hit)
            if (prev_btn in ("primary", "secondary", "copy", "close", "progress")) or is_clickable:
                self._redraw_fg()

    def _update_hover_tooltip(self, hit: Optional[str]):
        mode = self._snap.get("mode", "hidden")
        if hit == "copy":
            txt = tr("det_copied") if self.copied_feedback_active else tr("det_copy_tip")
        elif hit == "close":
            txt = tr("det_close_tip")
        elif hit == "progress":
            txt = tr("tip_show_progress")
        elif hit == "primary":
            pmode = self._snap.get("primary_mode", "disabled")
            txt = tr("tip_resume") if pmode == "resume" else tr("tip_pause")
        elif hit == "secondary":
            txt = tr("tip_delete") if mode == "multi" else tr("tip_folder")
        elif hit == "last_event":
            txt = str(self._snap.get("last_event_text") or "")
        else:
            txt = ""
        self.tooltip_obj.set_text(txt)
        if not txt:
            self.tooltip_obj._hide()

    def _on_leave(self, _event=None):
        self._pressed_btn = None
        if self._hover_btn is not None:
            self._hover_btn = None
            self.configure(cursor="")
            self._redraw_fg()

    def _ordered_focusable_buttons(self) -> list[str]:
        order = ("close", "progress", "primary", "secondary", "copy")
        return [b for b in order if b in self._button_bounds]

    def _sync_takefocus(self):
        can_focus = self._snap.get("mode", "hidden") != "hidden" and self.cur_width > 20 and self.panel_alpha > 0.05
        try:
            cur_tf = bool(int(str(self.cget("takefocus") or "0")))
        except Exception:
            cur_tf = bool(self.cget("takefocus"))
        if cur_tf != can_focus:
            try:
                self.configure(takefocus=can_focus)
            except Exception:
                pass

    def _on_focus_in(self, _event=None):
        self._focused = True
        btns = self._ordered_focusable_buttons()
        if btns and self._focused_btn not in btns:
            self._focused_btn = btns[0]
        elif not btns:
            self._focused_btn = None
        self._redraw_fg()

    def _on_focus_out(self, _event=None):
        self._focused = False
        self._redraw_fg()

    def _on_key_tab(self, delta: int):
        btns = self._ordered_focusable_buttons()
        if not btns:
            return None
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        if self._focused_btn not in btns:
            self._focused_btn = btns[0] if delta > 0 else btns[-1]
            self._redraw_fg()
            return "break"
        idx = btns.index(self._focused_btn)
        nxt = idx + delta
        if 0 <= nxt < len(btns):
            self._focused_btn = btns[nxt]
            self._redraw_fg()
            return "break"
        # Past first/last button: let Tab / Shift-Tab leave panel cleanly (no focus trap)
        self._focused_btn = None
        return None

    def _on_key_arrow(self, delta: int):
        btns = self._ordered_focusable_buttons()
        if not btns:
            return "break"
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        if self._focused_btn not in btns:
            self._focused_btn = btns[0]
        else:
            self._focused_btn = btns[(btns.index(self._focused_btn) + delta) % len(btns)]
        self._redraw_fg()
        return "break"

    def _on_key_activate(self, _event=None):
        btns = self._ordered_focusable_buttons()
        target = self._focused_btn if self._focused_btn in btns else (btns[0] if btns else None)
        if target:
            self._dispatch_button(target)
        return "break"

    def _on_key_escape(self, _event=None):
        self._on_close()
        return "break"

    def _on_press(self, event):
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        hit = self._hit_button(event.x, event.y)
        self._pressed_btn = hit

    def _on_release(self, event):
        hit = self._hit_button(event.x, event.y)
        was = self._pressed_btn
        self._pressed_btn = None
        if hit and hit == was:
            self._dispatch_button(hit)

    def _dispatch_button(self, name: str):
        mode = self._snap.get("mode", "hidden")
        if name == "primary":
            if self._snap.get("primary_mode", "disabled") != "disabled":
                self._on_primary()
        elif name == "secondary":
            if mode == "multi":
                self._on_remove()
            elif mode == "single":
                self._on_folder()
        elif name == "copy" and mode == "single":
            self._on_copy()
            self.trigger_copied_feedback()
        elif name == "progress" and mode == "single":
            if self._on_progress is not None:
                self._on_progress()
        elif name == "close":
            self._on_close()

    def trigger_copied_feedback(self, duration_ms: int = 1500):
        self._copied_until = time.perf_counter() + (duration_ms / 1000.0)
        if self._copied_after_id is not None:
            try:
                self.after_cancel(self._copied_after_id)
            except Exception:
                pass
            self._copied_after_id = None
        self._redraw_fg()
        try:
            self._copied_after_id = self.after(duration_ms + 30, self._clear_copied_feedback)
        except Exception:
            pass

    def _clear_copied_feedback(self):
        self._copied_after_id = None
        self._copied_until = 0.0
        if self.winfo_exists():
            self._redraw_fg()

    def set_overlay_mode(self, overlay_mode: bool):
        if overlay_mode != self.overlay_mode:
            self.overlay_mode = overlay_mode
            self._redraw_bg(force=False)
            self._redraw_fg()

    def update_live(self, snap: dict[str, Any]):
        """Updates Details contents in-place with zero item destruction or flicker."""
        self._snap = snap
        self._sync_takefocus()
        self._redraw_fg()

    def set_visual_state(
        self,
        *,
        snap: dict[str, Any],
        width: int,
        panel_alpha: float,
        content_alpha: float,
        overlay_mode: bool,
        redraw_bg: bool = True,
    ):
        self._snap = snap
        self.cur_width = max(0, int(width))
        self.panel_alpha = max(0.0, min(1.0, float(panel_alpha)))
        self.content_alpha = max(0.0, min(1.0, float(content_alpha)))
        self.overlay_mode = overlay_mode
        self._sync_takefocus()
        if redraw_bg:
            self._redraw_bg(force=False)
        self._redraw_fg()

    def cancel_animations(self):
        self._anim_gen += 1
        self._xfade_gen += 1
        self._animating = False
        for attr in ("_slide_after_id", "_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _on_configure(self, _event=None):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 12 or h < 12:
            return
        if (w, h) != self._last_canvas_size:
            self._last_canvas_size = (w, h)
            self._redraw_bg(force=False)
            self._redraw_fg()

    def _redraw_bg(self, force: bool = False):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 12 or h < 12:
            return
        pa = max(0.0, min(1.0, self.panel_alpha))
        if pa <= 0.02:
            self.itemconfigure("card_bg", state="hidden")
            return
        self.itemconfigure("card_bg", state="normal")
        # Keep tint constant so AmbientMeshEngine._tinted_mesh_cache is never evicted across animation frames.
        base_tint = (12, 16, 25, 228) if self.overlay_mode else GLASS_FILL_RGBA
        base_border = (
            GLASS_BORDER_RGBA[0],
            GLASS_BORDER_RGBA[1],
            GLASS_BORDER_RGBA[2],
            34 if self.overlay_mode else GLASS_BORDER_RGBA[3],
        )
        r_use = min(self.r, max(2, (min(w, h) - 2) // 2))
        alpha_bucket = round(pa, 2)
        if self._bg_alpha_key != (alpha_bucket, self.overlay_mode):
            self._bg_alpha_key = (alpha_bucket, self.overlay_mode)
            force = True

        if pa >= 0.99:
            self._render_bg_fn(
                self,
                w=w,
                h=h,
                r=r_use,
                tint_rgba=base_tint,
                border_rgba=base_border,
                fast=self._animating,
                force=force,
                cache_attr="_panel_cache_key",
            )
            self.tag_lower("card_bg")
            self.tag_raise("det_fg")
            return

        try:
            from PIL import Image, ImageTk
            from jpd_gui.theme import AmbientMeshEngine

            rx, ry, _, _ = get_widget_root_coords(self)
            qrx = (max(0, rx) // 16) * 16
            qry = (max(0, ry) // 16) * 16
            f_key = ("fade", w, h, r_use, qrx, qry, alpha_bucket, self.overlay_mode, is_opaque_mode())
            if not force and getattr(self, "_panel_cache_key", None) == f_key and getattr(self, "_panel_photo", None) is not None:
                return

            engine = AmbientMeshEngine.get_shared()
            base_pil = engine.create_glass_panel_pil(
                w=w,
                h=h,
                r=r_use,
                root_x=qrx,
                root_y=qry,
                tint_rgba=base_tint,
                border_rgba=base_border,
                specular=True,
                caustic=False,
                fast=True,
                opaque_bg=(10, 13, 20),
            )
            dark_base = Image.new("RGBA", (w, h), (10, 13, 20, 255))
            comp = Image.alpha_composite(dark_base, base_pil) if base_pil.mode == "RGBA" else base_pil.convert("RGBA")
            blended = Image.blend(dark_base, comp, pa)
            self._panel_pil = blended  # type: ignore[attr-defined]
            self._panel_photo = ImageTk.PhotoImage(blended, master=self)  # type: ignore[attr-defined]
            self._panel_cache_key = f_key  # type: ignore[attr-defined]
            if getattr(self, "_drag_frame_items", None) is not None:
                self.itemconfigure("drag_frame", state="hidden")
            old_bg = self.find_withtag("card_bg")
            if len(old_bg) == 1 and self.type(old_bg[0]) == "image":
                self.coords(old_bg[0], 0, 0)
                self.itemconfigure(old_bg[0], image=self._panel_photo, state="normal")  # type: ignore[attr-defined]
            else:
                self.create_image(0, 0, image=self._panel_photo, anchor=tk.NW, tags="card_bg")  # type: ignore[attr-defined]
                if old_bg:
                    self.delete(*old_bg)
            self.tag_lower("card_bg")
            self.tag_raise("det_fg")
        except Exception:
            self._panel_cache_key = None

    def _redraw_fg(self):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 12 or h < 12:
            return
        dpi = get_window_dpi(self)
        from jpd_gui.theme import is_keyboard_focus_visible

        show_focus = self._focused and is_keyboard_focus_visible(self)
        focus_btn = self._focused_btn if show_focus else None
        self._button_bounds = paint_details_surface(
            self,
            self._paint_state,
            self._snap,
            ox=0,
            oy=0,
            pw=w,
            ph=h,
            dpi=dpi,
            content_alpha=self.content_alpha,
            overlay_mode=self.overlay_mode,
            copied_active=self.copied_feedback_active,
            hover_btn=self._hover_btn,
            focus_btn=focus_btn,
            tags="det_fg",
        )
        if self._focused_btn not in self._button_bounds:
            btns = self._ordered_focusable_buttons()
            self._focused_btn = btns[0] if (self._focused and btns) else None
        self.tag_raise("det_fg")

    def refresh_surfaces(self, force: bool = False):
        self._panel_cache_key = None
        self._bg_alpha_key = None
        self._paint_state.pop("static_sig", None)
        if force:
            self._paint_state.get("photos", {}).clear()
        self._redraw_bg(force=True)
        self._redraw_fg()
