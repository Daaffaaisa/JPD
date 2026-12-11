"""Two-pass HD PIL visual illustrations for the Step-by-Step Extension Guide.

Rendering architecture for razor-sharp 1080p, 2K (150%), and 4K (200%) quality:
- Pass 1 (4x SSAA Shapes): All curves, rounded cards, glowing callout rings, toggles,
  arrows, folder icons, and numbered badge circles are drawn at 4x physical resolution
  and downsampled with Lanczos to exact physical pixels `(width, height)`.
- Pass 2 (Native 1:1 Text): All typography is drawn directly onto the final native
  physical-pixel image using DPI-scaled FreeType sizes so text is never blurred by
  resampling filters.
"""

from __future__ import annotations

import os
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _load_font(size_px: float, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    if mono:
        candidates = ("consolab.ttf" if bold else "consola.ttf", "lucon.ttf", "cour.ttf")
    elif bold:
        candidates = ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf")
    else:
        candidates = ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")
    px = max(9, int(round(size_px)))
    for fname in candidates:
        fp = os.path.join(win_fonts, fname)
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=px)
            except Exception:
                pass
        try:
            return ImageFont.truetype(fname, size=px)
        except Exception:
            pass
    return ImageFont.load_default()


def _text_wh(font: Any, text: str) -> tuple[int, int]:
    try:
        bb = font.getbbox(text)
        return max(1, int(bb[2] - bb[0])), max(1, int(bb[3] - bb[1]))
    except Exception:
        return (len(text) * 7, 12)


def _draw_centered_text(draw: ImageDraw.ImageDraw, cx: float, cy: float, text: str, font: Any, fill: tuple[int, ...]) -> None:
    bb = draw.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    draw.text((round(cx - tw / 2 - bb[0]), round(cy - th / 2 - bb[1])), text, fill=fill, font=font)


def _draw_left_vcenter_text(draw: ImageDraw.ImageDraw, x: float, cy: float, text: str, font: Any, fill: tuple[int, ...]) -> None:
    bb = draw.textbbox((0, 0), text, font=font)
    th = bb[3] - bb[1]
    draw.text((round(x - bb[0]), round(cy - th / 2 - bb[1])), text, fill=fill, font=font)


def _draw_glow_box(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    radius: float,
    *,
    color: tuple[int, int, int],
    u: float,
) -> None:
    x1, y1, x2, y2 = box
    for expand, alpha in ((4.5, 42), (2.5, 95), (1.0, 195)):
        e = expand * u
        draw.rounded_rectangle(
            (x1 - e, y1 - e, x2 + e, y2 + e),
            radius=radius + e,
            outline=(*color, alpha),
            width=max(1, int(round(u))),
        )
    draw.rounded_rectangle(box, radius=radius, outline=(*color, 255), width=max(2, int(round(1.5 * u))))


def render_extension_step_image(
    browser: str,
    step_index: int,
    *,
    width: int = 526,
    height: int = 214,
    lang: str = "id",
    scale: float = 1.0,
    chromium_url: str = "chrome://extensions",
) -> Image.Image:
    """Renders a razor-sharp two-pass (4x-SSAA shapes + native 1:1 text) step illustration."""
    phys_w = max(240, int(round(width)))
    phys_h = max(120, int(round(height)))
    s = max(0.75, float(scale or 1.0))
    # Derive effective layout scale from both explicit DPI scale and target pixel size
    eff_s = max(s, phys_w / 526.0)
    ss = 4
    w_hi, h_hi = phys_w * ss, phys_h * ss
    u = eff_s * ss  # 1 logical px in 4x supersampled space

    def sc(v: float) -> float:
        return v * eff_s

    def hi(v: float) -> float:
        return v * ss

    is_id = str(lang or "").lower().startswith("id")
    is_ff = str(browser or "").lower() == "firefox"
    accent = (251, 146, 60) if is_ff else (56, 189, 248)
    badge_bg = (251, 146, 60, 255) if is_ff else (56, 189, 248, 255)
    badge_fg = (12, 18, 34, 255)

    # Native 1:1 physical-pixel fonts (drawn AFTER downscaling so text has zero blur!)
    f_tab = _load_font(11 * eff_s, bold=True)
    f_url = _load_font(11.5 * eff_s, mono=True, bold=False)
    f_url_bold = _load_font(11.5 * eff_s, mono=True, bold=True)
    f_bold = _load_font(12 * eff_s, bold=True)
    f_reg = _load_font(11 * eff_s)
    f_small = _load_font(10.5 * eff_s)
    f_mono = _load_font(11 * eff_s, mono=True)
    f_badge = _load_font(11 * eff_s, bold=True)

    # --- PASS 1: 4x SSAA Shapes Layer ---
    im_hi = Image.new("RGBA", (w_hi, h_hi), (13, 19, 32, 255))
    d_hi = ImageDraw.Draw(im_hi, "RGBA")

    # Subtle ambient glow orbs
    d_hi.ellipse((-40 * u, -60 * u, 210 * u, 130 * u), fill=(*accent, 22))
    d_hi.ellipse((w_hi - 190 * u, h_hi - 125 * u, w_hi + 60 * u, h_hi + 60 * u), fill=(99, 102, 241, 20))

    # Browser frame geometry (in physical 1:1 coords, multiplied by ss for Pass 1)
    pad = sc(12)
    bx1, by1, bx2, by2 = pad, pad, phys_w - pad, phys_h - pad
    tab_h = sc(26)
    nav_y1 = by1 + tab_h
    nav_h = sc(30)
    cx1, cy1, cx2, cy2 = bx1 + sc(12), nav_y1 + nav_h + sc(10), bx2 - sc(12), by2 - sc(12)

    # Browser window background
    d_hi.rounded_rectangle(
        (hi(bx1), hi(by1), hi(bx2), hi(by2)),
        radius=12 * u,
        fill=(18, 25, 42, 255),
        outline=(110, 148, 200, 95),
        width=max(2, int(round(u))),
    )
    # Top tab bar
    d_hi.rounded_rectangle((hi(bx1) + u, hi(by1) + u, hi(bx2) - u, hi(by1 + tab_h)), radius=11 * u, fill=(13, 19, 33, 255))
    d_hi.rectangle((hi(bx1) + u, hi(by1 + tab_h * 0.5), hi(bx2) - u, hi(by1 + tab_h)), fill=(13, 19, 33, 255))
    for idx, col in enumerate(((248, 113, 113, 195), (251, 191, 36, 195), (52, 211, 153, 195))):
        dx = hi(bx1 + sc(14 + idx * 11))
        dy = hi(by1 + tab_h * 0.5)
        dr = 3.3 * u
        d_hi.ellipse((dx - dr, dy - dr, dx + dr, dy + dr), fill=col)

    # Active tab pill
    tx1, ty1, tx2, ty2 = bx1 + sc(52), by1 + sc(5), bx1 + sc(196), by1 + tab_h
    d_hi.rounded_rectangle((hi(tx1), hi(ty1), hi(tx2), hi(ty2 + sc(2))), radius=7 * u, fill=(24, 34, 56, 255))

    # Address bar
    d_hi.rectangle((hi(bx1) + u, hi(nav_y1), hi(bx2) - u, hi(nav_y1 + nav_h)), fill=(24, 34, 56, 255))
    d_hi.line((hi(bx1) + u, hi(nav_y1 + nav_h), hi(bx2) - u, hi(nav_y1 + nav_h)), fill=(110, 148, 200, 68), width=max(1, int(round(u))))

    ux1, uy1, ux2, uy2 = bx1 + sc(18), nav_y1 + sc(5), bx2 - sc(58), nav_y1 + nav_h - sc(5)
    highlight_url = (not is_ff and step_index == 0) or (is_ff and step_index == 0)
    highlight_puzzle = (not is_ff and step_index >= 3)

    d_hi.rounded_rectangle(
        (hi(ux1), hi(uy1), hi(ux2), hi(uy2)),
        radius=9 * u,
        fill=(14, 21, 36, 255),
        outline=(*accent, 215) if highlight_url else (120, 150, 195, 78),
        width=max(2, int(round(u))),
    )
    if highlight_url:
        _draw_glow_box(d_hi, (hi(ux1), hi(uy1), hi(ux2), hi(uy2)), radius=9 * u, color=accent, u=u)

    # Puzzle button
    px1, py1, px2, py2 = bx2 - sc(44), nav_y1 + sc(6), bx2 - sc(22), nav_y1 + nav_h - sc(6)
    d_hi.rounded_rectangle(
        (hi(px1), hi(py1), hi(px2), hi(py2)),
        radius=5 * u,
        fill=(38, 56, 88, 255) if highlight_puzzle else (30, 42, 68, 230),
        outline=(*accent, 255) if highlight_puzzle else (130, 160, 205, 90),
        width=max(2, int(round(u))),
    )
    pcx, pcy = hi((px1 + px2) * 0.5), hi((py1 + py2) * 0.5)
    pr = 4 * u
    d_hi.rounded_rectangle((pcx - pr, pcy - pr, pcx + pr, pcy + pr), radius=2 * u, fill=(*accent, 245))
    if highlight_puzzle:
        _draw_glow_box(d_hi, (hi(px1), hi(py1), hi(px2), hi(py2)), radius=5 * u, color=accent, u=u)

    # Collect Pass 2 text draws as callables `(draw_phys) -> None`
    text_ops: list[Any] = []

    def add_badge(cx_p: float, cy_p: float, label: str) -> None:
        r_hi = 11 * u
        d_hi.ellipse(
            (hi(cx_p) - r_hi, hi(cy_p) - r_hi, hi(cx_p) + r_hi, hi(cy_p) + r_hi),
            fill=badge_bg,
            outline=(255, 255, 255, 200),
            width=max(2, int(round(1.2 * u))),
        )
        text_ops.append(lambda dp, _x=cx_p, _y=cy_p, _t=label: _draw_centered_text(dp, _x, _y, _t, f_badge, badge_fg))

    # Browser header text (tab + URL)
    tab_lbl = ("Firefox Debugging" if is_ff else ("YouTube" if step_index >= 3 else ("Ekstensi" if is_id else "Extensions")))
    url_str = (
        "about:debugging#/runtime/this-firefox"
        if is_ff
        else ("https://youtube.com/watch?v=..." if step_index >= 3 else (chromium_url or "chrome://extensions"))
    )
    text_ops.append(lambda dp: _draw_left_vcenter_text(dp, tx1 + sc(10), (ty1 + ty2) * 0.5, tab_lbl, f_tab, (228, 238, 252, 245)))
    text_ops.append(
        lambda dp: _draw_left_vcenter_text(
            dp,
            ux1 + sc(10),
            (uy1 + uy2) * 0.5,
            url_str,
            f_url_bold if highlight_url else f_url,
            (196, 234, 255, 255) if highlight_url else (178, 198, 226, 220),
        )
    )

    if not is_ff:
        page_lbl = "Ekstensi" if is_id else "Extensions"
        if step_index == 0:
            y_mid = cy1 + sc(18)
            hint_str = "Atau ketik sesuai browser kamu:" if is_id else "Or type for your browser:"
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(8), y_mid, hint_str, f_reg, (172, 194, 222, 235)))
            urls = ("edge://extensions", "brave://extensions", "opera://extensions")
            px = cx1 + sc(8)
            py = y_mid + sc(18)
            pill_h = sc(26)
            for u_txt in urls:
                tw, _ = _text_wh(f_mono, u_txt)
                pw = tw + sc(18)
                d_hi.rounded_rectangle(
                    (hi(px), hi(py), hi(px + pw), hi(py + pill_h)),
                    radius=8 * u,
                    fill=(28, 40, 66, 245),
                    outline=(56, 189, 248, 125),
                    width=max(2, int(round(u))),
                )
                text_ops.append(lambda dp, _x=px + sc(9), _y=py + pill_h * 0.5, _t=u_txt: _draw_left_vcenter_text(dp, _x, _y, _t, f_mono, (192, 232, 255, 255)))
                px += pw + sc(8)
            add_badge(cx2 - sc(20), cy1 + sc(14), "1")

        elif step_index == 1:
            hdr_y2 = cy1 + sc(38)
            d_hi.rounded_rectangle(
                (hi(cx1), hi(cy1), hi(cx2), hi(hdr_y2)),
                radius=8 * u,
                fill=(26, 36, 58, 255),
                outline=(120, 150, 195, 68),
                width=max(2, int(round(u))),
            )
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(12), (cy1 + hdr_y2) * 0.5, page_lbl, f_bold, (238, 245, 255, 255)))

            dev_lbl = "Mode pengembang" if is_id else "Developer mode"
            dw, _ = _text_wh(f_bold, dev_lbl)
            sw_x2 = cx2 - sc(12)
            sw_x1 = sw_x2 - sc(34)
            sw_y1 = cy1 + sc(10)
            sw_y2 = hdr_y2 - sc(10)
            box_x1 = sw_x1 - dw - sc(16)
            _draw_glow_box(d_hi, (hi(box_x1), hi(cy1 + sc(4)), hi(sw_x2 + sc(6)), hi(hdr_y2 - sc(4))), radius=8 * u, color=accent, u=u)
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, box_x1 + sc(8), (cy1 + hdr_y2) * 0.5, dev_lbl, f_bold, (196, 234, 255, 255)))

            d_hi.rounded_rectangle((hi(sw_x1), hi(sw_y1), hi(sw_x2), hi(sw_y2)), radius=9 * u, fill=(56, 189, 248, 255))
            knob_d = (sw_y2 - sw_y1) - sc(4)
            d_hi.ellipse(
                (hi(sw_x2 - sc(2) - knob_d), hi(sw_y1 + sc(2)), hi(sw_x2 - sc(2)), hi(sw_y2 - sc(2))),
                fill=(255, 255, 255, 255),
            )
            for ci in range(2):
                kx1 = cx1 + ci * ((cx2 - cx1) * 0.5 + sc(6))
                kx2 = kx1 + (cx2 - cx1) * 0.5 - sc(6)
                d_hi.rounded_rectangle(
                    (hi(kx1), hi(hdr_y2 + sc(10)), hi(kx2), hi(cy2)),
                    radius=8 * u,
                    fill=(20, 29, 48, 215),
                    outline=(100, 130, 175, 52),
                    width=max(2, int(round(u))),
                )
            add_badge(box_x1 - sc(16), (cy1 + hdr_y2) * 0.5, "2")

        elif step_index == 2:
            btn_txt = "Muat yang belum dikemas" if is_id else "Load unpacked"
            tw, _ = _text_wh(f_bold, btn_txt)
            bw = tw + sc(22)
            lbx1, lby1, lbx2, lby2 = cx1 + sc(4), cy1 + sc(2), cx1 + sc(4) + bw, cy1 + sc(30)
            d_hi.rounded_rectangle((hi(lbx1), hi(lby1), hi(lbx2), hi(lby2)), radius=7 * u, fill=(32, 62, 98, 255))
            _draw_glow_box(d_hi, (hi(lbx1), hi(lby1), hi(lbx2), hi(lby2)), radius=7 * u, color=accent, u=u)
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, lbx1 + sc(11), (lby1 + lby2) * 0.5, btn_txt, f_bold, (232, 246, 255, 255)))

            ax = lbx1 + sc(46)
            d_hi.line((hi(ax), hi(lby2 + sc(4)), hi(ax), hi(lby2 + sc(17))), fill=(*accent, 235), width=max(2, int(round(1.5 * u))))
            d_hi.polygon(
                [(hi(ax - sc(4)), hi(lby2 + sc(13))), (hi(ax + sc(4)), hi(lby2 + sc(13))), (hi(ax), hi(lby2 + sc(19)))],
                fill=(*accent, 235),
            )

            fx1, fy1, fx2, fy2 = cx1 + sc(10), lby2 + sc(22), cx2 - sc(10), cy2 - sc(2)
            d_hi.rounded_rectangle(
                (hi(fx1), hi(fy1), hi(fx2), hi(fy2)),
                radius=9 * u,
                fill=(22, 33, 55, 255),
                outline=(56, 189, 248, 128),
                width=max(2, int(round(u))),
            )
            icx1, icy1 = fx1 + sc(14), (fy1 + fy2) * 0.5 - sc(11)
            d_hi.rounded_rectangle((hi(icx1), hi(icy1 + sc(4)), hi(icx1 + sc(26)), hi(icy1 + sc(22))), radius=3 * u, fill=(250, 204, 21, 240))
            d_hi.rounded_rectangle((hi(icx1), hi(icy1), hi(icx1 + sc(12)), hi(icy1 + sc(7))), radius=2 * u, fill=(250, 204, 21, 240))
            sub_str = "Pilih folder ini lalu klik 'Select Folder'" if is_id else "Pick this folder and click 'Select Folder'"
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, icx1 + sc(36), icy1 + sc(6), "extensions \\ extension-chromium", f_mono, (238, 246, 255, 255)))
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, icx1 + sc(36), icy1 + sc(21), sub_str, f_small, (162, 188, 220, 235)))
            add_badge(lbx2 + sc(18), (lby1 + lby2) * 0.5, "3")

        else:
            mx2 = cx2 + sc(4)
            mx1 = mx2 - sc(258)
            my1, my2 = cy1 - sc(2), cy2 - sc(4)
            d_hi.rounded_rectangle(
                (hi(mx1), hi(my1), hi(mx2), hi(my2)),
                radius=10 * u,
                fill=(24, 35, 58, 255),
                outline=(120, 158, 210, 130),
                width=max(2, int(round(u))),
            )
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, mx1 + sc(12), my1 + sc(14), page_lbl, f_small, (168, 192, 220, 235)))
            ry1, ry2 = my1 + sc(30), my1 + sc(66)
            d_hi.rounded_rectangle((hi(mx1 + sc(8)), hi(ry1), hi(mx2 - sc(8)), hi(ry2)), radius=7 * u, fill=(32, 52, 86, 255))
            d_hi.rounded_rectangle((hi(mx1 + sc(15)), hi(ry1 + sc(8)), hi(mx1 + sc(35)), hi(ry1 + sc(28))), radius=5 * u, fill=(56, 189, 248, 255))
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, mx1 + sc(43), (ry1 + ry2) * 0.5, "Just Press Download", f_bold, (242, 248, 255, 255)))

            pin_x2 = mx2 - sc(14)
            pin_x1 = pin_x2 - sc(42)
            pin_y1, pin_y2 = ry1 + sc(7), ry2 - sc(7)
            d_hi.rounded_rectangle((hi(pin_x1), hi(pin_y1), hi(pin_x2), hi(pin_y2)), radius=6 * u, fill=(56, 189, 248, 58))
            _draw_glow_box(d_hi, (hi(pin_x1), hi(pin_y1), hi(pin_x2), hi(pin_y2)), radius=6 * u, color=accent, u=u)
            text_ops.append(lambda dp: _draw_centered_text(dp, (pin_x1 + pin_x2) * 0.5, (pin_y1 + pin_y2) * 0.5, "PIN", f_small, (196, 234, 255, 255)))

            done1 = "Siap dipakai!" if is_id else "Ready to use!"
            done2 = "Klik ikon JPD kapan saja." if is_id else "Click JPD icon anytime."
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(8), cy1 + sc(34), done1, f_bold, (226, 240, 255, 245)))
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(8), cy1 + sc(54), done2, f_small, (172, 198, 226, 235)))
            add_badge(mx1 - sc(18), (ry1 + ry2) * 0.5, "4")
    else:
        if step_index == 0:
            d_hi.rounded_rectangle(
                (hi(cx1 + sc(8)), hi(cy1 + sc(10)), hi(cx2 - sc(8)), hi(cy2 - sc(8))),
                radius=9 * u,
                fill=(22, 31, 50, 242),
                outline=(251, 146, 60, 100),
                width=max(2, int(round(u))),
            )
            l1 = "Buka tab baru di Firefox, lalu tempel alamat di atas." if is_id else "Open a new tab in Firefox and paste the address above."
            l2 = "Tips: Klik tombol 'Salin URL' di atas biar tidak salah ketik." if is_id else "Tip: Use 'Copy URL' above to avoid typos."
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(22), cy1 + sc(34), l1, f_bold, (238, 244, 255, 250)))
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(22), cy1 + sc(58), l2, f_small, (178, 198, 224, 230)))
            add_badge(cx2 - sc(20), cy1 + sc(12), "1")

        elif step_index == 1:
            sb_x2 = cx1 + sc(108)
            d_hi.rounded_rectangle((hi(cx1), hi(cy1), hi(sb_x2), hi(cy2)), radius=8 * u, fill=(19, 27, 45, 240))
            d_hi.rounded_rectangle((hi(cx1 + sc(6)), hi(cy1 + sc(12)), hi(sb_x2 - sc(6)), hi(cy1 + sc(38))), radius=6 * u, fill=(251, 146, 60, 48))
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, cx1 + sc(14), cy1 + sc(25), "This Firefox", f_small, (254, 215, 170, 255)))

            mx1 = sb_x2 + sc(12)
            d_hi.rounded_rectangle(
                (hi(mx1), hi(cy1), hi(cx2), hi(cy2)),
                radius=8 * u,
                fill=(24, 34, 56, 255),
                outline=(120, 150, 195, 72),
                width=max(2, int(round(u))),
            )
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, mx1 + sc(14), cy1 + sc(20), "Temporary Extensions", f_bold, (238, 245, 255, 255)))
            btn_lbl = "Load Temporary Add-on..."
            tw, _ = _text_wh(f_bold, btn_lbl)
            bw = tw + sc(22)
            fbx1, fby1, fbx2, fby2 = mx1 + sc(14), cy1 + sc(42), mx1 + sc(14) + bw, cy1 + sc(72)
            d_hi.rounded_rectangle((hi(fbx1), hi(fby1), hi(fbx2), hi(fby2)), radius=7 * u, fill=(84, 52, 32, 255))
            _draw_glow_box(d_hi, (hi(fbx1), hi(fby1), hi(fbx2), hi(fby2)), radius=7 * u, color=accent, u=u)
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, fbx1 + sc(11), (fby1 + fby2) * 0.5, btn_lbl, f_bold, (255, 240, 218, 255)))
            add_badge(fbx2 + sc(18), (fby1 + fby2) * 0.5, "2")

        else:
            fx1, fy1, fx2, fy2 = cx1 + sc(14), cy1 + sc(6), cx2 - sc(14), cy2 - sc(4)
            d_hi.rounded_rectangle(
                (hi(fx1), hi(fy1), hi(fx2), hi(fy2)),
                radius=10 * u,
                fill=(22, 32, 54, 255),
                outline=(251, 146, 60, 135),
                width=max(2, int(round(u))),
            )
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, fx1 + sc(14), fy1 + sc(18), "extensions \\ extension-firefox", f_mono, (182, 204, 232, 240)))
            ry1, ry2 = fy1 + sc(36), fy1 + sc(70)
            d_hi.rounded_rectangle((hi(fx1 + sc(12)), hi(ry1), hi(fx2 - sc(12)), hi(ry2)), radius=7 * u, fill=(76, 48, 30, 240))
            _draw_glow_box(d_hi, (hi(fx1 + sc(12)), hi(ry1), hi(fx2 - sc(12)), hi(ry2)), radius=7 * u, color=accent, u=u)
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, fx1 + sc(24), (ry1 + ry2) * 0.5, "manifest.json", f_mono, (255, 245, 230, 255)))
            sel_txt = "Klik -> Open" if is_id else "Select -> Open"
            tw_s, _ = _text_wh(f_small, sel_txt)
            text_ops.append(lambda dp: _draw_left_vcenter_text(dp, fx2 - sc(22) - tw_s, (ry1 + ry2) * 0.5, sel_txt, f_small, (254, 215, 170, 255)))
            add_badge(fx2 - sc(10), fy1 + sc(10), "3")

    # Downsample 4x SSAA shapes to exact physical pixel grid
    im_phys = im_hi.resize((phys_w, phys_h), Image.Resampling.LANCZOS)

    # --- PASS 2: Draw ALL Typography Crisp at Exact 1:1 Physical Pixels ---
    d_phys = ImageDraw.Draw(im_phys, "RGBA")
    for op in text_ops:
        op(d_phys)

    return im_phys
