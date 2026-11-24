"""Comprehensive unit tests for GlassTableView (Phase 4).
Validates row insertion, deletion, selection, keyboard navigation,
Treeview compatibility, progress parsing, and empty state.
"""

import os
import sys
import tkinter as tk
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from idm_gui.glass_table import GlassTableView, extract_ext_label, extract_source_host
from idm_gui.theme import THEME


def test_glass_table_crud_and_selection():
    """Verify 4-column insert, item update, exists, delete, Retry click, and multi-selection."""
    root = tk.Tk()
    root.geometry("920x520+20+20")
    try:
        retried = []
        table = GlassTableView(root, on_retry_click=lambda tid: retried.append(tid))
        table.pack(fill=tk.BOTH, expand=True)
        assert tuple(table.columns_keys) == ("name", "status", "size", "speed")
        assert table.row_height == 60
        assert table.HEADER_HEIGHT == 34

        # 1. Insert 4-column rows with Stage C metadata
        t1 = table.insert(
            "",
            "end",
            iid="task_1",
            values=("video.mp4", "Completed", "120 MB", "—"),
            tags=("completed",),
            meta={"url": "https://downloads.example.com/v.mp4", "pct": 100.0},
        )
        t2 = table.insert(
            "",
            "end",
            iid="task_2",
            values=("archive.zip", "Downloading", "500 MB", "12.0 MB/s"),
            tags=("downloading",),
            meta={"url": "https://cdn.example.com/z.zip", "pct": 45.0, "eta_text": "~22 s left"},
        )
        t3 = table.insert(
            "",
            "end",
            iid="task_3",
            values=("corrupted_bundle.tar.gz", "Failed", "80.0 MB", "—"),
            tags=("failed",),
            meta={"url": "https://cdn.example.com/c.tar.gz", "pct": 11.9},
        )
        assert t1 == "task_1"
        assert t2 == "task_2"
        assert t3 == "task_3"
        assert table.exists("task_1") is True
        assert table.exists("task_2") is True
        assert table.exists("task_99") is False

        # 2. Get children & extension/host extraction (no emojis, clean domain)
        children = table.get_children()
        assert children == ("task_1", "task_2", "task_3")
        assert extract_ext_label("corrupted_bundle.tar.gz") == "GZ"
        assert extract_source_host("https://downloads.example.com/path/v.mp4") == "downloads.example.com"

        # 3. Read item values (4-column contract: name, status, size, speed)
        vals = table.item("task_1", "values")
        assert vals[0] == "video.mp4"
        assert vals[1] == "Completed"
        assert vals[2] == "120 MB"

        # 4. Update item values + meta pct/eta
        table.item(
            "task_2",
            values=("archive.zip", "Downloading", "500 MB", "15.0 MB/s"),
            meta={"url": "https://cdn.example.com/z.zip", "pct": 55.0, "eta_text": "~15 s left"},
        )
        assert table.item("task_2", "values")[3] == "15.0 MB/s"
        assert table.item("task_2", "meta")["pct"] == 55.0

        # 5. Render & click Retry pill on Failed row
        root.update()
        table._responsive_fit_columns()
        table._render_viewport()
        assert "task_3" in table._retry_bounds
        rx1, ry1, rx2, ry2 = table._retry_bounds["task_3"]
        ev_retry = tk.Event()
        ev_retry.x = (rx1 + rx2) // 2
        ev_retry.y = (ry1 + ry2) // 2
        table._on_click(ev_retry)
        assert retried == ["task_3"]

        # 6. Responsive 840x500 column width fit check (vw=532 -> name=232 >= 150, status=112, size=84, speed=104)
        w840 = table.compute_column_widths(532)
        assert w840["status"] == 112
        assert w840["size"] == 84
        assert w840["speed"] == 104
        assert w840["name"] >= 150
        assert sum(w840.values()) == 532

        # 7. Selection
        table.selection_set("task_1")
        assert table.selection() == ("task_1",)

        table.selection_add("task_2")
        assert set(table.selection()) == {"task_1", "task_2"}

        table.selection_remove("task_1")
        assert table.selection() == ("task_2",)

        table.selection_clear()
        assert table.selection() == ()

        # 8. Delete
        table.delete("task_1")
        assert table.exists("task_1") is False
        assert table.get_children() == ("task_2", "task_3")
    finally:
        root.destroy()


def test_glass_table_url_tooltip_all_statuses():
    """Verify URL hover tooltip renders for Downloading, Failed, Queued, Paused, and Completed rows."""
    root = tk.Tk()
    root.geometry("920x520+20+20")
    try:
        table = GlassTableView(root)
        table.pack(fill=tk.BOTH, expand=True)
        rows = [
            ("dl_id", "movie.mp4", "Downloading", "10 MB", "5 MB/s", "downloading", "https://cdn.example.org/movie.mp4", 40.0),
            ("q_id", "doc.pdf", "Queued", "2 MB", "—", "queued", "https://cdn.example.org/doc.pdf", 0.0),
            ("p_id", "os.iso", "Paused", "1 GB", "—", "paused", "https://cdn.example.org/os.iso", 68.0),
            ("f_id", "pkg.tar.gz", "Failed", "80 MB", "—", "failed", "https://cdn.example.org/pkg.tar.gz", 11.9),
            ("c_id", "app.exe", "Completed", "20 MB", "—", "completed", "https://cdn.example.org/app.exe", 100.0),
        ]
        for iid, fn, st, sz, sp, tag, url, pct in rows:
            table.insert("", "end", iid=iid, values=(fn, st, sz, sp), tags=(tag,), meta={"url": url, "pct": pct})
        root.update()
        table._responsive_fit_columns()
        table._render_viewport()

        for idx, (iid, _fn, _st, _sz, _sp, _tag, url, _pct) in enumerate(rows):
            ev = tk.Event()
            ev.x = 120
            ev.y = idx * table.row_height + 40
            ev.x_root = 200
            ev.y_root = 200 + ev.y
            table._on_mouse_move(ev)
            assert table._url_tooltip_win is not None, f"Tooltip missing for status {iid}"
            assert url in table._hover_tip_key
    finally:
        root.destroy()


def test_glass_table_keyboard_navigation():
    """Verify Up, Down, Home, End, Ctrl+A keyboard navigation."""
    root = tk.Tk()
    root.withdraw()
    try:
        table = GlassTableView(root)
        table.pack()

        for i in range(5):
            table.insert("", "end", iid=f"row_{i}", values=(f"file_{i}.txt", "Paused", "1 MB", "—"), meta={"pct": 0.0})

        # Select all
        event = tk.Event()
        table._on_key_select_all(event)
        assert len(table.selection()) == 5

        # Single select first
        table.selection_set("row_0")
        assert table.selection() == ("row_0",)

        # Move Down
        table._on_key_down(event)
        assert table.selection() == ("row_1",)

        # Move Down again
        table._on_key_down(event)
        assert table.selection() == ("row_2",)

        # Move Up
        table._on_key_up(event)
        assert table.selection() == ("row_1",)

        # Jump End
        table._on_key_end(event)
        assert table.selection() == ("row_4",)

        # Jump Home
        table._on_key_home(event)
        assert table.selection() == ("row_0",)
    finally:
        root.destroy()


def test_glass_table_headings_and_columns():
    """Verify heading title update and column width adjustments."""
    root = tk.Tk()
    root.withdraw()
    try:
        table = GlassTableView(root)
        table.heading("name", text="File Name")
        assert table._col_config["name"]["title"] == "File Name"

        table.column("status", width=145)
        assert table._col_config["status"]["width"] == 145
    finally:
        root.destroy()


def test_glass_table_empty_state_button_and_container_clearance():
    """Verify empty state renders once with clickable button and TactileTableContainer inset clears rounded corners."""
    import math
    from idm_gui.app import TactileTableContainer
    from idm_gui.theme import RADIUS_LG

    root = tk.Tk()
    root.geometry("900x520+50+50")
    root.withdraw()
    try:
        clicked = []
        container = TactileTableContainer(root, r=RADIUS_LG)
        container.pack(fill=tk.BOTH, expand=True)
        table = GlassTableView(container.inner_frame, on_add_url_click=lambda: clicked.append(True))
        table.pack(fill=tk.BOTH, expand=True)
        root.update()
        container._redraw()
        table._render_viewport()

        # Verify inner_frame corner is strictly inside the rounded arc of radius r
        x_pad, y_pad = container.coords(container.win_id)
        r = container.r
        dist_from_arc_center = math.hypot(r - x_pad, r - y_pad)
        assert dist_from_arc_center <= (r - 2), f"Inner frame overlaps rounded corner: pad=({x_pad},{y_pad}), r={r}"

        # Verify empty state rendered and button click triggers callback
        assert len(table.viewport.find_withtag("empty_state")) > 0
        assert table._empty_btn_bounds is not None
        bx1, by1, bx2, by2 = table._empty_btn_bounds
        ev = tk.Event()
        ev.x = (bx1 + bx2) // 2
        ev.y = (by1 + by2) // 2
        table._on_click(ev)
        assert clicked == [True]
    finally:
        root.destroy()
