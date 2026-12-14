"""Read the English fuel warning from the LarpCity window's private backing pixmap."""
import io
import os
import re
import secrets
import subprocess
import threading
import time

WARNING = re.compile(r"\bfuel\s+critically\s+low\b", re.IGNORECASE)


def warning_in_image(image):
    from PIL import Image, ImageOps
    # HUD lettering is small. Preserve 1080p and bound work on larger screens.
    image.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
    gray = ImageOps.grayscale(image)
    if gray.getextrema()[1] - gray.getextrema()[0] < 12:
        raise ValueError("Game surface unavailable")
    data = io.BytesIO()
    # The shipping HUD uses light lettering over a translucent plate. Isolate
    # the glyphs so Tesseract does not discard a dark box on a brighter scene.
    threshold = max(150, int(gray.getextrema()[1] * .77))
    gray.point(lambda value: 0 if value >= threshold else 255).save(data, format="PPM")
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11"],
        input=data.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=4, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    return bool(WARNING.search(result.stdout.decode("utf-8", "replace")))


class GameSurface:
    def __init__(self, xid=None):
        self.xid = xid
        self.connection = None
        self.window = None

    def close(self):
        if self.connection is not None:
            self.connection.close()
        self.connection = self.window = None

    def attach(self):
        from Xlib import display
        from Xlib.ext import composite

        if not self.xid:
            raise ValueError("Game presenter unavailable")
        connection = self.connection = display.Display()
        if not connection.has_extension("Composite"):
            raise ValueError("Window capture unavailable")
        connection.composite_query_version()
        # The adapter supplies only a visible window owned by the game process.
        # Verify its identity on this display before requesting its backing pixmap.
        window = connection.create_resource_object("window", self.xid)
        classes = {part.lower() for part in (window.get_wm_class() or ())}
        title = (window.get_wm_name() or "").lower()
        if not (classes.intersection({"larp", "larp.exe"}) or " | larpcity " in title
                or title.startswith("grand theft auto vi")):
            raise ValueError("Game presenter unavailable")
        self.window = window
        self.window.composite_redirect_window(composite.RedirectAutomatic)
        connection.sync()

    def warning(self):
        from PIL import Image
        from Xlib import X
        if self.window is None:
            self.attach()
        if self.window.get_attributes().map_state != X.IsViewable:
            raise ValueError("Game presenter hidden")
        pixmap = self.window.composite_name_window_pixmap()
        try:
            geo = pixmap.get_geometry()
            if not (320 <= geo.width <= 7680 and 200 <= geo.height <= 4320 and geo.depth in (24, 32)):
                raise ValueError("Unsupported game surface")
            pixels = pixmap.get_image(0, 0, geo.width, geo.height, X.ZPixmap, 0xffffffff)
            if pixels is None or len(pixels.data) != geo.width * geo.height * 4:
                raise ValueError("Unsupported game pixel format")
            image = Image.frombytes("RGB", (geo.width, geo.height), pixels.data, "raw", "BGRX")
        finally:
            pixmap.free()
        return warning_in_image(image)


class FuelMonitor:
    """One background read across all opted-in tabs. GPS never waits for OCR."""
    def __init__(self, reader=None):
        self.reader = reader
        self.lock = threading.Lock()
        self.car = None
        self.busy = False
        self.epoch = 0
        self.last_request = 0
        self.last_seen = 0
        self.warning = None
        self.status = "waiting"

    def select(self, car):
        if self.car != car:
            self.car = car
            self.epoch += 1
            self.warning = None
            self.last_seen = self.last_request = 0
            self.status = "starting" if car else "waiting"

    def stop(self):
        with self.lock:
            self.select(None)

    def observe(self, car, xid=None):
        with self.lock:
            self.select((car,xid) if car else None)
            now = time.monotonic()
            if self.warning and now-self.last_seen > 180:
                self.warning = None
            self.last_request = now
            if car and not self.busy:
                self.busy = True
                threading.Thread(target=self.watch, args=(self.epoch,xid), daemon=True).start()
            return {"fuelSensor": self.status, "fuelWarning": self.warning}

    def watch(self, epoch, xid):
        surface = GameSurface(xid)
        try:
            while True:
                with self.lock:
                    if epoch != self.epoch or time.monotonic()-self.last_request >= 2:
                        return
                try:
                    seen = (self.reader or surface.warning)()
                except Exception:
                    # A hidden or destroyed window and missing optional tools are
                    # normal. Keep the position stream live and allow reattachment.
                    surface.close()
                    seen = None
                with self.lock:
                    if epoch != self.epoch:
                        return
                    self.status = "unavailable" if seen is None else "watching"
                    if seen:
                        self.warning = self.warning or secrets.token_hex(12)
                        self.last_seen = time.monotonic()
                time.sleep(1.25 if seen is not None else 3)
        finally:
            try:
                surface.close()
            finally:
                with self.lock:
                    self.busy = False
