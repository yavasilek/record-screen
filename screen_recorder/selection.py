from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

from .config import MIN_REGION_SIZE


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    width: int
    height: int


def normalize_region(start_x: int, start_y: int, end_x: int, end_y: int) -> Region:
    x = min(start_x, end_x)
    y = min(start_y, end_y)
    return Region(x=x, y=y, width=abs(end_x - start_x), height=abs(end_y - start_y))


def is_valid_region(region: Region, min_size: int = MIN_REGION_SIZE) -> bool:
    return region.width >= min_size and region.height >= min_size


def desktop_bounds(root, *, primary: bool = False) -> Region:
    if sys.platform == "win32":
        metric = ctypes.windll.user32.GetSystemMetrics
        if primary:
            return Region(0, 0, metric(0), metric(1))
        return Region(*(metric(index) for index in (76, 77, 78, 79)))
    return Region(0, 0, root.winfo_screenwidth(), root.winfo_screenheight())


def select_region(parent=None) -> Region | None:
    import tkinter as tk

    result: Region | None = None
    start_x = 0
    start_y = 0
    rect_id: int | None = None

    root = tk.Toplevel(parent) if parent is not None else tk.Tk()
    root.withdraw()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.48)
    bounds = desktop_bounds(root)
    # A bare negative offset in Tk is relative to the right/bottom edge.
    root.geometry(f"{bounds.width}x{bounds.height}+{bounds.x}+{bounds.y}")
    root.configure(cursor="crosshair", background="black")

    canvas = tk.Canvas(root, background="black", highlightthickness=0)
    canvas.pack(fill=tk.BOTH, expand=True)
    label = canvas.create_text(
        -bounds.x + desktop_bounds(root, primary=True).width // 2, 48 - bounds.y,
        text="Выделите область мышью     ·     Esc для отмены",
        fill="white", font=("Segoe UI", 16, "bold"),
    )

    def on_press(event: tk.Event) -> None:
        nonlocal start_x, start_y, rect_id
        start_x = event.x_root
        start_y = event.y_root
        if rect_id is not None:
            canvas.delete(rect_id)
        rect_id = canvas.create_rectangle(
            event.x,
            event.y,
            event.x,
            event.y,
            outline="#00aaff",
            width=3,
            fill="#3aa0ff",
            stipple="gray25",
        )

    def on_drag(event: tk.Event) -> None:
        if rect_id is None:
            return
        canvas.coords(
            rect_id,
            start_x - bounds.x,
            start_y - bounds.y,
            event.x_root - bounds.x,
            event.y_root - bounds.y,
        )
        area = normalize_region(start_x, start_y, event.x_root, event.y_root)
        canvas.itemconfigure(label, text=f"{area.width // 2 * 2} × {area.height // 2 * 2}     ·     Esc для отмены")
        canvas.tag_raise(label)

    def on_release(event: tk.Event) -> None:
        nonlocal result
        if rect_id is None:
            return
        region = normalize_region(start_x, start_y, event.x_root, event.y_root)
        if is_valid_region(region):
            result = region
        root.destroy()

    def cancel(_event: tk.Event | None = None) -> None:
        root.destroy()

    root.bind("<Escape>", cancel)
    root.bind("<Button-3>", cancel)
    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)

    root.deiconify()
    root.lift()
    root.focus_force()
    root.wait_window()
    return result

