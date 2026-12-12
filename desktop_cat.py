"""
Desktop Cat - a little tuxedo cat that lives on your Windows desktop.

* Transparent, always on top, no window, no taskbar button, never steals focus.
* Clicks pass straight through everywhere except on the cat itself.
* Walks, runs, jumps, sits, plays, stretches, sleeps on the taskbar and chases your cursor.
* Climbs up and strolls along the tops of your open windows (and rides along when you move them).
* Click it, double-click it, drag it around and toss it.  Right-click for the menu.

Requires: Python 3.9+ and PySide6  (pip install PySide6)
"""
import json
import math
import os
import random
import sys
import time

from PySide6.QtCore import Qt, QTimer, QPoint, QRect, QSettings
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QFont, QGuiApplication,
                           QIcon, QPainter, QPainterPath, QPen, QPixmap, QRegion, QTransform)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

APP_NAME = "DesktopCat"
FPS = 30
DT = 1.0 / FPS


def resource_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


# frame sequences (indices into the lists in cat_assets/frames.json)
IDLE_SEQ = [0, 9, 0, 7, 6, 5, 4, 3, 2, 3, 4, 5, 6, 7]       # standing, tail swishing
SIT_DOWN_SEQ = [6, 7, 8, 0]                                   # sit-down transition, ends on the sitting pose
SLEEP_SEQ = [0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5] + [6, 6, 6, 7, 7, 7] * 120   # lie down, curl up, breathe
STRETCH_SEQ = [3, 1, 2, 2, 1, 7]
PLAY_SEQ = [0, 1, 2, 3, 4, 5, 6, 5, 4, 3, 2, 1, 0, 7, 8, 8, 7]   # paw swipes, then a pounce crouch


# --------------------------------------------------------------------------- sprites
class Sprites:
    """Loads every animation frame, scaled, in both facing directions, with foot anchors."""

    def __init__(self, folder, scale):
        with open(os.path.join(folder, "frames.json"), encoding="utf-8") as f:
            meta = json.load(f)
        anchors = {}
        apath = os.path.join(folder, "anchors.json")
        if os.path.exists(apath):
            with open(apath, encoding="utf-8") as f:
                anchors = json.load(f)
        self.frames = {}   # name -> facing -> [(pixmap, anchor_x, anchor_y)]
        self.max_w = self.max_h = 1
        flip = QTransform().scale(-1, 1)
        for name, files in meta.items():
            right, left = [], []
            for fn in files:
                pm = QPixmap(os.path.join(folder, fn))
                if pm.isNull():
                    continue
                ax, ay = anchors.get(fn, (pm.width() // 2, pm.height()))
                if abs(scale - 1.0) > 1e-3:
                    pm = pm.scaled(max(1, round(pm.width() * scale)), max(1, round(pm.height() * scale)),
                                   Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                    ax, ay = ax * scale, ay * scale
                right.append((pm, ax, ay))
                left.append((pm.transformed(flip), pm.width() - ax, ay))
                self.max_w = max(self.max_w, pm.width())
                self.max_h = max(self.max_h, pm.height())
            self.frames[name] = {1: right, -1: left}
        # wall-climbing pose: the leaping frames turned nose-up, belly against the window edge
        if "jump" in self.frames:
            rot = QTransform().rotate(-90)
            right, left = [], []
            for pm, ax, ay in [self.frames["jump"][1][i] for i in (1, 2) if i < len(self.frames["jump"][1])]:
                r = pm.transformed(rot, Qt.SmoothTransformation)
                cx, cy = ay, r.height()                 # feet line touches the edge, tail at the bottom
                right.append((r, cx, cy))
                left.append((r.transformed(flip), r.width() - cx, cy))
                self.max_w = max(self.max_w, r.width())
                self.max_h = max(self.max_h, r.height())
            if right:
                self.frames["climb"] = {1: right, -1: left}

    def get(self, name, idx, facing):
        lst = self.frames[name][facing]
        return lst[idx % len(lst)]

    def count(self, name):
        return len(self.frames[name][1])


# --------------------------------------------------------------------------- window tops
class NoSurfaces:
    """Fallback for platforms where we can't see other windows."""

    def list(self):
        return []

    def rect_of(self, wid):
        return None


class WinSurfaces:
    """Lists visible top-level windows (top of the Z-order first) in Qt logical coordinates.

    Each entry is (hwnd, left, top, right, bottom, walkable).  Maximized / fullscreen windows are
    returned as non-walkable so they still hide the windows behind them.
    """
    SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                    "NotifyIconOverflowWindow", "Windows.UI.Core.CoreWindow"}

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u = ctypes.windll.user32
        try:
            self.dwm = ctypes.windll.dwmapi
        except Exception:
            self.dwm = None
        self.pid = os.getpid()
        self.EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.u.GetWindowLongW.restype = ctypes.c_long

    def _phys_rect(self, hwnd):
        ct, wt = self.ct, self.wt
        r = wt.RECT()
        if self.dwm is not None:
            try:   # DWMWA_EXTENDED_FRAME_BOUNDS: the visible frame, without invisible resize borders
                if self.dwm.DwmGetWindowAttribute(hwnd, 9, ct.byref(r), ct.sizeof(r)) == 0:
                    return r.left, r.top, r.right, r.bottom
            except Exception:
                pass
        if self.u.GetWindowRect(hwnd, ct.byref(r)):
            return r.left, r.top, r.right, r.bottom
        return None

    @staticmethod
    def _to_logical(l, t, r, b):
        """Win32 gives physical pixels; Qt works in logical ones (per-monitor scaling)."""
        cx, cy = (l + r) / 2, (t + b) / 2
        best = None
        for sc in QGuiApplication.screens():
            g, d = sc.geometry(), sc.devicePixelRatio()
            if g.x() <= cx < g.x() + g.width() * d and g.y() <= cy < g.y() + g.height() * d:
                best = (g, d)
                break
        if best is None:
            sc = QGuiApplication.primaryScreen()
            best = (sc.geometry(), sc.devicePixelRatio())
        g, d = best
        f = lambda v, o: o + (v - o) / d
        return f(l, g.x()), f(t, g.y()), f(r, g.x()), f(b, g.y())

    def _usable(self, hwnd):
        ct, wt, u = self.ct, self.wt, self.u
        if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
            return False
        pid = wt.DWORD()
        u.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if pid.value == self.pid:
            return False
        if u.GetWindowLongW(hwnd, -20) & 0x80:          # WS_EX_TOOLWINDOW
            return False
        if self.dwm is not None:
            cloaked = ct.c_int(0)
            try:   # hidden UWP apps / windows on other virtual desktops
                self.dwm.DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), ct.sizeof(cloaked))
                if cloaked.value:
                    return False
            except Exception:
                pass
        buf = ct.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, buf, 256)
        if buf.value in self.SKIP_CLASSES:
            return False
        return u.GetWindowTextLengthW(hwnd) > 0

    def _entry(self, hwnd):
        pr = self._phys_rect(hwnd)
        if pr is None:
            return None
        l, t, r, b = self._to_logical(*pr)
        if r - l < 120 or b - t < 60:
            return None
        walkable = not self.u.IsZoomed(hwnd)
        if walkable:   # fullscreen apps / videos cover a whole monitor
            for sc in QGuiApplication.screens():
                g = sc.geometry()
                if l <= g.left() + 2 and t <= g.top() + 2 and r >= g.right() - 2 and b >= g.bottom() - 2:
                    walkable = False
        return (int(hwnd), l, t, r, b, walkable)

    def list(self):
        out = []

        def cb(hwnd, _):
            try:
                if self._usable(hwnd):
                    e = self._entry(hwnd)
                    if e:
                        out.append(e)
            except Exception:
                pass
            return True
        self.u.EnumWindows(self.EnumProc(cb), 0)
        return out

    def rect_of(self, wid):
        hwnd = self.wt.HWND(wid)
        try:
            if not self.u.IsWindow(hwnd) or not self.u.IsWindowVisible(hwnd) or self.u.IsIconic(hwnd):
                return None
            return self._entry(hwnd)
        except Exception:
            return None


def default_surfaces():
    if sys.platform == "win32":
        try:
            return WinSurfaces()
        except Exception:
            pass
    return NoSurfaces()


# --------------------------------------------------------------------------- the cat
class DesktopCat(QWidget):
    SIZES = {"Small": 0.7, "Medium": 1.0, "Large": 1.35}

    GROUNDED = ("idle", "walk", "run", "sit", "sleep", "stretch", "play", "land", "chase", "purr", "goto")

    def __init__(self, surfaces=None):
        flags = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool |
                 Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.setWindowTitle("Desktop Cat")

        self.settings = QSettings(APP_NAME, APP_NAME)
        self.scale = float(self.settings.value("scale", 1.0))
        self.chase_enabled = self.settings.value("chase", "true") in (True, "true", "1")
        self.climb_enabled = self.settings.value("climb", "true") in (True, "true", "1")
        self.paused = False

        # other windows the cat can climb onto
        self.surface_src = surfaces or default_surfaces()
        self.surfaces = []                        # cached [(id, l, t, r, b, walkable)], top Z first
        self.on_win = None                        # (id, left, top) of the window we stand on
        self.goal = None                          # climbing plan
        self.refresh_surfaces()

        self.load_sprites()

        # world state ------------------------------------------------------
        geo = QGuiApplication.primaryScreen().availableGeometry()
        self.x = float(geo.center().x() + random.randint(-200, 200))
        self.y = float(geo.top() + 40)          # drops in from the top
        self.vx = self.vy = 0.0
        self.facing = random.choice((1, -1))
        self.energy = 80.0                       # 0..100, low energy -> sleepy

        # animation --------------------------------------------------------
        self.anim_name, self.anim_seq, self.anim_fps, self.anim_loop = "idle", [0], 6, True
        self.anim_t = 0.0
        self.override = None                     # (name, idx, until) - blinks, glances
        self.state = ""
        self.state_t = 0.0
        self.state_dur = 0.0
        self.next_state = None
        self.jump_v = (0.0, 0.0)
        self.chase_cooldown = 0.0

        # cursor tracking --------------------------------------------------
        self.cursor = QCursor.pos()
        self.cursor_speed = 0.0
        self.last_cursor_move = time.monotonic()

        # mouse interaction -----------------------------------------------
        self.press_global = None
        self.press_cat = None
        self.dragging = False
        self.drag_hist = []
        self.click_timer = QTimer(self)
        self.click_timer.setSingleShot(True)
        self.click_timer.timeout.connect(self.on_single_click)

        # speech / zzz bubble ---------------------------------------------
        self.bubble = None                       # (kind, text, until)
        self.hearts = []                         # [x, y, age]

        self._mask_key = None
        self._win_styled = False

        self.build_menu()
        self.build_tray()

        self.set_state("fall")
        self.place()

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(int(1000 / FPS))

        self.top_timer = QTimer(self)
        self.top_timer.timeout.connect(self.keep_on_top)
        self.top_timer.start(2000)

        self.surface_timer = QTimer(self)
        self.surface_timer.timeout.connect(self.refresh_surfaces)
        self.surface_timer.start(150)

    # ------------------------------------------------------------ setup helpers
    def load_sprites(self):
        self.sp = Sprites(resource_path("cat_assets"), self.scale)
        self.W = int(self.sp.max_w * 2.1) + 20
        self.H = int(self.sp.max_h + 70 * max(self.scale, 0.8))
        self.setFixedSize(self.W, self.H)
        self._mask_key = None
        s = self.scale
        self.g = 0.9 * s
        self.walk_speed = 1.7 * s
        self.run_speed = 5.2 * s

    def build_menu(self):
        m = QMenu()
        self.act_call = QAction("Call the cat", m, triggered=self.call_cat)
        self.act_sleep = QAction("Sleep / Wake up", m, triggered=self.toggle_sleep)
        self.act_pause = QAction("Pause", m)
        self.act_pause.setCheckable(True)
        self.act_pause.triggered.connect(self.toggle_pause)
        self.act_chase = QAction("Chase the cursor", m)
        self.act_chase.setCheckable(True)
        self.act_chase.setChecked(self.chase_enabled)
        self.act_chase.triggered.connect(self.toggle_chase)
        self.act_climb = QAction("Explore windows", m)
        self.act_climb.setCheckable(True)
        self.act_climb.setChecked(self.climb_enabled)
        self.act_climb.triggered.connect(self.toggle_climb)
        acts = [self.act_call, self.act_sleep, self.act_pause, self.act_chase]
        if not isinstance(self.surface_src, NoSurfaces):
            acts.append(self.act_climb)
        for a in acts:
            m.addAction(a)
        size_menu = m.addMenu("Size")
        grp = QActionGroup(size_menu)
        for label, val in self.SIZES.items():
            a = QAction(label, size_menu)
            a.setCheckable(True)
            a.setChecked(abs(val - self.scale) < 1e-3)
            a.triggered.connect(lambda _=False, v=val: self.set_scale(v))
            grp.addAction(a)
            size_menu.addAction(a)
        m.addSeparator()
        if sys.platform == "win32":
            self.act_autostart = QAction("Start with Windows", m)
            self.act_autostart.setCheckable(True)
            self.act_autostart.setChecked(self.autostart_enabled())
            self.act_autostart.triggered.connect(self.set_autostart)
            m.addAction(self.act_autostart)
        m.addAction(QAction("Quit", m, triggered=QApplication.instance().quit))
        self.menu = m

    def build_tray(self):
        self.tray = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            icon_path = resource_path("cat.ico")
            icon = QIcon(icon_path) if os.path.exists(icon_path) else QIcon(self.sp.get("idle", 0, 1)[0])
            self.tray = QSystemTrayIcon(icon, self)
            self.tray.setToolTip("Desktop Cat")
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(
                lambda r: self.call_cat() if r == QSystemTrayIcon.DoubleClick else None)
            self.tray.show()

    # ------------------------------------------------------------ Windows specifics
    def apply_win_styles(self):
        if sys.platform != "win32" or self._win_styled:
            return
        self._win_styled = True
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongW.restype = ctypes.c_long
            u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.UINT]
            hwnd = wintypes.HWND(int(self.winId()))
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80, 0x08000000, 0x8
            ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            u.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
            self._u32, self._hwnd = u, hwnd
        except Exception:
            self._u32 = None

    def keep_on_top(self):
        """Some apps push themselves topmost; quietly reassert without stealing focus."""
        u = getattr(self, "_u32", None)
        if u is not None:
            try:
                from ctypes import wintypes
                SWP = 0x0001 | 0x0002 | 0x0010   # NOSIZE | NOMOVE | NOACTIVATE
                u.SetWindowPos(self._hwnd, wintypes.HWND(-1), 0, 0, 0, 0, SWP)
            except Exception:
                pass

    def showEvent(self, e):
        super().showEvent(e)
        self.apply_win_styles()

    # ------------------------------------------------------------ menu actions
    def set_scale(self, v):
        self.scale = v
        self.settings.setValue("scale", v)
        self.load_sprites()
        self.update()

    def toggle_pause(self, checked):
        self.paused = checked

    def toggle_chase(self, checked):
        self.chase_enabled = checked
        self.settings.setValue("chase", "true" if checked else "false")
        if not checked and self.state == "chase":
            self.set_state("idle")

    def toggle_climb(self, checked):
        self.climb_enabled = checked
        self.settings.setValue("climb", "true" if checked else "false")
        if not checked:
            self.goal = None
            if self.state in ("goto", "climbwall"):
                self.vx = self.vy = 0.0
                self.set_state("fall")

    def toggle_sleep(self):
        if self.state == "sleep":
            self.wake()
        else:
            self.go_sleep()

    def call_cat(self):
        c = QCursor.pos()
        self.paused = False
        self.act_pause.setChecked(False)
        self.x, self.y = float(c.x()), float(c.y() - 20)
        self.vx, self.vy = 0.0, -2.0
        self.say("speech", "Meow?", 1.8)
        self.set_state("fall")

    @staticmethod
    def _run_key():
        import winreg
        return winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                              r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                              winreg.KEY_READ | winreg.KEY_SET_VALUE)

    def autostart_enabled(self):
        try:
            import winreg
            with self._run_key() as k:
                winreg.QueryValueEx(k, APP_NAME)
            return True
        except Exception:
            return False

    def set_autostart(self, on):
        try:
            import winreg
            if getattr(sys, "frozen", False):
                cmd = f'"{sys.executable}"'
            else:
                exe = sys.executable
                pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
                if os.path.exists(pyw):
                    exe = pyw
                cmd = f'"{exe}" "{os.path.abspath(__file__)}"'
            with self._run_key() as k:
                if on:
                    winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(k, APP_NAME)
                    except FileNotFoundError:
                        pass
        except Exception:
            pass

    # ------------------------------------------------------------ geometry
    def bounds(self):
        v = QGuiApplication.primaryScreen().virtualGeometry()
        margin = 45 * self.scale
        return v.left() + margin, v.right() - margin

    def screen_floor(self, x, y):
        """Top of the taskbar (bottom of the usable area) of the monitor under x, and that area."""
        cands = [s.availableGeometry() for s in QGuiApplication.screens()]
        cands = [g for g in cands if g.left() <= x <= g.right()] or cands
        below = [g for g in cands if g.bottom() + 1 >= y - 2]
        g = min(below, key=lambda g: g.bottom()) if below else max(cands, key=lambda g: g.bottom())
        return float(g.bottom() + 3), g          # feet rest just on the taskbar edge

    def refresh_surfaces(self):
        try:
            self.surfaces = list(self.surface_src.list()) if self.climb_enabled else []
        except Exception:
            self.surfaces = []

    def top_visible(self, idx, x, t):
        """Is the top edge of surfaces[idx] at x uncovered by any window above it?"""
        for j in range(idx):
            _, l, tt, r, b, _ = self.surfaces[j]
            if l <= x <= r and tt <= t - 4 <= b:
                return False
        return True

    def surface_at(self, x, y, tol=4.0):
        """Highest walkable surface at or just below y: (floor_y, window_id or None)."""
        floor, area = self.screen_floor(x, y)
        wid = None
        if self.climb_enabled and self.surfaces:
            edge = 14 * self.scale
            headroom = area.top() + 60 * self.scale
            for i, (sid, l, t, r, b, ok) in enumerate(self.surfaces):
                if (ok and l + edge <= x <= r - edge and t >= y - tol and t < floor - 10
                        and t > headroom and self.top_visible(i, x, t)):
                    if t < floor:
                        floor, wid = float(t), sid
        return floor, wid

    def floor_at(self, x, y):
        return self.surface_at(x, y)[0]

    def surface_by_id(self, wid):
        for i, e in enumerate(self.surfaces):
            if e[0] == wid:
                return i, e
        return None, None

    def follow_surface(self):
        """Ride along on a window that's being moved; fall if it's closed, minimised or covered."""
        if self.state not in self.GROUNDED:
            self.on_win = None
            return
        if self.on_win:
            wid, ol, ot = self.on_win
            fresh = self.surface_src.rect_of(wid) if self.climb_enabled else None
            i, _ = self.surface_by_id(wid)
            if fresh and i is not None:
                self.surfaces[i] = fresh            # keep the cache in step with the live rect
            if fresh and fresh[5] and abs(self.y - ot) < 3:
                dx, dy = fresh[1] - ol, fresh[2] - ot
                if abs(dx) < 400 * self.scale and abs(dy) < 400 * self.scale:
                    lo, hi = self.bounds()
                    self.x = max(lo, min(hi, self.x + dx))
                    self.y += dy
        floor, wid = self.surface_at(self.x, self.y)
        if floor > self.y + 2:
            self.on_win = None
            self.goal = None
            if self.state == "sleep":
                self.bubble = None
                self.say("speech", "Mrrow?!", 1.2)
            self.vx, self.vy = 0.0, 0.0
            self.set_state("fall")
            return
        self.y = floor
        if wid is None:
            self.on_win = None
        else:
            _, e = self.surface_by_id(wid)
            self.on_win = (wid, e[1], e[2])

    def pick_climb(self):
        """Find a window top the cat could get onto from here, and how."""
        s = self.scale
        lo, hi = self.bounds()
        opts = []
        for i, (sid, l, t, r, b, ok) in enumerate(self.surfaces):
            dy = self.y - t
            if not ok or dy < 40 * s or (self.on_win and self.on_win[0] == sid):
                continue
            a, z = max(l + 45 * s, lo + 10), min(r - 45 * s, hi - 10)
            if z <= a:
                continue
            tx = random.uniform(a, z)
            if self.surface_at(tx, t - 1)[1] != sid:
                continue                            # that bit of the edge is covered
            reach = 380 * s
            wall_ok = b >= self.y - 60 * s
            if dy <= reach and (not wall_ok or dy < 150 * s or random.random() < 0.6):
                opts.append(("jump", sid, tx, t))
            elif wall_ok:
                # climb the side edge closest to us (if it's on screen)
                sides = sorted(((l, 1), (r, -1)), key=lambda e: abs(e[0] - self.x))
                for ex, face in sides:
                    if lo + 5 < ex < hi - 5 and abs(self.surface_at(ex, self.y)[0] - self.y) < 3:
                        opts.append(("wall", sid, ex, t, face))
                        break
        return random.choice(opts) if opts else None

    def start_climb(self):
        plan = self.pick_climb()
        if not plan:
            return False
        s = self.scale
        if plan[0] == "jump":
            _, sid, tx, t = plan
            face = 1 if tx >= self.x else -1
            takeoff = tx - face * 40 * s
            self.goal = {"mode": "jump", "id": sid, "tx": tx, "x": takeoff, "face": face}
        else:
            _, sid, ex, t, face = plan
            self.goal = {"mode": "wall", "id": sid, "x": ex - face * 2 * s, "face": face}
        self.set_state("goto")
        return True

    def place(self):
        self.move(int(round(self.x - self.W / 2)), int(round(self.y - self.H)))

    # ------------------------------------------------------------ animation
    def play(self, name, seq=None, fps=8, loop=True):
        if seq is None:
            seq = list(range(self.sp.count(name)))
        if (name, seq, fps, loop) != (self.anim_name, self.anim_seq, self.anim_fps, self.anim_loop):
            self.anim_name, self.anim_seq, self.anim_fps, self.anim_loop = name, seq, fps, loop
            self.anim_t = 0.0

    def anim_done(self):
        return not self.anim_loop and self.anim_t * self.anim_fps >= len(self.anim_seq)

    def current_frame(self):
        now = time.monotonic()
        if self.override and self.override[2] > now:
            return self.sp.get(self.override[0], self.override[1], self.facing)
        self.override = None
        i = int(self.anim_t * self.anim_fps)
        i = i % len(self.anim_seq) if self.anim_loop else min(i, len(self.anim_seq) - 1)
        return self.sp.get(self.anim_name, self.anim_seq[i], self.facing)

    def glance(self, name, idx, secs):
        self.override = (name, idx, time.monotonic() + secs)

    def say(self, kind, text="", secs=2.0):
        self.bubble = (kind, text, time.monotonic() + secs)

    # ------------------------------------------------------------ state machine
    def set_state(self, st, dur=None, then=None):
        self.state, self.state_t, self.next_state = st, 0.0, then
        self.override = None
        r = random.uniform
        if st == "idle":
            self.play("idle", IDLE_SEQ, fps=4)
            self.state_dur = dur or r(2.0, 5.0)
        elif st == "walk":
            self.play("walk", fps=10)
            self.state_dur = dur or r(3.0, 9.0)
        elif st == "run":
            self.play("run", fps=15)
            self.state_dur = dur or r(1.5, 3.5)
        elif st == "sit":
            self.play("sit", SIT_DOWN_SEQ, fps=7, loop=False)      # sit down, then hold the pose
            self.state_dur = dur or r(4.0, 11.0)
        elif st == "sleep":
            self.play("sleep", SLEEP_SEQ, fps=3, loop=False)       # lie down, curl up, breathe
            self.state_dur = dur or r(30.0, 120.0)
        elif st == "stretch":
            self.play("stretch", STRETCH_SEQ, fps=2.4, loop=False)
            self.state_dur = dur or 2.6
        elif st == "play":
            self.play("play", PLAY_SEQ, fps=8)
            self.state_dur = dur or r(3.0, 6.5)
        elif st == "crouch":
            self.play("jump", [0], fps=1)
            self.state_dur = 0.2
        elif st in ("air", "fall", "dragged"):
            self.play("jump", [1], fps=1)
            self.state_dur = 999
        elif st == "land":
            self.play("jump", [3], fps=1)
            self.state_dur = dur or 0.22
        elif st == "chase":
            self.play("run", fps=15)
            self.state_dur = dur or r(7.0, 12.0)
        elif st == "purr":
            self.play("sit", [1], fps=1)
            self.state_dur = dur or 5.0
        elif st == "goto":
            self.play("walk", fps=10)
            self.state_dur = dur or 25.0
        elif st == "climbwall":
            self.play("climb", [0, 1], fps=5)
            self.state_dur = dur or 30.0

    def choose_next(self):
        if self.next_state:
            st, self.next_state = self.next_state, None
            if st == "sleep":
                return self.set_state("sleep")
            return self.set_state(st)
        if self.energy < 15:
            return self.go_sleep()
        tired = self.energy < 35
        w = {"walk": 30, "idle": 14, "sit": 14, "run": 7 if not tired else 1, "play": 8,
             "jump": 6, "chase": 9 if (self.chase_enabled and not tired) else 0,
             "sleep": 3 + (35 if tired else 0),
             "climb": 11 if (self.climb_enabled and self.surfaces and not tired) else 0}
        st = random.choices(list(w), weights=list(w.values()))[0]
        if st == "climb":
            if self.start_climb():
                return
            st = "walk"
        if st in ("walk", "run"):
            lo, hi = self.bounds()
            if self.x < lo + 250:
                self.facing = 1
            elif self.x > hi - 250:
                self.facing = -1
            elif random.random() < 0.5:
                self.facing = -self.facing
        if st == "sleep":
            return self.go_sleep()
        if st == "jump":
            return self.start_jump(self.facing * random.uniform(2.0, 4.0) * self.scale,
                                   -random.uniform(11, 15) * self.scale)
        if st == "chase":
            self.chase_cooldown = 0
        self.set_state(st)

    def go_sleep(self):
        # settle down first: sit for a moment, then curl up
        self.set_state("sit", dur=random.uniform(1.5, 3.0), then="sleep")
        self.glance("sit", 1, 1.2)

    def wake(self):
        self.say("speech", "?", 1.0)
        self.set_state("stretch", then="idle")

    def start_jump(self, vx, vy, crouch=True):
        self.jump_v = (vx, vy)
        if vx:
            self.facing = 1 if vx > 0 else -1
        if crouch:
            self.set_state("crouch")
        else:
            self.vx, self.vy = vx, vy
            self.set_state("air")

    # ------------------------------------------------------------ physics
    def physics(self):
        self.vy = min(self.vy + self.g, 30 * self.scale)
        prev_y = self.y
        self.x += self.vx
        self.y += self.vy
        lo, hi = self.bounds()
        if self.x < lo or self.x > hi:
            self.x = max(lo, min(hi, self.x))
            self.vx = -self.vx * 0.5
        floor = self.floor_at(self.x, min(prev_y, self.y))    # don't tunnel through thin edges
        if self.y >= floor and self.vy >= 0:
            self.y = floor
            return True
        return False

    def walk_step(self, speed):
        self.x += self.facing * speed
        lo, hi = self.bounds()
        if self.x <= lo or self.x >= hi:
            self.x = max(lo, min(hi, self.x))
            self.facing = -self.facing
        floor = self.floor_at(self.x, self.y)
        if floor > self.y + 2:                 # walked off a ledge (taller monitor next door)
            self.vx, self.vy = self.facing * speed, 0
            self.set_state("fall")
        else:
            self.y = floor

    # ------------------------------------------------------------ main loop
    def update_cursor(self):
        c = QCursor.pos()
        d = math.hypot(c.x() - self.cursor.x(), c.y() - self.cursor.y())
        self.cursor_speed = self.cursor_speed * 0.6 + d * 0.4
        if d > 0:
            self.last_cursor_move = time.monotonic()
        self.cursor = c

    def tick(self):
        self.update_cursor()
        if not self.paused and not self.dragging:
            self.state_t += DT
            self.anim_t += DT
            getattr(self, "st_" + self.state)()
            self.follow_surface()
            self.update_energy()
            self.react_to_cursor()
        elif self.dragging:
            self.anim_t += DT
        for h in self.hearts:
            h[2] += DT
        self.hearts = [h for h in self.hearts if h[2] < 1.6]
        if self.bubble and self.bubble[2] < time.monotonic():
            self.bubble = None
        self.place()
        self.update_mask()
        self.update()

    def update_energy(self):
        rate = {"climbwall": -0.9, "goto": -0.3, "walk": -0.25, "run": -1.0, "chase": -0.9, "play": -0.7, "air": -0.5,
                "sleep": +2.2, "sit": +0.05, "idle": -0.03}.get(self.state, 0)
        self.energy = max(0.0, min(100.0, self.energy + rate * DT))

    def cursor_dist(self):
        return math.hypot(self.cursor.x() - self.x, self.cursor.y() - (self.y - 40 * self.scale))

    def react_to_cursor(self):
        idle_for = time.monotonic() - self.last_cursor_move
        calm = self.state in ("idle", "walk", "sit")
        # nobody around for a while -> nap on the taskbar
        if idle_for > 90 and calm and self.next_state != "sleep":
            return self.go_sleep()
        if self.state == "sleep":
            if self.cursor_speed > 25 and self.cursor_dist() < 110 and random.random() < 0.03:
                self.wake()
            return
        # a fast-moving cursor nearby is irresistible
        if (self.chase_enabled and calm and self.energy > 20 and self.cursor_speed > 14
                and self.cursor_dist() < 420 and random.random() < 0.035):
            self.say("speech", "!", 0.8)
            self.set_state("chase")
        # occasionally turn the head toward the cursor while idle
        if self.state in ("idle", "sit") and random.random() < 0.01:
            self.facing = 1 if self.cursor.x() > self.x else -1

    # ---- states ------------------------------------------------------------
    def st_idle(self):
        if self.override is None and random.random() < 0.012:
            self.glance("idle", random.choice((1, 8)), 0.6)     # tail flick
        if self.state_t > self.state_dur:
            self.choose_next()

    def st_walk(self):
        self.walk_step(self.walk_speed * (0.5 + 0.5 * min(1, self.state_t * 2)))   # ease in
        if self.state_t > self.state_dur:
            self.set_state("idle")

    def st_run(self):
        self.walk_step(self.run_speed * min(1, 0.3 + self.state_t * 1.5))
        if self.state_t > self.state_dur:
            self.set_state("walk", dur=random.uniform(0.6, 1.5))      # slow down naturally

    def st_sit(self):
        if self.override is None:
            r = random.random()
            if r < 0.006:
                self.glance("sit", 1, random.uniform(0.6, 1.6))      # slow blink
            elif r < 0.010:
                self.glance("sit", random.choice((2, 4)), random.uniform(0.8, 2.0))
            elif r < 0.0112:
                self.glance("sit", 3, random.uniform(1.5, 3.0))      # looks away
        if self.state_t > self.state_dur:
            self.choose_next()

    def st_sleep(self):
        if self.bubble is None or self.bubble[0] != "zzz":
            self.say("zzz", "", 1e9)
        if self.state_t > self.state_dur and self.energy > 60:
            self.bubble = None
            self.wake()

    def st_stretch(self):
        if self.bubble and self.bubble[0] == "zzz":
            self.bubble = None
        if self.state_t > self.state_dur:
            self.choose_next()

    def st_play(self):
        if self.state_t > self.state_dur:
            self.set_state(random.choice(("idle", "sit")))

    def st_crouch(self):
        if self.state_t > self.state_dur:
            self.vx, self.vy = self.jump_v
            self.set_state("air", then=self.next_state)

    def st_air(self):
        self.play("jump", [1] if self.vy < -3 else [2], fps=1)
        if self.physics():
            self.vx = 0
            self.set_state("land", then=self.next_state)

    def st_fall(self):
        self.play("jump", [2] if self.vy > 2 else [1], fps=1)
        if self.physics():
            hard = self.vy > 18 * self.scale
            self.vx = 0
            self.set_state("land", dur=0.45 if hard else 0.22, then="idle")
            if hard:
                self.say("speech", "Mrrow!", 1.2)

    def st_land(self):
        if self.state_t > self.state_dur:
            self.choose_next() if self.next_state else self.set_state("idle", dur=random.uniform(0.8, 2.5))

    def st_dragged(self):
        pass

    def st_purr(self):
        if random.random() < 0.08:
            self.hearts.append([random.uniform(-20, 20), 0, 0])
        if self.state_t > self.state_dur:
            self.set_state("sit")

    def st_goto(self):
        g = self.goal
        if not g:
            return self.set_state("idle")
        dx = g["x"] - self.x
        if abs(dx) > 2:
            self.facing = 1 if dx > 0 else -1
        far = abs(dx) > 300 * self.scale
        speed = self.run_speed if far else self.walk_speed * 1.3
        self.play("run" if far else "walk", fps=15 if far else 11)
        if abs(dx) <= speed + 1:
            self.x = g["x"]
            self.facing = g["face"]
            i, e = self.surface_by_id(g["id"])
            if e is None or not e[5] or self.state_t > self.state_dur:
                self.goal = None
                return self.set_state("sit")
            t = e[2]
            if g["mode"] == "jump":
                dy = self.y - t
                if dy < 30 * self.scale or dy > 420 * self.scale:
                    self.goal = None
                    return self.set_state("idle")
                hop = 28 * self.scale
                vy = -math.sqrt(2 * self.g * (dy + hop))
                air = -vy / self.g + math.sqrt(2 * hop / self.g)
                vx = (g["tx"] - self.x) / max(air, 1)
                self.goal = None
                self.glance("sit", 2, 0.5)
                return self.start_jump(vx, vy) or setattr(self, "next_state", random.choice(("sit", "idle", "walk")))
            self.say("speech", random.choice(("Mrrp!", "Hup!")), 0.9)
            return self.set_state("climbwall")
        self.walk_step(speed)
        if self.state_t > self.state_dur:
            self.goal = None
            self.set_state("idle")

    def st_climbwall(self):
        g = self.goal
        e = self.surface_src.rect_of(g["id"]) if g else None
        if e is None or not e[5] or self.state_t > self.state_dur:
            self.goal = None
            self.vx = self.vy = 0.0
            return self.set_state("fall")
        i, _ = self.surface_by_id(g["id"])
        if i is not None:
            self.surfaces[i] = e
        _, l, t, r, b, _ = e
        face = g["face"]
        self.facing = face
        self.x = (l if face == 1 else r) - face * 2 * self.scale
        # scramble upwards in little bursts
        self.y -= 3.4 * self.scale * (0.6 + 0.6 * abs(math.sin(self.state_t * 7)))
        pm, ax, ay = self.current_frame()
        if self.y - ay * 0.7 <= t:                  # head is over the top: hop on
            self.y = t - 2
            self.goal = None
            self.start_jump(face * 3.6 * self.scale, -6.5 * self.scale, crouch=False)
            self.next_state = random.choice(("sit", "idle", "stretch"))

    def st_chase(self):
        cx, cy = self.cursor.x(), self.cursor.y()
        dx = cx - self.x
        self.chase_cooldown = max(0, self.chase_cooldown - DT)
        if abs(dx) > 8:
            self.facing = 1 if dx > 0 else -1
        if abs(dx) > 160:
            self.play("run", fps=15)
            self.walk_step(min(self.run_speed, abs(dx) * 0.08 + 2))
        elif abs(dx) > 28:
            self.play("walk", fps=12)
            self.walk_step(min(self.walk_speed * 1.6, abs(dx) * 0.08 + 1))
        else:
            above = self.y - cy
            if 90 * self.scale < above < 420 * self.scale and self.chase_cooldown == 0:
                vy = -math.sqrt(2 * self.g * min(above, 380 * self.scale))
                self.chase_cooldown = 1.5
                self.say("speech", "!", 0.6)
                return self.start_jump(dx * 0.05, vy)
            if above <= 90 * self.scale:
                # caught it! pounce and bat at the "mouse"
                return self.set_state("play", dur=random.uniform(2.0, 4.0))
            self.play("sit", [0], fps=1)                        # out of reach: stare at it
        if self.state != "chase":
            return
        if self.state_t > self.state_dur or self.energy < 10:
            self.say("speech", "...", 1.2)
            self.set_state("sit")

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.press_global = e.globalPosition().toPoint()
            self.press_cat = (self.x, self.y)
            self.drag_hist = [(time.monotonic(), self.press_global)]
        elif e.button() == Qt.RightButton:
            self.menu.popup(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self.press_global is None:
            return
        p = e.globalPosition().toPoint()
        if not self.dragging and (p - self.press_global).manhattanLength() > 6:
            self.dragging = True
            self.click_timer.stop()
            self.bubble = None
            self.set_state("dragged")
            self.say("speech", "Mew!", 1.0)
        if self.dragging:
            self.x = self.press_cat[0] + (p.x() - self.press_global.x())
            self.y = self.press_cat[1] + (p.y() - self.press_global.y())
            self.drag_hist = (self.drag_hist + [(time.monotonic(), p)])[-6:]
            self.place()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self.press_global is None:
            return
        if self.dragging:
            (t0, p0), (t1, p1) = self.drag_hist[0], self.drag_hist[-1]
            dt = max(t1 - t0, 1e-3) * FPS
            cap = 25 * self.scale
            self.vx = max(-cap, min(cap, (p1.x() - p0.x()) / dt))
            self.vy = max(-cap, min(cap, (p1.y() - p0.y()) / dt))
            if self.vx:
                self.facing = 1 if self.vx > 0 else -1
            self.dragging = False
            self.set_state("fall")
        else:
            self.click_timer.start(QApplication.doubleClickInterval())
        self.press_global = None

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.click_timer.stop()
        self.press_global = None
        if self.state in ("air", "fall", "crouch", "climbwall"):
            return
        self.goal = None
        self.bubble = None
        self.say("speech", "Purrr...", 2.5)
        self.set_state("purr")

    def on_single_click(self):
        if self.state == "sleep":
            self.bubble = None
            return self.wake()
        if self.state in ("air", "fall", "crouch", "dragged", "climbwall"):
            return
        self.goal = None
        self.say("speech", random.choice(("Meow!", "Mrrp?", "Mew!", "Nya~")), 1.6)
        if random.random() < 0.5:
            self.hearts.append([0, 0, 0])
        # startled little hop, then maybe play
        self.start_jump(0, -9.5 * self.scale, crouch=False)
        self.next_state = random.choice(("play", "idle", "sit"))

    # ------------------------------------------------------------ drawing
    def frame_geometry(self):
        pm, ax, ay = self.current_frame()
        return pm, int(round(self.W / 2 - ax)), int(round(self.H - ay))

    def bubble_rect(self, top_y):
        if not self.bubble:
            return None
        kind, text, _ = self.bubble
        if kind == "zzz":
            s = self.scale
            return QRect(int(self.W / 2 + 5 * s * self.facing - 10), int(top_y - 55 * s), int(70 * s) + 20, int(60 * s))
        f = self.bubble_font()
        from PySide6.QtGui import QFontMetrics
        fm = QFontMetrics(f)
        w, h = fm.horizontalAdvance(text) + 18, fm.height() + 10
        return QRect(int(self.W / 2 - w / 2), max(0, int(top_y - h - 8)), w, h + 8)

    def bubble_font(self):
        f = QFont("Segoe UI", max(8, int(11 * self.scale)))
        f.setBold(True)
        return f

    def update_mask(self):
        pm, px, py = self.frame_geometry()
        br = self.bubble_rect(py)
        key = (pm.cacheKey(), px, py, br.getRect() if br else None, bool(self.hearts))
        if key == self._mask_key:
            return
        self._mask_key = key
        region = QRegion(pm.mask()).translated(px, py)
        if br:
            region = region.united(QRegion(br))
        if self.hearts:
            region = region.united(QRegion(QRect(int(self.W / 2 - 80 * self.scale), max(0, py - 80), int(160 * self.scale), 90)))
        self.setMask(region)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        pm, px, py = self.frame_geometry()
        p.drawPixmap(px, py, pm)
        now = time.monotonic()
        s = self.scale
        # hearts
        for hx, _, age in self.hearts:
            a = max(0, 1 - age / 1.6)
            f = QFont("Segoe UI Symbol", max(8, int(14 * s)))
            p.setFont(f)
            p.setPen(QColor(235, 70, 100, int(255 * a)))
            p.drawText(int(self.W / 2 + (30 * s + hx) * self.facing + math.sin(age * 6) * 6 - 7), int(py - 5 - age * 38), "\u2665")
        if not self.bubble:
            return
        kind, text, _ = self.bubble
        br = self.bubble_rect(py)
        if kind == "zzz":
            for i in range(3):
                phase = (now * 0.5 + i / 3.0) % 1.0
                size = max(7, int((9 + 9 * phase) * s))
                f = QFont("Segoe UI", size)
                f.setBold(True)
                p.setFont(f)
                x = br.left() + 8 + phase * 45 * s
                y = br.bottom() - phase * 45 * s
                alpha = int(255 * math.sin(phase * math.pi))
                path = QPainterPath()
                path.addText(x, y, f, "z")
                p.setPen(QPen(QColor(255, 255, 255, alpha), 2.5))
                p.drawPath(path)
                p.fillPath(path, QColor(70, 90, 140, alpha))
            return
        # speech bubble
        body = QRect(br.left(), br.top(), br.width(), br.height() - 8)
        path = QPainterPath()
        path.addRoundedRect(body.adjusted(1, 1, -1, -1), 9, 9)
        tail = QPainterPath()
        cx = body.center().x()
        tail.moveTo(cx - 6, body.bottom() - 1)
        tail.lineTo(cx, body.bottom() + 7)
        tail.lineTo(cx + 6, body.bottom() - 1)
        tail.closeSubpath()
        path = path.united(tail)
        p.setPen(QPen(QColor(40, 40, 40), 1.5))
        p.setBrush(QColor(255, 255, 255, 240))
        p.drawPath(path)
        p.setFont(self.bubble_font())
        p.setPen(QColor(30, 30, 30))
        p.drawText(body, Qt.AlignCenter, text)


def main():
    if sys.platform == "win32":
        try:   # crisp sprites on high-DPI screens, and a stable app id
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DesktopCat.Tuxedo")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)
    cat = DesktopCat()
    cat.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
