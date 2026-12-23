from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any


class TrayController:
    def __init__(
        self,
        on_show: Callable[[], None],
        on_exit: Callable[[], None],
        on_stop: Callable[[], None],
        on_ready: Callable[[], None],
        on_failure: Callable[[], None],
    ) -> None:
        self.on_show = on_show
        self.on_exit = on_exit
        self.on_stop = on_stop
        self.on_ready = on_ready
        self.on_failure = on_failure
        self.icon: Any | None = None
        self.thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self.icon is not None

    def show(self, recording: bool = False) -> None:
        if self.icon is not None:
            return

        import pystray

        items = [pystray.MenuItem("Показать", self._show_window, default=True)]
        if recording:
            items.append(pystray.MenuItem("Остановить и сохранить", self._stop_recording))
        items.append(pystray.MenuItem("Выход", self._exit_app))
        icon = pystray.Icon(
            "RecordScreen",
            _create_icon_image(),
            "Идёт запись экрана" if recording else "Запись экрана",
            menu=pystray.Menu(*items),
        )
        def setup(current):
            if self.icon is not current:
                current.stop()
                return
            try:
                current.visible = True
                self.on_ready()
            except Exception:
                current.stop()

        def run():
            try:
                icon.run(setup=setup)
            finally:
                if self.icon is icon:
                    self.icon = None
                    self.on_failure()

        self.icon = icon
        self.thread = threading.Thread(target=run, name="record-screen-tray", daemon=True)
        self.thread.start()

    def hide(self) -> None:
        if self.icon is None:
            return
        icon = self.icon
        self.icon = None
        try:
            icon.stop()
        finally:
            self.thread = None

    def stop(self) -> None:
        self.hide()

    def _show_window(self, icon: object | None = None, item: object | None = None) -> None:
        self.on_show()

    def _exit_app(self, icon: object | None = None, item: object | None = None) -> None:
        self.on_exit()

    def _stop_recording(self, icon: object, item: object) -> None:
        self.on_stop()


def _create_icon_image() -> object:
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), radius=15, fill="#F14B61")
    draw.rounded_rectangle((10, 15, 53, 47), radius=7, outline="white", width=4)
    draw.ellipse((24, 24, 39, 39), fill="white")
    return image
