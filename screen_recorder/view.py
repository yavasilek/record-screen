"""Tk widgets and visual styling. All callbacks run on the Tk thread."""

from __future__ import annotations

from tkinter import ttk
import tkinter as tk

from .settings import FRAME_RATES, AppSettings
from .tray import _create_icon_image

BACKGROUND = "#10131A"
PANEL = "#1A202C"
SURFACE = "#272F40"
TEXT = "#F1F5FC"
MUTED = "#A6B2C7"
LINE = "#323C50"
ACCENT = "#D93650"
GREEN = "#5CDEB5"
AMBER = "#F6BF78"
RED = "#FF8090"

WINDOW_WIDTH = 916
WINDOW_HEIGHT = 554
WINDOW_MIN_WIDTH = 820
WINDOW_MIN_HEIGHT = 506

TRAY_LABELS = {
    "none": "Не скрывать в трей",
    "close": "При закрытии",
    "minimize": "При сворачивании",
    "close_and_minimize": "При закрытии и сворачивании",
}


def shortcut_label(value: str) -> str:
    return " + ".join(k.upper() if len(k) < 2 or k.startswith("f") else k.title() for k in value.split("+"))


def set_enabled(widget, enabled: bool) -> None:
    widget.state(["!disabled" if enabled else "disabled"])


class RecorderView:
    def __init__(self, root, app, settings: AppSettings) -> None:
        from PIL import ImageTk

        self.root = root
        self.app = app
        self.dialog = None
        self.controls = []
        self.system_audio = tk.BooleanVar(root, settings.system_audio)
        self.microphone = tk.BooleanVar(root, settings.microphone)
        self.show_cursor = tk.BooleanVar(root, settings.show_cursor)
        self.fps = tk.IntVar(root, settings.fps)
        root.title("Запись экрана")
        root.configure(bg=BACKGROUND)
        available_w = max(640, root.winfo_screenwidth() - 24)
        available_h = max(440, root.winfo_screenheight() - 84)
        scale = min(root.winfo_fpixels("1i") / 96, available_w / WINDOW_MIN_WIDTH, available_h / WINDOW_MIN_HEIGHT)
        self.px = lambda n: max(1, round(n * scale))
        p = self.px
        root.geometry(f"{min(available_w, p(WINDOW_WIDTH))}x{min(available_h, p(WINDOW_HEIGHT))}")
        root.minsize(p(WINDOW_MIN_WIDTH), p(WINDOW_MIN_HEIGHT))
        self._style()
        image = _create_icon_image()
        self.icon = ImageTk.PhotoImage(image, master=root)
        self.logo = ImageTk.PhotoImage(image.resize((p(34), p(34))), master=root)
        root.iconphoto(True, self.icon)
        outer = tk.Frame(root, bg=BACKGROUND, padx=p(22), pady=p(14))
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg=BACKGROUND)
        header.pack(fill="x", pady=(0, p(15)))
        self.label(header, image=self.logo).pack(side="left", padx=(0, p(11)))
        self.label(header, "Запись экрана", 23, bold=True).pack(side="left")
        self.preferences = self.button(header, "Настройки", app.open_settings)
        self.preferences.pack(side="right")
        self.controls.append(self.preferences)
        self.shortcut = self.label(header, shortcut_label(settings.hotkey), 14, MUTED)
        self.shortcut.pack(side="right", padx=p(18))

        footer = tk.Frame(outer, bg=BACKGROUND)
        footer.pack(side="bottom", fill="x", pady=(p(10), 0))
        self.more = self.button(footer, "Подробнее", app.show_details, "Link")
        self.space = self.label(footer, "", 13, MUTED)
        self.space.pack(side="right")
        self.message = self.label(footer, "", 14, MUTED, anchor="w", width=1)
        self.message.pack(side="left", fill="x", expand=True)

        main = tk.Frame(outer, bg=BACKGROUND)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=56, uniform="group")
        main.columnconfigure(1, weight=44, uniform="group")
        main.rowconfigure(0, weight=1)
        self._capture(self._panel(main, 0))
        self._history(self._panel(main, 1))

    def font(self, size, bold=False):
        return "Segoe UI", -self.px(size), "bold" if bold else "normal"

    def label(self, parent, text="", size=15, color=TEXT, bold=False, **kwargs):
        return tk.Label(parent, text=text, font=self.font(size, bold), bg=parent["bg"], fg=color,
                        bd=0, padx=0, pady=0, **kwargs)

    def button(self, parent, text, command, style="Secondary"):
        return ttk.Button(parent, text=text, command=command, style=f"{style}.TButton", cursor="hand2")

    def _panel(self, main, column):
        p = self.px
        panel = tk.Frame(main, bg=PANEL, highlightthickness=1, highlightbackground=LINE,
                         padx=p(20), pady=p(18))
        panel.grid(row=0, column=column, sticky="nsew", padx=(0, p(14)) if column == 0 else 0)
        return panel

    def _style(self):
        from PIL import Image, ImageDraw, ImageTk

        p = self.px
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=self.font(14), background=PANEL, foreground=TEXT,
                        focuscolor=MUTED, bordercolor=LINE, lightcolor=PANEL, darkcolor=PANEL)
        for name, bg, hover, fg, padding in (
            ("Secondary", SURFACE, "#35435B", TEXT, (13, 8)),
            ("Link", PANEL, SURFACE, "#A8C8FF", (6, 5)),
            ("Record", ACCENT, "#B82C44", "white", (14, 12)),
            ("Stop", "#A62740", "#8D1E34", "white", (14, 12)),
        ):
            key = name + ".TButton"
            primary = name in ("Record", "Stop")
            style.configure(key, background=bg, foreground=fg, padding=tuple(map(p, padding)),
                            borderwidth=0, relief="flat", width=1 if primary else -1,
                            font=self.font(17 if primary else 14, primary))
            style.map(key, background=[("disabled", "#232B39"), ("pressed", LINE), ("active", hover)],
                      foreground=[("disabled", "#8490A5")])
        # Use the native checkbutton focus, keyboard navigation and state handling.
        self.switches = []
        for selected in (False, True):
            switch = Image.new("RGBA", (156, 72))
            draw = ImageDraw.Draw(switch)
            draw.rounded_rectangle((0, 0, 127, 71), radius=36, fill=GREEN if selected else "#526077")
            x = 66 if selected else 10
            draw.ellipse((x, 10, x + 51, 61), fill="#123D36" if selected else TEXT)
            self.switches.append(ImageTk.PhotoImage(
                switch.resize((p(39), p(18)), Image.Resampling.LANCZOS), master=self.root
            ))
        indicator = f"Switch{self.switches[0]}.indicator"
        style.element_create(indicator, "image", self.switches[0], ("selected", self.switches[1]))
        style.layout("TCheckbutton", [
            (indicator, {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "children": [("Checkbutton.label", {"sticky": "w"})]}),
        ])
        style.configure("TCheckbutton", background=PANEL, foreground=TEXT, padding=0, font=self.font(14))
        style.map("TCheckbutton", background=[("active", PANEL)], foreground=[("disabled", MUTED)],
                  focuscolor=[("focus", MUTED), ("!focus", PANEL)])
        for key in ("TCombobox", "TEntry"):
            style.configure(key, fieldbackground=SURFACE, background=SURFACE, arrowcolor=TEXT,
                            padding=p(6), foreground=TEXT, insertcolor=TEXT, bordercolor=LINE)
            style.map(key, fieldbackground=[("readonly", SURFACE)], foreground=[("disabled", MUTED), ("readonly", TEXT)],
                      selectbackground=[("readonly", SURFACE)], selectforeground=[("readonly", TEXT)],
                      background=[("active", LINE)])
        self.root.option_add("*TCombobox*Listbox.background", SURFACE)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.font", self.font(14))
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                        rowheight=p(40), borderwidth=0, font=self.font(14))
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.map("Treeview", background=[("selected", "#2B405F")], foreground=[("selected", "#EDF5FF")])

    def _capture(self, parent):
        p = self.px
        self.start = self.button(parent, "Начать запись", self.app.toggle_recording, "Record")
        self.start.pack(side="bottom", fill="x", pady=(p(12), 0))
        self.sources = tk.Frame(parent, bg=PANEL)
        self.sources.pack(side="bottom", fill="x")
        for i, (name, var) in enumerate((("Звук системы", self.system_audio),
                                        ("Микрофон", self.microphone), ("Курсор", self.show_cursor))):
            self.sources.columnconfigure(i, weight=1)
            check = ttk.Checkbutton(self.sources, text=name, variable=var, cursor="hand2",
                                    command=self.app.save_capture_options)
            check.grid(row=0, column=i, sticky=("w", "", "e")[i])
            self.controls.append(check)

        top = tk.Frame(parent, bg=PANEL)
        top.pack(fill="x")
        self.status = self.label(top, "●   Подготовка", 15, AMBER, bold=True)
        self.status.pack(side="left")
        self.rate = ttk.Combobox(top, textvariable=self.fps, values=FRAME_RATES,
                                 state="readonly", width=3, font=self.font(14))
        self.rate.pack(side="right")
        self.rate.bind("<<ComboboxSelected>>", lambda _: self.app.save_capture_options())
        self.controls.append(self.rate)
        self.label(top, "Кадров/с", 13, MUTED).pack(side="right", padx=p(8))
        self.timer = self.label(parent, "00:00:00")
        self.timer.configure(font=("Segoe UI Semibold", -p(54)))
        self.timer.pack(fill="x", expand=True, pady=(p(6), p(10)))
        tk.Frame(parent, bg=LINE, height=1).pack(fill="x")
        area = tk.Frame(parent, bg=PANEL)
        area.pack(fill="x", expand=True)
        self.label(area, "Область захвата", 16, bold=True).pack(anchor="w")
        self.area = self.label(area, "При старте выделите область мышью", 14, MUTED)
        self.area.pack(anchor="w", pady=(p(3), p(12)))
        choices = tk.Frame(area, bg=PANEL)
        choices.pack(fill="x")
        for i, (text, callback) in enumerate((("Выбрать область", self.app.select_area),
                                               ("Основной экран", self.app.full_screen))):
            choices.columnconfigure(i, weight=1, uniform="choice")
            control = self.button(choices, text, callback)
            control.grid(row=0, column=i, sticky="ew", padx=(0, p(8)) if not i else 0)
            self.controls.append(control)

    def _history(self, parent):
        p = self.px
        title = tk.Frame(parent, bg=PANEL)
        title.pack(fill="x", pady=(0, p(10)))
        self.label(title, "Последние записи", 17, bold=True).pack(side="left")
        self.button(title, "Обновить", self.app.refresh_recordings, "Link").pack(side="right")
        bottom = tk.Frame(parent, bg=PANEL)
        bottom.pack(side="bottom", fill="x", pady=(p(12), 0))
        self.open = self.button(bottom, "Открыть", self.app.open_selected)
        self.open.pack(side="left", fill="x", expand=True)
        self.folder = self.button(bottom, "Папка записей", self.app.open_folder)
        self.folder.pack(side="right", fill="x", expand=True, padx=(p(8), 0))

        self.file_name = self.label(parent, "", 13, MUTED, anchor="w", width=1)
        self.file_name.pack(side="bottom", fill="x", pady=(p(10), 0))
        self.list_area = tk.Frame(parent, bg=PANEL, highlightbackground=LINE, highlightthickness=1)
        self.list_area.pack(fill="both", expand=True)
        self.videos = ttk.Treeview(self.list_area, columns=("date", "size"), show="", selectmode="browse", height=4)
        self.videos.column("date", width=p(150), minwidth=p(124))
        self.videos.column("size", width=p(92), anchor="e", stretch=False)
        self.videos.bind("<<TreeviewSelect>>", lambda _: self.app.selection_changed())
        self.videos.bind("<Double-1>", lambda event: self.app.open_selected() if self.videos.identify_row(event.y) else None)
        self.videos.bind("<Return>", lambda _: self.app.open_selected())
        self.scroll = ttk.Scrollbar(self.list_area, command=self.videos.yview)
        self.videos.configure(yscrollcommand=self.scroll.set)
        self.empty = tk.Frame(self.list_area, bg=PANEL)
        icon = tk.Canvas(self.empty, width=p(54), height=p(44), bg=PANEL, highlightthickness=0)
        icon.pack(pady=(0, p(12)))
        icon.create_rectangle(p(3), p(4), p(50), p(38), outline="#73849F", width=p(2))
        icon.create_polygon(p(22), p(13), p(22), p(29), p(35), p(21), fill="#93ACCE")
        self.label(self.empty, "Записей пока нет", 16, bold=True).pack()
        self.label(self.empty, "Готовые MP4 появятся здесь", 14, MUTED).pack(pady=(p(5), 0))
        self.empty.place(relx=.5, rely=.5, anchor="center")
        set_enabled(self.open, False)

    def show_videos(self, files, selected):
        self.videos.delete(*self.videos.get_children())
        if not files:
            self.videos.pack_forget()
            self.scroll.pack_forget()
            self.empty.place(relx=.5, rely=.5, anchor="center")
        else:
            self.empty.place_forget()
            if len(files) > 5:
                self.scroll.pack(side="right", fill="y")
            else:
                self.scroll.pack_forget()
            self.videos.pack(fill="both", expand=True)
            current = "0"
            for i, file in enumerate(files):
                self.videos.insert("", "end", iid=str(i), values=(f"  {file.date_text}", f"{file.size_text}   "))
                if file.path == selected:
                    current = str(i)
            self.videos.selection_set(current)
            self.videos.focus(current)
            self.videos.see(current)
        set_enabled(self.open, bool(files))

    def show_settings(self, settings: AppSettings, save):
        p = self.px
        window = self.dialog = tk.Toplevel(self.root)
        window.title("Настройки")
        window.transient(self.root)
        window.configure(bg=PANEL, padx=p(22), pady=p(20))
        window.resizable(False, False)
        self.label(window, "Старт и остановка записи", 16, bold=True).pack(anchor="w")
        entry = ttk.Entry(window, font=self.font(15), width=36)
        entry.insert(0, settings.hotkey)
        entry.pack(fill="x", pady=(p(8), p(5)))
        self.label(window, "Например, ctrl+alt+r или F9", 13, MUTED).pack(anchor="w")
        self.label(window, "Скрывать в трей", 16, bold=True).pack(anchor="w", pady=(p(20), p(8)))
        combo = ttk.Combobox(window, state="readonly", values=list(TRAY_LABELS.values()), font=self.font(15))
        combo.set(TRAY_LABELS[settings.tray_behavior])
        combo.pack(fill="x")
        error = self.label(window, "", 14, RED, justify="left", wraplength=p(310))
        error.pack(anchor="w", pady=p(10))

        def cancel(*_):
            self.dialog = None
            window.destroy()

        def apply(*_):
            try:
                save(entry.get(), list(TRAY_LABELS)[combo.current()])
            except (OSError, ValueError, RuntimeError) as exc:
                error.configure(text=str(exc))
                return
            cancel()

        self.button(window, "Сохранить", apply, "Record").pack(fill="x")
        window.protocol("WM_DELETE_WINDOW", cancel)
        window.bind("<Escape>", cancel)
        window.bind("<Return>", apply)
        window.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - window.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - window.winfo_height()) // 2
        window.geometry(f"+{x}+{y}")
        window.grab_set()
        entry.focus_set()
        entry.selection_range(0, "end")
