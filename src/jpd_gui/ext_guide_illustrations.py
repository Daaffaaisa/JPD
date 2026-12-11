"""Procedural 2x-supersampled PIL visual illustrations for the Step-by-Step Extension Guide.

Generates crisp, lightweight, DPI-aware, bilingual UI diagrams of browser setup steps
(Chromium: Chrome/Edge/Brave/Opera & Firefox) without adding external binary image bloat.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont


def _load_font(size_px: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    if mono:
        candidates = ("consolab.ttf" if bold else "consola.ttf", "lucon.ttf", "cour.ttf")
    elif bold:
        candidates = ("segoeuib.ttf", "seguisb.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf")
    else:
        candidates = ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")
    for fname in candidates:
        fp = os.path.join(win_fonts, fname)
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=max(8, int(size_px)))
            except Exception:
                pass
        try:
            return ImageFont.truetype(fname, size=max(8, int(size_px)))
        except Exception:
            pass
    return ImageFont.load_default()


def _draw_glow_box(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    radius: int,
    *,
    color: tuple[int, int, int] = (56, 189, 248),
    ss: int = 2,
) -> None:
    x1, y1, x2, y2 = box
    for expand, alpha in ((5 * ss, 45), (3 * ss, 95), (1 * ss, 200)):
        draw.rounded_rectangle(
            (x1 - expand, y1 - expand, x2 + expand, y2 + expand),
            radius=radius + expand,
            outline=(*color, alpha),
            width=max(1, ss),
        )
    draw.rounded_rectangle(box, radius=radius, outline=(*color, 255), width=max(2, int(1.5 * ss)))


def _draw_step_badge(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    r: int,
    label: str,
    font: Any,
    *,
    bg: tuple[int, int, int, int] = (56, 189, 248, 255),
    fg: tuple[int, int, int, int] = (10, 18, 34, 255),
) -> None:
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=bg, outline=(255, 255, 255, 190), width=max(1, r // 8))
    bb = draw.textbbox((0, 0), label, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    draw.text((cx - tw / 2 - bb[0], cy - th / 2 - bb[1]), label, fill=fg, font=font)


def _draw_browser_shell(
    draw: ImageDraw.ImageDraw,
    w: int,
    h: int,
    url_text: str,
    tab_title: str,
    *,
    ss: int,
    highlight_url: bool = False,
    highlight_puzzle: bool = False,
    accent: tuple[int, int, int] = (56, 189, 248),
) -> tuple[int, int, int, int]:
    """Draws a sleek dark browser frame and returns the inner content rect `(x1, y1, x2, y2)`."""
    pad = 12 * ss
    bx1, by1, bx2, by2 = pad, pad, w - pad, h - pad
    # Outer glass browser window
    draw.rounded_rectangle(
        (bx1, by1, bx2, by2),
        radius=12 * ss,
        fill=(18, 25, 42, 255),
        outline=(110, 148, 200, 95),
        width=max(1, ss),
    )
    # Top tab strip
    tab_h = 26 * ss
    draw.rounded_rectangle(
        (bx1 + ss, by1 + ss, bx2 - ss, by1 + tab_h),
        radius=11 * ss,
        fill=(13, 19, 33, 255),
    )
    draw.rectangle((bx1 + ss, by1 + tab_h // 2, bx2 - ss, by1 + tab_h), fill=(13, 19, 33, 255))

    # Window traffic dots (subtle)
    for idx, col in enumerate(((248, 113, 113, 185), (251, 191, 36, 185), (52, 211, 153, 185))):
        dx = bx1 + (14 + idx * 11) * ss
        dy = by1 + tab_h // 2
        dr = int(3.2 * ss)
        draw.ellipse((dx - dr, dy - dr, dx + dr, dy + dr), fill=col)

    # Active tab pill
    f_tab = _load_font(10 * ss, bold=True)
    tx1, ty1, tx2, ty2 = bx1 + 52 * ss, by1 + 5 * ss, bx1 + 190 * ss, by1 + tab_h
    draw.rounded_rectangle((tx1, ty1, tx2, ty2 + 2 * ss), radius=7 * ss, fill=(24, 34, 56, 255))
    draw.text((tx1 + 10 * ss, ty1 + 4 * ss), tab_title, fill=(226, 236, 250, 240), font=f_tab)

    # Address bar strip
    nav_y1 = by1 + tab_h
    nav_h = 30 * ss
    draw.rectangle((bx1 + ss, nav_y1, bx2 - ss, nav_y1 + nav_h), fill=(24, 34, 56, 255))
    draw.line((bx1 + ss, nav_y1 + nav_h, bx2 - ss, nav_y1 + nav_h), fill=(110, 148, 200, 65), width=max(1, ss))

    # URL pill
    ux1 = bx1 + 18 * ss
    uy1 = nav_y1 + 5 * ss
    ux2 = bx2 - 58 * ss
    uy2 = nav_y1 + nav_h - 5 * ss
    draw.rounded_rectangle(
        (ux1, uy1, ux2, uy2),
        radius=9 * ss,
        fill=(14, 21, 36, 255),
        outline=(*accent, 210) if highlight_url else (120, 150, 195, 75),
        width=max(1, ss),
    )
    f_url = _load_font(10.5 * ss, mono=True, bold=highlight_url)
    draw.text(
        (ux1 + 10 * ss, uy1 + 4 * ss),
        url_text,
        fill=(186, 230, 253, 255) if highlight_url else (175, 196, 224, 210),
        font=f_url,
    )
    if highlight_url:
        _draw_glow_box(draw, (ux1, uy1, ux2, uy2), radius=9 * ss, color=accent, ss=ss)

    # Puzzle / extension icon on right of address bar
    px1, py1, px2, py2 = bx2 - 44 * ss, nav_y1 + 6 * ss, bx2 - 22 * ss, nav_y1 + nav_h - 6 * ss
    draw.rounded_rectangle(
        (px1, py1, px2, py2),
        radius=5 * ss,
        fill=(38, 56, 88, 255) if highlight_puzzle else (30, 42, 68, 230),
        outline=(*accent, 255) if highlight_puzzle else (130, 160, 205, 90),
        width=max(1, ss),
    )
    # Mini puzzle/JPD glyph inside toolbar button
    pcx, pcy = (px1 + px2) // 2, (py1 + py2) // 2
    pr = 4 * ss
    draw.rounded_rectangle((pcx - pr, pcy - pr, pcx + pr, pcy + pr), radius=2 * ss, fill=(*accent, 240))
    if highlight_puzzle:
        _draw_glow_box(draw, (px1, py1, px2, py2), radius=5 * ss, color=accent, ss=ss)

    return (bx1 + 12 * ss, nav_y1 + nav_h + 10 * ss, bx2 - 12 * ss, by2 - 12 * ss)


def render_extension_step_image(
    browser: str,
    step_index: int,
    *,
    width: int = 476,
    height: int = 196,
    lang: str = "id",
) -> Image.Image:
    """Renders a 2x-supersampled PIL illustration for `(browser, step_index)`.

    `browser`: `'chromium'` (steps 0..3) or `'firefox'` (steps 0..2).
    """
    ss = 2
    w, h = max(240, int(width)) * ss, max(120, int(height)) * ss
    is_id = str(lang or "").lower().startswith("id")
    is_ff = str(browser or "").lower() == "firefox"
    accent = (251, 146, 60) if is_ff else (56, 189, 248)  # Firefox orange vs JPD cyan

    im = Image.new("RGBA", (w, h), (13, 19, 32, 255))
    draw = ImageDraw.Draw(im, "RGBA")

    # Subtle ambient top-left glow
    draw.ellipse((-40 * ss, -60 * ss, 200 * ss, 130 * ss), fill=(*accent, 22))
    draw.ellipse((w - 180 * ss, h - 120 * ss, w + 60 * ss, h + 60 * ss), fill=(99, 102, 241, 20))

    f_bold = _load_font(11.5 * ss, bold=True)
    f_reg = _load_font(10.5 * ss)
    f_small = _load_font(9.5 * ss)
    f_mono = _load_font(10 * ss, mono=True)
    f_badge = _load_font(10.5 * ss, bold=True)

    if not is_ff:
        # CHROMIUM STEPS (0..3)
        tab_lbl = "Ekstensi" if is_id else "Extensions"
        if step_index == 0:
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "chrome://extensions", tab_lbl, ss=ss, highlight_url=True, accent=accent
            )
            # Hint pills showing other Chromium addresses
            y_mid = cy1 + 18 * ss
            draw.text(
                (cx1 + 8 * ss, y_mid),
                "Atau ketik sesuai browser kamu:" if is_id else "Or type for your browser:",
                fill=(165, 186, 214, 230),
                font=f_reg,
            )
            urls = ("edge://extensions", "brave://extensions", "opera://extensions")
            px = cx1 + 8 * ss
            py = y_mid + 24 * ss
            for u in urls:
                bb = draw.textbbox((0, 0), u, font=f_mono)
                pw = (bb[2] - bb[0]) + 18 * ss
                draw.rounded_rectangle(
                    (px, py, px + pw, py + 24 * ss),
                    radius=8 * ss,
                    fill=(28, 40, 66, 240),
                    outline=(56, 189, 248, 110),
                    width=max(1, ss),
                )
                draw.text((px + 9 * ss, py + 5 * ss), u, fill=(186, 230, 253, 255), font=f_mono)
                px += pw + 8 * ss
            _draw_step_badge(draw, cx2 - 22 * ss, cy1 + 4 * ss, 11 * ss, "1", f_badge)

        elif step_index == 1:
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "chrome://extensions", tab_lbl, ss=ss, accent=accent
            )
            # Extensions header bar inside page
            hdr_y2 = cy1 + 36 * ss
            draw.rounded_rectangle(
                (cx1, cy1, cx2, hdr_y2),
                radius=8 * ss,
                fill=(26, 36, 58, 255),
                outline=(120, 150, 195, 65),
                width=max(1, ss),
            )
            draw.text((cx1 + 12 * ss, cy1 + 10 * ss), tab_lbl, fill=(235, 243, 255, 255), font=f_bold)

            # Right side: Developer mode label + ON toggle switch with glow
            dev_lbl = "Mode pengembang" if is_id else "Developer mode"
            bb = draw.textbbox((0, 0), dev_lbl, font=f_bold)
            dw = bb[2] - bb[0]
            sw_x2 = cx2 - 12 * ss
            sw_x1 = sw_x2 - 34 * ss
            sw_y1 = cy1 + 9 * ss
            sw_y2 = cy1 + 27 * ss
            box_x1 = sw_x1 - dw - 16 * ss
            _draw_glow_box(draw, (box_x1, cy1 + 4 * ss, sw_x2 + 6 * ss, hdr_y2 - 4 * ss), radius=8 * ss, color=accent, ss=ss)
            draw.text((box_x1 + 8 * ss, cy1 + 10 * ss), dev_lbl, fill=(186, 230, 253, 255), font=f_bold)
            draw.rounded_rectangle((sw_x1, sw_y1, sw_x2, sw_y2), radius=9 * ss, fill=(56, 189, 248, 255))
            knob_r = 7 * ss
            draw.ellipse((sw_x2 - 2 * ss - knob_r * 2, sw_y1 + 2 * ss, sw_x2 - 2 * ss, sw_y2 - 2 * ss), fill=(255, 255, 255, 255))

            # Subtle placeholder cards underneath
            for ci in range(2):
                kx1 = cx1 + ci * ((cx2 - cx1) // 2 + 6 * ss)
                kx2 = kx1 + (cx2 - cx1) // 2 - 6 * ss
                draw.rounded_rectangle(
                    (kx1, hdr_y2 + 10 * ss, kx2, cy2),
                    radius=8 * ss,
                    fill=(20, 29, 48, 210),
                    outline=(100, 130, 175, 50),
                    width=max(1, ss),
                )
            _draw_step_badge(draw, box_x1 - 14 * ss, cy1 + 18 * ss, 11 * ss, "2", f_badge)

        elif step_index == 2:
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "chrome://extensions", tab_lbl, ss=ss, accent=accent
            )
            # Top-left action button: Load unpacked
            btn_txt = "Muat yang belum dikemas" if is_id else "Load unpacked"
            bb = draw.textbbox((0, 0), btn_txt, font=f_bold)
            bw = (bb[2] - bb[0]) + 22 * ss
            bx1, by1, bx2, by2 = cx1 + 4 * ss, cy1 + 2 * ss, cx1 + 4 * ss + bw, cy1 + 28 * ss
            draw.rounded_rectangle((bx1, by1, bx2, by2), radius=7 * ss, fill=(32, 62, 98, 255))
            draw.text((bx1 + 11 * ss, by1 + 6 * ss), btn_txt, fill=(224, 244, 255, 255), font=f_bold)
            _draw_glow_box(draw, (bx1, by1, bx2, by2), radius=7 * ss, color=accent, ss=ss)

            # Arrow down into mini folder picker card
            ax = bx1 + 46 * ss
            draw.line((ax, by2 + 4 * ss, ax, by2 + 16 * ss), fill=(*accent, 230), width=max(2, ss))
            draw.polygon([(ax - 4 * ss, by2 + 13 * ss), (ax + 4 * ss, by2 + 13 * ss), (ax, by2 + 19 * ss)], fill=(*accent, 230))

            # Folder selection card
            fx1, fy1, fx2, fy2 = cx1 + 12 * ss, by2 + 22 * ss, cx2 - 12 * ss, cy2 - 2 * ss
            draw.rounded_rectangle(
                (fx1, fy1, fx2, fy2),
                radius=9 * ss,
                fill=(22, 33, 55, 255),
                outline=(56, 189, 248, 120),
                width=max(1, ss),
            )
            # Folder icon
            icx1, icy1 = fx1 + 14 * ss, fy1 + 12 * ss
            draw.rounded_rectangle((icx1, icy1 + 4 * ss, icx1 + 26 * ss, icy1 + 22 * ss), radius=3 * ss, fill=(250, 204, 21, 235))
            draw.rounded_rectangle((icx1, icy1 + 1 * ss, icx1 + 12 * ss, icy1 + 7 * ss), radius=2 * ss, fill=(250, 204, 21, 235))
            draw.text((icx1 + 36 * ss, icy1 + 2 * ss), "extensions \\ extension-chromium", fill=(235, 245, 255, 255), font=f_mono)
            draw.text(
                (icx1 + 36 * ss, icy1 + 19 * ss),
                "Pilih folder ini lalu klik 'Select Folder'" if is_id else "Pick this folder and click 'Select Folder'",
                fill=(155, 182, 214, 230),
                font=f_small,
            )
            _draw_step_badge(draw, bx2 + 18 * ss, (by1 + by2) // 2, 11 * ss, "3", f_badge)

        else:
            # Step 3 (4th step): Pin JPD icon to toolbar
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "https://youtube.com/watch?v=...", "YouTube", ss=ss, highlight_puzzle=True, accent=accent
            )
            # Dropdown extensions menu under puzzle icon
            mx2 = cx2 + 4 * ss
            mx1 = mx2 - 245 * ss
            my1 = cy1 - 2 * ss
            my2 = cy2 - 4 * ss
            draw.rounded_rectangle(
                (mx1, my1, mx2, my2),
                radius=10 * ss,
                fill=(24, 35, 58, 255),
                outline=(120, 158, 210, 125),
                width=max(1, ss),
            )
            draw.text((mx1 + 12 * ss, my1 + 9 * ss), "Ekstensi" if is_id else "Extensions", fill=(165, 188, 216, 230), font=f_small)
            # Row for Just Press Download
            ry1, ry2 = my1 + 30 * ss, my1 + 64 * ss
            draw.rounded_rectangle((mx1 + 8 * ss, ry1, mx2 - 8 * ss, ry2), radius=7 * ss, fill=(32, 52, 86, 255))
            # JPD square badge
            draw.rounded_rectangle((mx1 + 15 * ss, ry1 + 7 * ss, mx1 + 35 * ss, ry1 + 27 * ss), radius=5 * ss, fill=(56, 189, 248, 255))
            draw.text((mx1 + 43 * ss, ry1 + 9 * ss), "Just Press Download", fill=(240, 247, 255, 255), font=f_bold)
            # Pin pill on right with glow
            pin_x2 = mx2 - 14 * ss
            pin_x1 = pin_x2 - 44 * ss
            pin_y1, pin_y2 = ry1 + 7 * ss, ry2 - 7 * ss
            draw.rounded_rectangle((pin_x1, pin_y1, pin_x2, pin_y2), radius=6 * ss, fill=(56, 189, 248, 55))
            _draw_glow_box(draw, (pin_x1, pin_y1, pin_x2, pin_y2), radius=6 * ss, color=accent, ss=ss)
            draw.text((pin_x1 + 9 * ss, pin_y1 + 3 * ss), "PIN", fill=(186, 230, 253, 255), font=f_small)
            draw.text(
                (cx1 + 8 * ss, cy1 + 26 * ss),
                "Siap dipakai!\nKlik ikon JPD kapan saja." if is_id else "Ready to use!\nClick JPD icon anytime.",
                fill=(185, 210, 238, 230),
                font=f_reg,
            )
            _draw_step_badge(draw, mx1 - 16 * ss, (ry1 + ry2) // 2, 11 * ss, "4", f_badge)
    else:
        # FIREFOX STEPS (0..2)
        tab_lbl = "Firefox Debugging"
        if step_index == 0:
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "about:debugging#/runtime/this-firefox", tab_lbl, ss=ss, highlight_url=True, accent=accent
            )
            draw.rounded_rectangle(
                (cx1 + 8 * ss, cy1 + 12 * ss, cx2 - 8 * ss, cy2 - 8 * ss),
                radius=9 * ss,
                fill=(22, 31, 50, 240),
                outline=(251, 146, 60, 95),
                width=max(1, ss),
            )
            draw.text(
                (cx1 + 22 * ss, cy1 + 24 * ss),
                "Buka tab baru di Firefox, lalu tempel alamat di atas." if is_id else "Open a new tab in Firefox and paste the address above.",
                fill=(235, 242, 255, 245),
                font=f_bold,
            )
            draw.text(
                (cx1 + 22 * ss, cy1 + 48 * ss),
                "Tips: Klik tombol 'Salin URL' di bawah biar tidak salah ketik." if is_id else "Tip: Use the 'Copy URL' button below to avoid typos.",
                fill=(170, 192, 220, 220),
                font=f_small,
            )
            _draw_step_badge(draw, cx2 - 22 * ss, cy1 + 4 * ss, 11 * ss, "1", f_badge, bg=(251, 146, 60, 255))

        elif step_index == 1:
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "about:debugging#/runtime/this-firefox", tab_lbl, ss=ss, accent=accent
            )
            # Left sidebar + main panel
            sb_x2 = cx1 + 108 * ss
            draw.rounded_rectangle((cx1, cy1, sb_x2, cy2), radius=8 * ss, fill=(19, 27, 45, 235))
            draw.rounded_rectangle((cx1 + 6 * ss, cy1 + 12 * ss, sb_x2 - 6 * ss, cy1 + 36 * ss), radius=6 * ss, fill=(251, 146, 60, 45))
            draw.text((cx1 + 14 * ss, cy1 + 18 * ss), "This Firefox", fill=(254, 215, 170, 255), font=f_small)

            # Main right area: Temporary Extensions card + highlighted button
            mx1 = sb_x2 + 12 * ss
            draw.rounded_rectangle(
                (mx1, cy1, cx2, cy2),
                radius=8 * ss,
                fill=(24, 34, 56, 255),
                outline=(120, 150, 195, 70),
                width=max(1, ss),
            )
            draw.text((mx1 + 14 * ss, cy1 + 12 * ss), "Temporary Extensions", fill=(235, 243, 255, 255), font=f_bold)
            btn_lbl = "Load Temporary Add-on..."
            bb = draw.textbbox((0, 0), btn_lbl, font=f_bold)
            bw = (bb[2] - bb[0]) + 22 * ss
            bx1, by1, bx2, by2 = mx1 + 14 * ss, cy1 + 42 * ss, mx1 + 14 * ss + bw, cy1 + 70 * ss
            draw.rounded_rectangle((bx1, by1, bx2, by2), radius=7 * ss, fill=(84, 52, 32, 255))
            draw.text((bx1 + 11 * ss, by1 + 7 * ss), btn_lbl, fill=(255, 237, 213, 255), font=f_bold)
            _draw_glow_box(draw, (bx1, by1, bx2, by2), radius=7 * ss, color=accent, ss=ss)
            _draw_step_badge(draw, bx2 + 18 * ss, (by1 + by2) // 2, 11 * ss, "2", f_badge, bg=(251, 146, 60, 255))

        else:
            cx1, cy1, cx2, cy2 = _draw_browser_shell(
                draw, w, h, "about:debugging#/runtime/this-firefox", tab_lbl, ss=ss, accent=accent
            )
            # File picker mockup highlighting manifest.json
            fx1, fy1, fx2, fy2 = cx1 + 16 * ss, cy1 + 6 * ss, cx2 - 16 * ss, cy2 - 4 * ss
            draw.rounded_rectangle(
                (fx1, fy1, fx2, fy2),
                radius=10 * ss,
                fill=(22, 32, 54, 255),
                outline=(251, 146, 60, 130),
                width=max(1, ss),
            )
            draw.text((fx1 + 14 * ss, fy1 + 10 * ss), "extensions \\ extension-firefox", fill=(175, 198, 226, 235), font=f_mono)
            # Highlighted file row: manifest.json
            ry1, ry2 = fy1 + 34 * ss, fy1 + 66 * ss
            draw.rounded_rectangle((fx1 + 12 * ss, ry1, fx2 - 12 * ss, ry2), radius=7 * ss, fill=(76, 48, 30, 235))
            _draw_glow_box(draw, (fx1 + 12 * ss, ry1, fx2 - 12 * ss, ry2), radius=7 * ss, color=accent, ss=ss)
            draw.text((fx1 + 24 * ss, ry1 + 9 * ss), "manifest.json", fill=(255, 243, 226, 255), font=f_mono)
            draw.text(
                (fx2 - 120 * ss, ry1 + 10 * ss),
                "Klik -> Open" if is_id else "Select -> Open",
                fill=(254, 215, 170, 255),
                font=f_small,
            )
            _draw_step_badge(draw, fx2 - 8 * ss, fy1 + 10 * ss, 11 * ss, "3", f_badge, bg=(251, 146, 60, 255))

    return im.resize((w // ss, h // ss), Image.Resampling.LANCZOS)
