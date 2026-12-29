"""
ClunkyClicker - autoclicker, macro runner and vertical mouse inverter for Windows.

Hotkeys (defaults, all changeable on the Settings tab):
    F6  start / stop the autoclicker
    F7  toggle mouse inversion (vertical by default)
    F8  start / stop the macro
    F9  add a click step at the current cursor position to the macro

Pure Python 3 + Tkinter + Win32 (ctypes). No third-party packages.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import shutil
import random
import re
import struct
import sys
import threading
import zlib
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import tkinter.font as tkfont

APP = "ClunkyClicker"
VERSION = "1.6.2"

if sys.platform != "win32":
    sys.exit("ClunkyClicker runs on Windows only.")

import winsound  # noqa: E402  (Windows only)

# Physical-pixel coordinates everywhere, so picked points match SetCursorPos on scaled displays.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

# --------------------------------------------------------------------------------------
# Win32 plumbing
# --------------------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
winmm = ctypes.WinDLL("winmm")

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_QUIT, WM_APP = 0x0012, 0x8000
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
WM_MOUSEMOVE = 0x200
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
SM_CXSCREEN, SM_CYSCREEN = 0, 1
MSG_SET_MOUSE_HOOK = WM_APP + 1
MSG_PING = WM_APP + 4          # watchdog: is the hook thread still answering?
MSG_UPDATE_MOUSE = WM_APP + 5  # (re)check whether the mouse hook is needed (inversion or a held mouse button)
MSG_RELEASE_HOLD = WM_APP + 6  # let go of every held key / button

# mouse buttons as virtual-key codes (for Hold), with their SendInput down/up flags and X-button number
MOUSE_VKS = {1: "LMB", 2: "RMB", 4: "MMB", 5: "MOUSE4", 6: "MOUSE5"}
MOUSE_VK_FLAGS = {1: (0x0002, 0x0004, 0), 2: (0x0008, 0x0010, 0), 4: (0x0020, 0x0040, 0),
                  5: (0x0080, 0x0100, 1), 6: (0x0080, 0x0100, 2)}
MOUSE_BTN_MSG = {0x201: (1, True), 0x202: (1, False), 0x204: (2, True), 0x205: (2, False),
                 0x207: (4, True), 0x208: (4, False)}

MAGIC = 0xC1A7C1A7  # dwExtraInfo tag on every event we inject, so our own hook ignores it

BUTTONS = {
    "Left": (0x0002, 0x0004),
    "Right": (0x0008, 0x0010),
    "Middle": (0x0020, 0x0040),
}


class POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HANDLE
user32.UnhookWindowsHookEx.argtypes = [wt.HANDLE]
user32.CallNextHookEx.argtypes = [wt.HANDLE, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.MapVirtualKeyW.restype = wt.UINT
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetCurrentThreadId.restype = wt.DWORD


# ---- screen capture / clipboard / monitors / idle ----
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
CF_DIB, GMEM_MOVEABLE = 8, 0x0002
ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wt.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(RECT), wt.LPARAM)
user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, wt.LPARAM]
user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetDC.argtypes = [wt.HWND]
user32.GetDC.restype = wt.HDC
user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
user32.OpenClipboard.argtypes = [wt.HWND]
user32.EmptyClipboard.argtypes = []
user32.CloseClipboard.argtypes = []
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p,
                            ctypes.POINTER(BITMAPINFO), wt.UINT]
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
kernel32.GetTickCount.restype = wt.DWORD
kernel32.SetThreadExecutionState.argtypes = [wt.DWORD]
kernel32.SetThreadExecutionState.restype = wt.DWORD


def virtual_screen():
    return (user32.GetSystemMetrics(SM_XVIRTUALSCREEN), user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CXVIRTUALSCREEN), user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


user32.MonitorFromPoint.argtypes = [POINT, wt.DWORD]
user32.MonitorFromPoint.restype = wt.HMONITOR


def place_near_cursor(win, frame_extra=40):
    """Put a (withdrawn) Toplevel centred on the mouse, kept inside the work area of the monitor
    the mouse is on, then show it."""
    win.update_idletasks()
    w, h = win.winfo_reqwidth() + 18, win.winfo_reqheight() + frame_extra  # + window borders / title bar
    x, y = get_cursor()
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    hmon = user32.MonitorFromPoint(POINT(x, y), 2)  # MONITOR_DEFAULTTONEAREST
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        r = mi.rcWork
        x = max(r.left, min(x - w // 2, r.right - w))
        y = max(r.top, min(y - 30, r.bottom - h))
    win.geometry(f"+{x}+{y}")
    win.deiconify()


user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.MonitorFromWindow.restype = wt.HMONITOR
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(RECT)]


def window_work_area(hwnd):
    """Work area (screen minus taskbar) of the monitor a window is mostly on: RECT."""
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    return mi.rcWork


class ScrollTab(ttk.Frame):
    """A notebook page that scrolls when the window is too short to show everything (a smaller monitor or
    a low resolution). The scroll bar only appears when it's needed. Build the page's widgets into .body."""

    def __init__(self, parent, padding=10):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.body = ttk.Frame(self.canvas, padding=padding)
        self.body.scroll_tab = self
        self._win = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar_shown = False
        self.body.bind("<Configure>", self._update)
        self.canvas.bind("<Configure>", self._update)

    def _update(self, _e=None):
        bw, bh = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        # ask for the full size of the page, so a big enough screen shows it all without scrolling
        if int(self.canvas.cget("width")) != bw or int(self.canvas.cget("height")) != bh:
            self.canvas.configure(width=bw, height=bh)
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        self.canvas.itemconfigure(self._win, width=max(cw, 1))
        self.canvas.configure(scrollregion=(0, 0, max(cw, bw), bh))
        need = ch > 1 and bh > ch + 2
        if need and not self.bar_shown:
            self.vbar.pack(side="right", fill="y", before=self.canvas)
            self.bar_shown = True
        elif not need and self.bar_shown:
            self.vbar.pack_forget()
            self.bar_shown = False
            self.canvas.yview_moveto(0)

    def set_bg(self, color):
        self.canvas.configure(bg=color)

    def wheel(self, delta):
        if self.bar_shown:
            self.canvas.yview_scroll(int(-delta / 120) or (-1 if delta > 0 else 1), "units")


def list_monitors():
    """[(x, y, w, h, is_primary)], primary first, then left to right."""
    mons = []

    def cb(hmon, hdc, prect, lparam):
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        mons.append((r.left, r.top, r.right - r.left, r.bottom - r.top, bool(mi.dwFlags & 1)))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    mons.sort(key=lambda m: (not m[4], m[0], m[1]))
    return mons


def grab_screen(x, y, w, h):
    """Capture a screen rectangle. Returns top-down BGRA bytes."""
    sdc = user32.GetDC(None)
    mdc = gdi32.CreateCompatibleDC(sdc)
    bmp = gdi32.CreateCompatibleBitmap(sdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        gdi32.BitBlt(mdc, 0, 0, w, h, sdc, x, y, SRCCOPY | CAPTUREBLT)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
        return buf.raw
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(None, sdc)


def encode_png(w, h, bgra):
    rgb = bytearray(w * h * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    stride = w * 3
    raw = b"".join(b"\x00" + rgb[i * stride:(i + 1) * stride] for i in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def copy_image_to_clipboard(hwnd, w, h, bgra):
    """Put the image on the clipboard as a 24-bit DIB (pastes into Paint, Office, Discord, Teams...)."""
    bgr = bytearray(w * h * 3)
    bgr[0::3] = bgra[0::4]
    bgr[1::3] = bgra[1::4]
    bgr[2::3] = bgra[2::4]
    stride = w * 3
    pad = b"\x00" * ((4 - stride % 4) % 4)
    pix = b"".join(bytes(bgr[i * stride:(i + 1) * stride]) + pad for i in range(h - 1, -1, -1))
    hdr = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, h, 1, 24, 0, len(pix), 2835, 2835, 0, 0)
    data = bytes(hdr) + pix
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not hmem:
        raise OSError("GlobalAlloc failed")
    p = kernel32.GlobalLock(hmem)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(hmem)
    for _ in range(20):
        if user32.OpenClipboard(hwnd):
            break
        time.sleep(0.05)
    else:
        kernel32.GlobalFree(hmem)
        raise OSError("clipboard is busy")
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_DIB, hmem):
            kernel32.GlobalFree(hmem)
            raise OSError("SetClipboardData failed")
    finally:
        user32.CloseClipboard()


def idle_ms():
    li = LASTINPUTINFO()
    li.cbSize = ctypes.sizeof(LASTINPUTINFO)
    user32.GetLastInputInfo(ctypes.byref(li))
    return (kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF


def get_cursor():
    p = POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def set_cursor(x, y):
    user32.SetCursorPos(int(x), int(y))


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    sent = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    SEND_STATS["calls"] += 1
    if sent != len(inputs):  # Windows refused it (e.g. an elevated window is in front)
        SEND_STATS["fails"] += 1


def _mouse_input(flags, dx=0, dy=0, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, MAGIC)
    return i


EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E,
                0x6F, 0x90, 0xA3, 0xA5, 0x5B, 0x5C}


def _key_input(vk, up=False):
    flags = KEYEVENTF_KEYUP if up else 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, MAGIC)
    return i


def mouse_down(button):
    _send(_mouse_input(BUTTONS[button][0]))


def mouse_up(button):
    _send(_mouse_input(BUTTONS[button][1]))


def mouse_click(button):
    d, u = BUTTONS[button]
    _send(_mouse_input(d), _mouse_input(u))


def mouse_rel_move(dx, dy):
    _send(_mouse_input(MOUSEEVENTF_MOVE, dx, dy))


def mouse_scroll(notches):
    _send(_mouse_input(MOUSEEVENTF_WHEEL, data=int(notches) * 120))


def key_down(vk):
    _send(_key_input(vk))


def key_up(vk):
    _send(_key_input(vk, up=True))


def in_failsafe_corner():
    x, y = get_cursor()
    return x <= 1 and y <= 1


def beep(on):
    def _b():
        try:
            winsound.Beep(1100 if on else 550, 70)
        except Exception:
            pass
    threading.Thread(target=_b, daemon=True).start()


PRECISE_BELOW_MS = 10  # intervals shorter than this always use precise (spin) timing


def precise_wait(target, stop_evt, precise=True):
    """Wait until perf_counter() >= target. Returns False if stop_evt fired first.
    precise=True: sleep most of the gap, then spin the last 1.5 ms (sub-ms accuracy, costs CPU).
    precise=False: just sleep (each wait may land up to ~1 ms late, ~0% CPU). Callers schedule
    against absolute targets, so the average rate stays exact either way."""
    while True:
        if stop_evt.is_set():
            return False
        rem = target - time.perf_counter()
        if rem <= 0:
            return True
        if not precise:
            time.sleep(min(rem, 0.05))
        elif rem > 0.002:
            time.sleep(min(rem - 0.0015, 0.05))
        else:
            time.sleep(0)


# --------------------------------------------------------------------------------------
# Key names
# --------------------------------------------------------------------------------------
VK = {}
for _i in range(1, 25):
    VK[f"F{_i}"] = 0x6F + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
    VK[_c] = ord(_c)
for _i in range(10):
    VK[f"NUM{_i}"] = 0x60 + _i
VK.update({
    "SPACE": 0x20, "ENTER": 0x0D, "TAB": 0x09, "ESC": 0x1B, "BACKSPACE": 0x08,
    "SHIFT": 0x10, "CTRL": 0x11, "ALT": 0x12, "CAPSLOCK": 0x14, "PAUSE": 0x13,
    "LSHIFT": 0xA0, "RSHIFT": 0xA1, "LCTRL": 0xA2, "RCTRL": 0xA3, "LALT": 0xA4, "RALT": 0xA5,
    "SCROLLLOCK": 0x91, "NUMLOCK": 0x90, "INSERT": 0x2D, "DELETE": 0x2E, "HOME": 0x24,
    "END": 0x23, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
    "DOWN": 0x28, "PRINTSCREEN": 0x2C, "NUM*": 0x6A, "NUM+": 0x6B, "NUM-": 0x6D,
    "NUM.": 0x6E, "NUM/": 0x6F, "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
})
VK.update({"LMB": 1, "RMB": 2, "MMB": 4, "MOUSE4": 5, "MOUSE5": 6})
VK_NAME = {}
for _k, _v in VK.items():
    VK_NAME.setdefault(_v, _k)
KEY_ALIASES = {"RETURN": "ENTER", "ESCAPE": "ESC", "CONTROL": "CTRL", "PGUP": "PAGEUP",
               "PGDN": "PAGEDOWN", "DEL": "DELETE", "INS": "INSERT", "SPACEBAR": "SPACE"}


def vk_name(vk):
    return VK_NAME.get(vk, f"VK{vk:02X}")


_PRETTY = {"SCROLLLOCK": "Scroll Lock", "PRINTSCREEN": "Print Screen", "PAGEUP": "Page Up", "PAGEDOWN": "Page Down",
           "CAPSLOCK": "Caps Lock", "NUMLOCK": "Num Lock", "BACKSPACE": "Backspace", "INSERT": "Insert",
           "DELETE": "Delete", "HOME": "Home", "END": "End", "PAUSE": "Pause", "SPACE": "Space", "ENTER": "Enter",
           "LSHIFT": "Left Shift", "RSHIFT": "Right Shift", "LCTRL": "Left Ctrl", "RCTRL": "Right Ctrl",
           "LALT": "Left Alt", "RALT": "Right Alt", "LMB": "Left mouse", "RMB": "Right mouse",
           "MMB": "Middle mouse", "MOUSE4": "Mouse 4", "MOUSE5": "Mouse 5"}


def pretty_key(name):
    if name in _PRETTY:
        return _PRETTY[name]
    if name.startswith("NUM") and len(name) > 3:
        return "Num " + name[3:]
    return name


_SHORT = {"INSERT": "Ins", "DELETE": "Del", "PAGEUP": "PgUp", "PAGEDOWN": "PgDn", "SCROLLLOCK": "ScrLk",
          "PRINTSCREEN": "PrtSc", "BACKSPACE": "Bksp", "CAPSLOCK": "Caps", "NUMLOCK": "NumLk", "PAUSE": "Pause",
          "LSHIFT": "LShift", "RSHIFT": "RShift", "LCTRL": "LCtrl", "RCTRL": "RCtrl", "LALT": "LAlt", "RALT": "RAlt",
          "SHIFT": "Shift", "CTRL": "Ctrl", "ALT": "Alt", "SPACE": "Space", "ENTER": "Enter", "LMB": "LMB",
          "RMB": "RMB", "MMB": "MMB", "MOUSE4": "M4", "MOUSE5": "M5", "HOME": "Home", "END": "End"}


def short_key(name):
    """Compact key name for the status boxes."""
    return _SHORT.get(name, pretty_key(name))


def parse_key(text):
    s = str(text).strip().upper()
    s = KEY_ALIASES.get(s, s)
    if s in VK:
        return VK[s]
    if s.startswith("VK") and len(s) > 2:
        return int(s[2:], 16)
    raise ValueError(f"Unknown key: {text!r}")


# --------------------------------------------------------------------------------------
# Global hooks (keyboard for hotkeys, mouse for inversion) on their own message-loop thread
# --------------------------------------------------------------------------------------
# --------------------------------------------------------------------------------------
# Game mode: switch off accessibility shortcuts for this Windows session (restored on exit)
# --------------------------------------------------------------------------------------
class _SK(ctypes.Structure):  # STICKYKEYS / TOGGLEKEYS
    _fields_ = [("cbSize", wt.UINT), ("dwFlags", wt.DWORD)]


class _FK(ctypes.Structure):  # FILTERKEYS
    _fields_ = [("cbSize", wt.UINT), ("dwFlags", wt.DWORD), ("iWaitMSec", wt.DWORD), ("iDelayMSec", wt.DWORD),
                ("iRepeatMSec", wt.DWORD), ("iBounceMSec", wt.DWORD)]


class _MK(ctypes.Structure):  # MOUSEKEYS
    _fields_ = [("cbSize", wt.UINT), ("dwFlags", wt.DWORD), ("iMaxSpeed", wt.DWORD), ("iTimeToMaxSpeed", wt.DWORD),
                ("iCtrlSpeed", wt.DWORD), ("dwReserved1", wt.DWORD), ("dwReserved2", wt.DWORD)]


class _HC(ctypes.Structure):  # HIGHCONTRASTW
    _fields_ = [("cbSize", wt.UINT), ("dwFlags", wt.DWORD), ("lpszDefaultScheme", wt.LPWSTR)]


user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
user32.SystemParametersInfoW.restype = wt.BOOL
HOTKEY_FLAGS = 0x4 | 0x8  # *_HOTKEYACTIVE | *_CONFIRMHOTKEY (same bits for every feature)
# option key -> (structure, SPI_GET..., SPI_SET..., what it is)
ACCESS_SHORTCUTS = {
    "sticky": (_SK, 0x003A, 0x003B, "Sticky Keys: press Shift 5 times"),
    "filter": (_FK, 0x0032, 0x0033, "Filter Keys: hold right Shift for 8 seconds"),
    "toggle": (_SK, 0x0034, 0x0035, "Toggle Keys: hold Num Lock for 5 seconds"),
    "mouse": (_MK, 0x0036, 0x0037, "Mouse Keys: Left Alt + Left Shift + Num Lock"),
    "contrast": (_HC, 0x0042, 0x0043, "High Contrast: Left Alt + Left Shift + Print Screen"),
}


class AccessibilityGuard:
    """Clears the keyboard-shortcut flags of Sticky/Filter/Toggle/Mouse Keys and High Contrast.
    Changes are made for this session only (not written to the profile) and the original
    flags are put back exactly by restore()."""

    def __init__(self):
        self.saved = {}  # key -> original dwFlags

    @staticmethod
    def _get(key):
        cls, get_id, _, _ = ACCESS_SHORTCUTS[key]
        st = cls()
        st.cbSize = ctypes.sizeof(cls)
        if not user32.SystemParametersInfoW(get_id, st.cbSize, ctypes.byref(st), 0):
            return None
        return st

    @staticmethod
    def _set(key, st):
        _, _, set_id, _ = ACCESS_SHORTCUTS[key]
        return bool(user32.SystemParametersInfoW(set_id, st.cbSize, ctypes.byref(st), 0))  # 0 = session only

    def apply(self, keys):
        """Turn off the shortcuts in `keys`; restore any that were muted before but aren't in `keys` now."""
        for key in list(self.saved):
            if key not in keys:
                self._restore_one(key)
        for key in keys:
            st = self._get(key)
            if st is None:
                continue
            if key not in self.saved:
                self.saved[key] = st.dwFlags
            if st.dwFlags & HOTKEY_FLAGS:
                st.dwFlags &= ~HOTKEY_FLAGS
                self._set(key, st)

    def _restore_one(self, key):
        st = self._get(key)
        orig = self.saved.pop(key)
        if st is not None and (st.dwFlags & HOTKEY_FLAGS) != (orig & HOTKEY_FLAGS):
            st.dwFlags = (st.dwFlags & ~HOTKEY_FLAGS) | (orig & HOTKEY_FLAGS)
            self._set(key, st)

    def restore(self):
        for key in list(self.saved):
            self._restore_one(key)

    @staticmethod
    def shortcut_enabled(key):
        st = AccessibilityGuard._get(key)
        return bool(st and st.dwFlags & 0x4)


class MoveInjector(threading.Thread):
    """Sends the inverted mouse movement. It must be its own thread: input sent from the thread that owns a
    low-level mouse hook has to wait for that same hook, which can't run while the thread is busy sending,
    so the thread blocks itself (and with it the hotkeys and any clicking thread)."""

    def __init__(self):
        super().__init__(daemon=True, name="input-sender")
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.dx = self.dy = 0
        self.recenter = False
        self.presses = []  # (vk, down) for Hold: key or mouse button presses / releases

    def press(self, vk, down):
        with self.lock:
            self.presses.append((vk, down))
        self.wake.set()

    def add(self, dx, dy, recenter=False):
        with self.lock:
            self.dx += dx
            self.dy += dy
            self.recenter = self.recenter or recenter
        self.wake.set()

    def clear(self):
        with self.lock:
            self.dx = self.dy = 0
            self.recenter = False

    def run(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            with self.lock:
                dx, dy, rc = self.dx, self.dy, self.recenter
                self.dx = self.dy = 0
                self.recenter = False
                presses, self.presses = self.presses, []
            for vk, down in presses:
                try:
                    if vk in MOUSE_VK_FLAGS:
                        fd, fu, xb = MOUSE_VK_FLAGS[vk]
                        _send(_mouse_input(fd if down else fu, data=xb))
                    elif down:
                        key_down(vk)
                    else:
                        key_up(vk)
                except Exception:
                    DIAG.error("hold key press")
            try:
                if dx or dy:
                    mouse_rel_move(dx, dy)
                if rc:
                    set_cursor(user32.GetSystemMetrics(SM_CXSCREEN) // 2, user32.GetSystemMetrics(SM_CYSCREEN) // 2)
            except Exception:
                DIAG.error("inverted mouse movement")


class InputHooks(threading.Thread):
    def __init__(self, on_key):
        super().__init__(daemon=True, name="hooks")
        self.on_key = on_key
        self.tid = None
        self.ready = threading.Event()
        self.kb_hook = None
        self.ms_hook = None
        self.down = set()
        self.block_win = False
        self.win_blocked = set()
        # inversion settings (read inside the mouse hook)
        self.invert_x = False
        self.invert_y = True
        self.recenter = False
        self.inv_on = False
        # Hold: lock keys / mouse buttons you're holding when the Hold hotkey is pressed
        self.hold_vk = None        # the Hold hotkey
        self.no_lock = set()       # keys that are never locked (ClunkyClicker's other hotkeys)
        self.hold_fixed = []       # keys / buttons to hold when the hotkey is pressed with nothing held
        self.locked = {}           # vk -> "down" (still physically held) | "kept" (release swallowed) |
                                   #       "virtual" (pressed by us) | "repress" (pressed again: next release ends it)
        self.capturing = False     # the app is waiting for a new hotkey: don't act on Hold / emergency stop
        self.panic_vk = None       # emergency stop hotkey
        self.on_panic = None       # callback run right here on the hook thread (must be quick, no input sending)
        self.on_event = None       # callback(kind, data) to the app (runs on this thread: must be quick)
        self.mover = MoveInjector()
        self.mover.start()
        self.pong = time.monotonic()
        self._kb_proc = HOOKPROC(self._kb)
        self._ms_proc = HOOKPROC(self._ms)
        self.hmod = kernel32.GetModuleHandleW(None)

    # keyboard: report fresh key-downs (auto-repeat filtered). Only the Windows keys are ever
    # swallowed, and only while Game mode's "block Windows key" is on.
    def _kb(self, code, wparam, lparam):
        if code == 0:
            info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            vk = info.vkCode
            ours = info.dwExtraInfo == MAGIC  # keys ClunkyClicker itself sent (macro key steps)
            # Software keys from on-screen / touch keyboards count like real ones; only our own are ignored.
            if vk in (0x5B, 0x5C) and not ours:
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN) and self.block_win:
                    self.win_blocked.add(vk)
                    return 1
                if wparam in (WM_KEYUP, WM_SYSKEYUP) and vk in self.win_blocked:
                    self.win_blocked.discard(vk)  # swallow the matching key-up too, so nothing gets stuck
                    return 1
            if not ours:
                is_down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                if is_down and vk == self.panic_vk and vk not in self.down and not self.capturing:
                    self._panic()
                if is_down and vk == self.hold_vk and vk not in self.down and not self.capturing:
                    self._hold_hotkey()
                st = self.locked.get(vk)
                if st:
                    if is_down and st in ("kept", "virtual"):
                        self.locked[vk] = "repress"  # pressed again: its next release ends the hold
                    elif not is_down and st == "down":
                        self.locked[vk] = "kept"  # you let go: swallow the release so it stays held
                        self.down.discard(vk)
                        return 1
                    elif not is_down and st == "repress":
                        del self.locked[vk]
                        self._hold_changed("released", [vk])
                if is_down:
                    if vk not in self.down:
                        self.down.add(vk)
                        try:
                            self.on_key(vk)
                        except Exception:
                            DIAG.error("hotkey handler")
                elif wparam in (WM_KEYUP, WM_SYSKEYUP):
                    self.down.discard(vk)
        return user32.CallNextHookEx(None, code, wparam, lparam)

    # mouse: swallow real movement; the flipped movement is sent by the MoveInjector thread. This thread (which
    # owns the hooks) must never send input itself: that input would wait for this thread's own hook and
    # deadlock it, freezing the hotkeys and any clicking thread whose input then waits forever too.
    def _ms(self, code, wparam, lparam):
        if code == 0 and wparam != WM_MOUSEMOVE and self.locked:
            info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if info.dwExtraInfo != MAGIC:
                if wparam in (0x20B, 0x20C):  # X buttons (back / forward)
                    btn, is_down = (5 if (info.mouseData >> 16) == 1 else 6), wparam == 0x20B
                else:
                    btn, is_down = MOUSE_BTN_MSG.get(wparam, (None, False))
                st = self.locked.get(btn)
                if st:
                    if is_down and st in ("kept", "virtual"):
                        self.locked[btn] = "repress"
                    elif not is_down and st == "down":
                        self.locked[btn] = "kept"
                        return 1
                    elif not is_down and st == "repress":
                        del self.locked[btn]
                        self._hold_changed("released", [btn])
                        user32.PostThreadMessageW(self.tid, MSG_UPDATE_MOUSE, 0, 0)
        if code == 0 and wparam == WM_MOUSEMOVE and self.inv_on:
            info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if info.dwExtraInfo != MAGIC and not (info.flags & LLMHF_INJECTED):
                cx, cy = get_cursor()
                dx = info.pt.x - cx
                dy = info.pt.y - cy
                if self.invert_x:
                    dx = -dx
                if self.invert_y:
                    dy = -dy
                rc = False
                if self.recenter:
                    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
                    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
                    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
                    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
                    m = 80
                    rc = cx < vx + m or cy < vy + m or cx > vx + vw - m or cy > vy + vh - m
                if dx or dy or rc:
                    self.mover.add(dx, dy, rc)
                return 1  # block the original (un-inverted) movement
        return user32.CallNextHookEx(None, code, wparam, lparam)

    # ---- Hold (runs on this thread; the actual key / button presses go through self.mover) ----
    def _hold_hotkey(self):
        held = [v for v in self.down if v != self.hold_vk and v not in self.no_lock and v not in (0x5B, 0x5C)
                and v not in self.locked]
        held += [v for v in MOUSE_VKS if v not in self.locked and user32.GetAsyncKeyState(v) & 0x8000]
        if held:
            for v in held:
                self.locked[v] = "down"
            self._hold_changed("locked", held)
        elif self.locked:
            self._release_hold("hotkey")
        elif self.hold_fixed:
            fixed = [v for v in self.hold_fixed if v not in self.locked]
            for v in fixed:
                self.locked[v] = "virtual"
                self.mover.press(v, True)
            self._hold_changed("locked (fixed keys)", fixed)
        if any(v in MOUSE_VKS for v in self.locked):
            user32.PostThreadMessageW(self.tid, MSG_UPDATE_MOUSE, 0, 0)

    def _release_hold(self, reason):
        if not self.locked:
            return
        gone = list(self.locked)
        for v, st in self.locked.items():
            if st in ("kept", "virtual"):  # Windows thinks it's still down: send the release
                self.mover.press(v, False)
        self.locked.clear()  # "down" / "repress": your own release will come through normally
        self._hold_changed(f"released ({reason})", gone)
        user32.PostThreadMessageW(self.tid, MSG_UPDATE_MOUSE, 0, 0)

    def _hold_changed(self, what, vks):
        if self.on_event:
            try:
                self.on_event("hold", (what, [vk_name(v) for v in vks], [vk_name(v) for v in self.locked]))
            except Exception:
                DIAG.error("hold event")

    def _panic(self):
        """Emergency stop, done here on the hook thread so it works even if the window has frozen."""
        self.inv_on = False
        user32.PostThreadMessageW(self.tid, MSG_UPDATE_MOUSE, 0, 0)  # (un)hook outside the hook procedure
        self.mover.clear()
        self._release_hold("emergency stop")
        if self.on_panic:
            try:
                self.on_panic()
            except Exception:
                DIAG.error("emergency stop")

    def _update_mouse_hook(self):
        self._set_mouse_hook(self.inv_on or any(v in MOUSE_VKS for v in self.locked))

    def release_hold(self):
        """From any thread: let go of everything held."""
        if self.tid:
            user32.PostThreadMessageW(self.tid, MSG_RELEASE_HOLD, 0, 0)

    def _set_mouse_hook(self, on):
        if on and not self.ms_hook:
            self.ms_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._ms_proc, self.hmod, 0)
        elif not on and self.ms_hook:
            user32.UnhookWindowsHookEx(self.ms_hook)
            self.ms_hook = None

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        self.kb_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_proc, self.hmod, 0)
        msg = wt.MSG()
        # make sure the thread has a message queue before anyone posts to it
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self.ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == MSG_SET_MOUSE_HOOK:
                self.inv_on = bool(msg.wParam)
                self._update_mouse_hook()
                self.mover.clear()
                continue
            if msg.message == MSG_UPDATE_MOUSE:
                self._update_mouse_hook()
                continue
            if msg.message == MSG_RELEASE_HOLD:
                self._release_hold("app")
                continue
            if msg.message == MSG_PING:
                self.pong = time.monotonic()
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._set_mouse_hook(False)
        if self.kb_hook:
            user32.UnhookWindowsHookEx(self.kb_hook)

    def set_inversion(self, on):
        """Mouse hook is only installed while inversion is on or a mouse button is held (zero overhead otherwise)."""
        self.ready.wait(2)
        user32.PostThreadMessageW(self.tid, MSG_SET_MOUSE_HOOK, 1 if on else 0, 0)

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# --------------------------------------------------------------------------------------
# Click engines (run on worker threads, never touch Tk)
# --------------------------------------------------------------------------------------
def do_click(button, double, hold_ms, stop_evt):
    for _ in range(2 if double else 1):
        if hold_ms > 0:
            mouse_down(button)
            precise_wait(time.perf_counter() + hold_ms / 1000.0, threading.Event())
            mouse_up(button)
        else:
            mouse_click(button)


class Worker:
    """One background job at a time (autoclicker or macro)."""

    def __init__(self):
        self.stop_evt = threading.Event()
        self.thread = None
        self.kind = None
        self.status = {}

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, kind, target, *args):
        self.stop()
        self.stop_evt = threading.Event()
        self.kind = kind
        self.status = {"clicks": 0, "msg": "", "started": time.perf_counter(), "kind": kind}
        self.thread = threading.Thread(target=self._wrap, args=(target, self.stop_evt, self.status) + args,
                                       daemon=True, name=kind)
        self.thread.start()

    @staticmethod
    def _wrap(target, stop_evt, status, *args):
        winmm.timeBeginPeriod(1)  # 1 ms timer resolution only while clicking (saves power the rest of the time)
        try:
            target(stop_evt, status, *args)
        except Exception as e:  # surface errors in the status bar instead of dying silently
            status["msg"] = f"Error: {e}"
            DIAG.error(f"{status.get('kind', 'job')} thread")
        finally:
            winmm.timeEndPeriod(1)
            dur = time.perf_counter() - status.get("started", time.perf_counter())
            n = status.get("clicks", 0)
            DIAG.log("JOB", f"{status.get('kind', 'job')} ended after {fmt_secs(dur)}: {n:,} clicks "
                            f"({n / max(dur, 0.001):,.0f}/s average); reason: {status.get('msg') or status.get('end_reason') or 'stopped by user'}")

    def stop(self):
        self.stop_evt.set()
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=1.0)
            if self.thread.is_alive():
                frame = sys._current_frames().get(self.thread.ident)
                DIAG.log("STALL", f"{self.kind} thread did not stop within 1 s; it is at:\n" +
                         ("".join(traceback.format_stack(frame)).rstrip() if frame else "(no stack)"))


def run_clicker(stop, st, cfg):
    precise = cfg.get("precise", False) or cfg["interval"] < PRECISE_BELOW_MS
    n = 0
    nxt = t0 = time.perf_counter()
    jitter = cfg["jitter"]
    while not stop.is_set():
        if cfg.get("limit_secs") and time.perf_counter() - t0 >= cfg["limit_secs"]:
            st["msg"] = f"Done: {n:,} clicks in {fmt_secs(cfg['limit_secs'])}"
            return
        if cfg["failsafe"] and in_failsafe_corner():
            st["msg"] = "Failsafe: cursor hit the top-left corner"
            return
        if cfg["fixed"]:
            set_cursor(cfg["x"], cfg["y"])
        do_click(cfg["button"], cfg["double"], cfg["hold"], stop)
        n += 1
        st["clicks"] = n
        if cfg["limit"] and n >= cfg["limit"]:
            st["msg"] = f"Done: {n} clicks"
            return
        iv = cfg["interval"] + (random.uniform(-jitter, jitter) if jitter else 0)
        nxt += max(1.0, iv) / 1000.0
        now = time.perf_counter()
        if nxt < now:  # fell behind: don't burst to catch up
            nxt = now
        if not precise_wait(nxt, stop, precise):
            return
        late = time.perf_counter() - nxt  # how late this click is (diagnostics)
        st["late_sum"] = st.get("late_sum", 0) + late
        st["late_n"] = st.get("late_n", 0) + 1
        if late > st.get("late_max", 0):
            st["late_max"] = late


def run_macro(stop, st, steps, repeats, failsafe, precise_all=False):
    """Execute macro steps. repeats=0 means loop forever."""
    total = 0
    run = 0
    while not stop.is_set() and (repeats == 0 or run < repeats):
        run += 1
        pc = 0
        loop_counts = {}
        while pc < len(steps):
            if stop.is_set():
                return
            s = steps[pc]
            t = s["type"]
            st["step"] = f"run {run}{'' if repeats == 0 else '/' + str(repeats)} · step {pc + 1}/{len(steps)}"
            if t in ("click", "key", "scroll"):
                by_time = s.get("repeat_by") == "Seconds" and t in ("click", "key")
                count = max(1, int(s.get("count", 1)))
                seconds = max(0.001, float(s.get("seconds", 1)))
                interval = max(1, int(s.get("interval", 15))) / 1000.0
                precise = precise_all or interval * 1000 < PRECISE_BELOW_MS
                if t == "click" and not s.get("use_current"):
                    set_cursor(s["x"], s["y"])
                vk = parse_key(s["key"]) if t == "key" else None
                nxt = t0 = time.perf_counter()
                end = t0 + seconds
                i = -1
                while True:
                    i += 1
                    if by_time:
                        if time.perf_counter() >= end:
                            break
                    elif i >= count:
                        break
                    if failsafe and in_failsafe_corner():
                        st["msg"] = "Failsafe: cursor hit the top-left corner"
                        stop.set()
                        return
                    if t == "click":
                        if not s.get("use_current"):
                            set_cursor(s["x"], s["y"])
                        do_click(s.get("button", "Left"), s.get("double", False), 0, stop)
                        total += 1
                        st["clicks"] = total
                    elif t == "key":
                        key_down(vk)
                        hold = max(0, int(s.get("hold", 30))) / 1000.0
                        precise_wait(time.perf_counter() + hold, stop)
                        key_up(vk)
                    else:
                        mouse_scroll(int(s.get("amount", 1)))
                    prog = (f"{time.perf_counter() - t0:.1f}/{seconds:g} s" if by_time else f"{i + 1}/{count}")
                    st["step"] = (f"run {run}{'' if repeats == 0 else '/' + str(repeats)} · "
                                  f"step {pc + 1}/{len(steps)} · {prog}")
                    nxt += interval
                    now = time.perf_counter()
                    if nxt < now:
                        nxt = now
                    if not precise_wait(nxt, stop, precise):
                        return
                pc += 1
            elif t == "move":
                set_cursor(s["x"], s["y"])
                pc += 1
            elif t == "wait":
                if not precise_wait(time.perf_counter() + max(0, int(s["ms"])) / 1000.0, stop, precise_all):
                    return
                pc += 1
            elif t == "loop":
                target = int(s["to_step"]) - 1
                times = max(1, int(s["times"]))
                if not (0 <= target <= pc):
                    raise ValueError(f"Step {pc + 1}: loop target {target + 1} must be between 1 and {pc + 1}")
                done = loop_counts.get(pc, 1)
                if done < times:
                    loop_counts[pc] = done + 1
                    # reset any inner loops inside the block we are jumping back over
                    for k in [k for k in loop_counts if target <= k < pc]:
                        del loop_counts[k]
                    pc = target
                else:
                    loop_counts.pop(pc, None)
                    pc += 1
            else:
                pc += 1
    st["msg"] = f"Macro finished ({total} clicks)"


# --------------------------------------------------------------------------------------
# Macro step definitions
# --------------------------------------------------------------------------------------
STEP_TYPES = ["click", "move", "wait", "key", "scroll", "loop"]
STEP_LABELS = {"click": "Click", "move": "Move", "wait": "Wait", "key": "Key press",
               "scroll": "Scroll", "loop": "Loop back"}
STEP_DEFAULTS = {
    "click": {"x": 0, "y": 0, "use_current": False, "button": "Left", "double": False, "repeat_by": "Clicks",
              "count": 1, "seconds": 10, "interval": 15},
    "move": {"x": 0, "y": 0},
    "wait": {"ms": 500},
    "key": {"key": "SPACE", "repeat_by": "Clicks", "count": 1, "seconds": 10, "interval": 50, "hold": 30},
    "scroll": {"amount": -1, "count": 1, "interval": 50},
    "loop": {"to_step": 1, "times": 2},
}
STEP_FIELDS = {
    "click": [("x", "X", "int"), ("y", "Y", "int"),
              ("use_current", "Click wherever the cursor is (ignore X/Y)", "bool"),
              ("button", "Button", "choice:Left,Right,Middle"), ("double", "Double-click", "bool"),
              ("repeat_by", "Repeat by", "choice:Clicks,Seconds"), ("count", "Number of clicks", "int"),
              ("seconds", "Keep clicking for (seconds)", "float"), ("interval", "Delay between clicks (ms)", "int")],
    "move": [("x", "X", "int"), ("y", "Y", "int")],
    "wait": [("ms", "Wait (ms)", "int")],
    "key": [("key", "Key (E, SPACE, F5, ENTER, NUM1...)", "str"), ("repeat_by", "Repeat by", "choice:Clicks,Seconds"),
            ("count", "Number of presses", "int"), ("seconds", "Keep pressing for (seconds)", "float"),
            ("interval", "Delay between presses (ms)", "int"), ("hold", "Hold each press (ms)", "int")],
    "scroll": [("amount", "Notches (+ up, - down)", "int"), ("count", "Repeat", "int"),
               ("interval", "Delay between (ms)", "int")],
    "loop": [("to_step", "Jump back to step #", "int"), ("times", "Run that block N times total", "int")],
}


def fmt_secs(sec):
    if sec < 1:
        return f"{sec * 1000:.0f} ms"
    if sec < 60:
        return f"{sec:.1f} s" if sec < 10 else f"{sec:.0f} s"
    m, s_ = divmod(int(round(sec)), 60)
    if m < 60:
        return f"{m}:{s_:02d} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}:{m:02d}:{s_:02d} h"
    d, h = divmod(h, 24)
    return f"{d} d {h}:{m:02d}:{s_:02d} h"


def fmt_rate(ms):
    r = 1000.0 / max(1, ms)
    return f"{r:.1f}/s" if r < 100 else f"{r:.0f}/s"


def step_estimate(s):
    """(per-second rate text, estimate text) for click/key steps."""
    iv = max(1, int(s.get("interval", 15)))
    per = 2 if s.get("double") else 1
    if s.get("repeat_by") == "Seconds":
        n = int(float(s.get("seconds", 0)) * 1000 / iv) * per
        return fmt_rate(iv / per), f"≈{n:,} {'clicks' if s['type'] == 'click' else 'presses'}"
    return fmt_rate(iv / per), f"≈{fmt_secs(int(s.get('count', 1)) * iv / 1000)}"


def describe_step(s):
    t = s["type"]
    if t == "click":
        where = "cursor" if s.get("use_current") else f"({s['x']}, {s['y']})"
        kind = s.get("button", "Left") + (" double" if s.get("double") else "")
        rate, est = step_estimate(s)
        if s.get("repeat_by") == "Seconds":
            return f"{kind}-click for {float(s['seconds']):g} s at {where}, every {s['interval']} ms  ({rate}, {est})"
        return f"{kind}-click ×{int(s['count']):,} at {where}, every {s['interval']} ms  ({rate}, {est})"
    if t == "move":
        return f"Move cursor to ({s['x']}, {s['y']})"
    if t == "wait":
        return f"Wait {s['ms']} ms"
    if t == "key":
        if s.get("repeat_by") == "Seconds":
            return f"Press {s['key']} for {float(s['seconds']):g} s, every {s['interval']} ms  ({step_estimate(s)[1]})"
        return f"Press {s['key']} ×{s['count']}, every {s['interval']} ms"
    if t == "scroll":
        d = "up" if int(s["amount"]) > 0 else "down"
        return f"Scroll {d} {abs(int(s['amount']))} ×{s['count']}, every {s['interval']} ms"
    if t == "loop":
        return f"Loop back to step {s['to_step']} — run block {s['times']}× total"
    return str(s)


# --------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------
# Portable: everything lives next to ClunkyClicker.exe (or the .pyw when run from source).
APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
CONFIG_DIR = APP_DIR
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings.json")

DEFAULTS = {
    "interval": 15, "jitter": 0, "button": "Left", "click_type": "Single", "hold": 0,
    "repeat_mode": "forever", "repeat_count": 1000, "repeat_secs": 30,
    "pos_mode": "current", "fixed_x": 0, "fixed_y": 0,
    "hk_clicker": "F6", "hk_invert": "F7", "hk_macro": "F8", "hk_capture": "F9",
    "invert_y": True, "invert_x": False, "recenter": False,
    "failsafe": True, "beep": True, "topmost": False,
    "macro": [], "macro_repeat": 0,
    "cap_button": "Left", "cap_count": 1, "cap_interval": 15, "cap_unit": "clicks",
    "awake": False, "awake_minutes": 5, "awake_method": "Mouse wiggle (1 px and back)",
    "hk_shot": "SCROLLLOCK", "shot_mode": "Select area", "shot_save": True, "shot_clip": True,
    "shot_dir": os.path.join(APP_DIR, "screenshots"), "shot_hide": True,
    "close_to_tray": True, "tray_hint_shown": False, "theme": "system",
    "hk_game": "NONE", "game_on": False, "game_win": True, "game_sticky": True, "game_filter": True,
    "game_toggle": True, "game_mouse": True, "game_contrast": True,
    "tips_on": True, "tips_delay": 1000, "precise_timing": False,
    "diag_on": False, "stop_on_target_exit": True,
    "hk_hold": "INSERT", "hold_release_focus": True, "hold_fixed": "",
    "hk_panic": "NONE", "panic_exit": False, "count_apps": False, "win_size": "",
}

HOTKEY_KEYS = ["hk_clicker", "hk_invert", "hk_macro", "hk_capture", "hk_shot", "hk_game", "hk_hold", "hk_panic"]
AWAKE_METHODS = ["Mouse wiggle (1 px and back)", "F15 key (types nothing)"]


# --------------------------------------------------------------------------------------
# Lifetime click stats (raw input), tray icon, single instance, start with Windows
# --------------------------------------------------------------------------------------
import winreg  # noqa: E402

shell32 = ctypes.WinDLL("shell32", use_last_error=True)

WM_NULL, WM_DESTROY, WM_ENDSESSION, WM_INPUT, WM_CLOSE = 0x0000, 0x0002, 0x0016, 0x00FF, 0x0010
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0202, 0x0203, 0x0205
WM_TRAY = WM_APP + 2
RID_INPUT, RIM_TYPEMOUSE, RIDEV_INPUTSINK = 0x10000003, 0, 0x00000100
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
MF_STRING, MF_CHECKED, MF_SEPARATOR = 0x0, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x2, 0x80, 0x100
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40
SM_CXSMICON = 49
ERROR_ALREADY_EXISTS = 183
HIDDEN_CLASS = "ClunkyClickerHiddenWindow"

# raw mouse button-down flags -> button name
RAW_DOWN = ((0x0001, "left"), (0x0004, "right"), (0x0010, "middle"), (0x0040, "x1"), (0x0100, "x2"))

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT), ("dwFlags", wt.DWORD), ("hwndTarget", wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wt.DWORD), ("dwSize", wt.DWORD), ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [("usFlags", wt.USHORT), ("_pad", wt.USHORT), ("usButtonFlags", wt.USHORT),
                ("usButtonData", wt.USHORT), ("ulRawButtons", wt.ULONG), ("lLastX", wt.LONG),
                ("lLastY", wt.LONG), ("ulExtraInformation", wt.ULONG)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE), ("_spare", ctypes.c_byte * 32)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_ubyte * 16), ("hBalloonIcon", wt.HICON)]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowW.restype = wt.HWND
user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
user32.RegisterWindowMessageW.restype = wt.UINT
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]
user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT), wt.UINT]
user32.GetRawInputData.restype = wt.UINT
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = ctypes.c_int
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
user32.LoadIconW.restype = wt.HICON
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
kernel32.CreateMutexW.restype = wt.HANDLE


# ---- identifying the device a raw click came from ----
hid = ctypes.WinDLL("hid")
RIDI_DEVICENAME = 0x20000007
user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT)]
user32.GetRawInputDeviceInfoW.restype = wt.UINT
kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
kernel32.CreateFileW.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
hid.HidD_GetProductString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid.HidD_GetProductString.restype = wt.BOOLEAN
hid.HidD_GetManufacturerString.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]
hid.HidD_GetManufacturerString.restype = wt.BOOLEAN
INVALID_HANDLE = ctypes.c_void_p(-1).value
_VID_RE = re.compile(r"VID[_&](?:0002|02|0001|01)?([0-9A-F]{4})(?![0-9A-F])", re.I)
_PID_RE = re.compile(r"PID[_&]([0-9A-F]{4})", re.I)


def describe_raw_device(hdev):
    """(key, friendly name) for a raw-input device handle.
    key is stable across USB ports / replugging (VID+PID when available)."""
    size = wt.UINT(0)
    user32.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, None, ctypes.byref(size))
    buf = ctypes.create_unicode_buffer(size.value + 1)
    user32.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, buf, ctypes.byref(size))
    path = buf.value or ""
    vm, pm = _VID_RE.search(path), _PID_RE.search(path)
    vid = vm.group(1).upper() if vm else None
    pid = pm.group(1).upper() if pm else None
    product = maker = ""
    if path:
        h = kernel32.CreateFileW(path, 0, 3, None, 3, 0, None)  # no access needed for HID strings
        if h and h != INVALID_HANDLE:
            try:
                sb = ctypes.create_unicode_buffer(128)
                if hid.HidD_GetProductString(h, sb, ctypes.sizeof(sb)):
                    product = sb.value.strip()
                sb = ctypes.create_unicode_buffer(128)
                if hid.HidD_GetManufacturerString(h, sb, ctypes.sizeof(sb)):
                    maker = sb.value.strip()
            finally:
                kernel32.CloseHandle(h)
    if vid and pid:
        key = f"VID_{vid}&PID_{pid}"
        if key in DETECTED_NAMES:  # a Logitech receiver we've asked: credit the actual mouse
            return DETECTED_NAMES[key]
    else:
        parts = path.split("#")
        key = (parts[1] if len(parts) > 2 else path)[:96] or "unknown"
    if product and maker and not product.lower().startswith(maker.lower().split()[0]):
        name = f"{maker} {product}"
    else:
        name = product or ("Mouse " + (f"VID {vid} · PID {pid}" if vid else key))
    if "{00001124" in path.upper() or "{00001812" in path.upper() or "BTH" in path.upper():
        name += " (Bluetooth)"
    return key, name


# ---- Logitech receivers: ask which mouse is paired (HID++ 1.0 receiver registers) ----
# Windows only sees the USB receiver; the receiver itself knows what's paired to it.
# Read-only: we only read the receiver's pairing register (0xB5), the same thing Logitech
# Options / Solaar do. Nothing is changed on the receiver or the mouse.
class HIDP_CAPS(ctypes.Structure):
    _fields_ = [("Usage", wt.USHORT), ("UsagePage", wt.USHORT), ("InputReportByteLength", wt.USHORT),
                ("OutputReportByteLength", wt.USHORT), ("FeatureReportByteLength", wt.USHORT),
                ("Reserved", wt.USHORT * 17), ("_rest", wt.USHORT * 10)]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ULONG_PTR), ("InternalHigh", ULONG_PTR), ("Offset", wt.DWORD),
                ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("hDevice", wt.HANDLE), ("dwType", wt.DWORD)]


hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
hid.HidP_GetCaps.restype = ctypes.c_long
user32.GetRawInputDeviceList.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.UINT), wt.UINT]
user32.GetRawInputDeviceList.restype = wt.UINT
kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
kernel32.CreateEventW.restype = wt.HANDLE
kernel32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
kernel32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(OVERLAPPED)]
kernel32.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED)]
kernel32.ResetEvent.argtypes = [wt.HANDLE]

LOGI_RECEIVERS = {"C52B": "Unifying receiver", "C532": "Unifying receiver", "C534": "Nano receiver",
                  "C52F": "Nano receiver", "C531": "Nano receiver", "C517": "receiver", "C539": "Lightspeed receiver",
                  "C53A": "Lightspeed receiver", "C53F": "Lightspeed receiver", "C545": "Lightspeed receiver",
                  "C547": "Lightspeed receiver", "C541": "Lightspeed receiver"}
HIDPP_POINTING_KINDS = {0x2: "mouse", 0x8: "trackball", 0x9: "touchpad"}
DETECTED_NAMES = {}   # receiver key "VID_046D&PID_C52B" -> (device key "LOGI_406D", "Logitech M705")


def _hid_paths():
    n = wt.UINT(0)
    user32.GetRawInputDeviceList(None, ctypes.byref(n), ctypes.sizeof(RAWINPUTDEVICELIST))
    arr = (RAWINPUTDEVICELIST * max(1, n.value))()
    got = user32.GetRawInputDeviceList(arr, ctypes.byref(n), ctypes.sizeof(RAWINPUTDEVICELIST))
    paths = []
    for d in arr[:got if got != 0xFFFFFFFF else 0]:
        size = wt.UINT(0)
        user32.GetRawInputDeviceInfoW(d.hDevice, RIDI_DEVICENAME, None, ctypes.byref(size))
        buf = ctypes.create_unicode_buffer(size.value + 1)
        user32.GetRawInputDeviceInfoW(d.hDevice, RIDI_DEVICENAME, buf, ctypes.byref(size))
        if buf.value:
            paths.append(buf.value)
    return paths


class _HidHandle:
    def __init__(self, path):
        self.h = kernel32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)  # R/W, shared, OVERLAPPED
        self.ok = bool(self.h) and self.h != INVALID_HANDLE
        self.caps = HIDP_CAPS()
        if self.ok:
            pp = ctypes.c_void_p()
            if hid.HidD_GetPreparsedData(self.h, ctypes.byref(pp)):
                hid.HidP_GetCaps(pp, ctypes.byref(self.caps))
                hid.HidD_FreePreparsedData(pp)
        self.ev = kernel32.CreateEventW(None, True, False, None)
        self._rbuf = None
        self._rov = None

    def write(self, data, timeout=500):
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        ov = OVERLAPPED(hEvent=self.ev)
        kernel32.ResetEvent(self.ev)
        kernel32.WriteFile(self.h, buf, len(data), None, ctypes.byref(ov))
        if kernel32.WaitForSingleObject(self.ev, timeout) != 0:
            kernel32.CancelIoEx(self.h, ctypes.byref(ov))
            return False
        n = wt.DWORD(0)
        return bool(kernel32.GetOverlappedResult(self.h, ctypes.byref(ov), ctypes.byref(n), False))

    def start_read(self):
        size = self.caps.InputReportByteLength or 20
        self._rbuf = ctypes.create_string_buffer(size)
        self._rov = OVERLAPPED(hEvent=kernel32.CreateEventW(None, True, False, None))
        kernel32.ReadFile(self.h, self._rbuf, size, None, ctypes.byref(self._rov))

    def poll_read(self):
        """Return a finished report (bytes) or None; re-arms the read after each report."""
        if self._rov is None:
            self.start_read()
        if kernel32.WaitForSingleObject(self._rov.hEvent, 0) != 0:
            return None
        n = wt.DWORD(0)
        ok = kernel32.GetOverlappedResult(self.h, ctypes.byref(self._rov), ctypes.byref(n), False)
        data = self._rbuf.raw[:n.value] if ok else None
        kernel32.CloseHandle(self._rov.hEvent)
        self._rov = None
        self.start_read()
        return data

    def close(self):
        if self._rov is not None:
            kernel32.CancelIoEx(self.h, ctypes.byref(self._rov))
            n = wt.DWORD(0)
            kernel32.GetOverlappedResult(self.h, ctypes.byref(self._rov), ctypes.byref(n), True)
            kernel32.CloseHandle(self._rov.hEvent)
        if self.ok:
            kernel32.CloseHandle(self.h)
        kernel32.CloseHandle(self.ev)


def _hidpp_read_register(short, readers, reg, param, timeout=0.6):
    """HID++ 1.0 'get long register' to the receiver (device index 0xFF). Returns the reply
    payload (bytes after the register number) or None on error / no reply."""
    if not short.write([0x10, 0xFF, 0x83, reg, param, 0, 0]):
        return None
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        for r in readers:
            rep = r.poll_read()
            if not rep or len(rep) < 5 or rep[1] != 0xFF:
                continue
            if rep[0] == 0x11 and rep[2] == 0x83 and rep[3] == reg and rep[4] == param:
                return rep[4:]
            if rep[0] == 0x10 and rep[2] == 0x8F and rep[3] == 0x83 and rep[4] == reg:
                return None  # receiver says: no such device / register
        time.sleep(0.005)
    return None


def _hidpp20_request(short, readers, dev, feat_idx, func, params=b"", timeout=0.6):
    """HID++ 2.0 request to paired device `dev`. Returns the reply payload (after func byte) or None."""
    swid = 0x0A
    msg = bytes([0x10, dev, feat_idx, (func << 4) | swid]) + bytes(params)
    if not short.write((msg + bytes(7))[:7]):
        return None
    end = time.perf_counter() + timeout
    while time.perf_counter() < end:
        for r in readers:
            rep = r.poll_read()
            if not rep or len(rep) < 4 or rep[1] != dev:
                continue
            if rep[2] == feat_idx and rep[3] == ((func << 4) | swid):
                return rep[4:]
            if rep[2] == 0xFF or (rep[0] == 0x10 and rep[2] == 0x8F):  # 2.0 error / device only speaks 1.0
                return None
        time.sleep(0.005)
    return None


def _hidpp20_device_name(short, readers, dev):
    """Marketing name via feature 0x0005 (DEVICE_NAME), e.g. 'Wireless Mouse M275'. Needs the device awake."""
    r = _hidpp20_request(short, readers, dev, 0x00, 0, b"\x00\x05")  # root.getFeature(0x0005)
    if not r or not r[0]:
        return ""
    idx = r[0]
    r = _hidpp20_request(short, readers, dev, idx, 0)  # getDeviceNameCount
    if not r:
        return ""
    total, name = r[0], b""
    while len(name) < total:
        r = _hidpp20_request(short, readers, dev, idx, 1, bytes([len(name)]))  # getDeviceName(offset)
        if not r:
            break
        chunk = r[:total - len(name)]
        if not chunk:
            break
        name += chunk
    return name.decode("utf-8", "replace").strip("\x00 ")


def probe_logitech_receivers(log=None):
    """{receiver key: (device key, friendly name)} for every Logitech receiver plugged in.
    With one pointing device on a receiver, the device key is that mouse's wireless ID ("LOGI_406D"),
    so a mouse keeps its own row even if it's moved to another receiver."""
    found = {}
    groups = {}
    for path in _hid_paths():
        vm, pm = _VID_RE.search(path), _PID_RE.search(path)
        if not (vm and pm) or vm.group(1).upper() != "046D" or pm.group(1).upper() not in LOGI_RECEIVERS:
            continue
        groups.setdefault(pm.group(1).upper(), []).append(path)
    for pid, paths in groups.items():
        handles = [_HidHandle(p) for p in paths]
        try:
            vendor = [h for h in handles if h.ok and h.caps.UsagePage == 0xFF00]
            short = next((h for h in vendor if h.caps.Usage == 0x0001), None)
            readers = [h for h in vendor if h.caps.Usage in (0x0001, 0x0002)]
            if log:
                log(f"PID {pid}: {len(paths)} collections, HID++ short={'yes' if short else 'no'}, readers={len(readers)}")
            if not short:
                continue
            for r in readers:
                r.start_read()
            names = []
            for n in range(6):
                info = _hidpp_read_register(short, readers, 0xB5, 0x20 + n)
                if not info:
                    continue
                kind = info[7] & 0x0F if len(info) > 7 else 0
                wpid = info[3:5].hex().upper() if len(info) > 4 else "?"
                nm = _hidpp_read_register(short, readers, 0xB5, 0x40 + n)
                name = ""
                if nm and len(nm) > 2:
                    name = nm[2:2 + nm[1]].decode("ascii", "replace").strip("\x00 ")
                if kind in HIDPP_POINTING_KINDS and (not name or name.lower() in ("wireless mouse", "mouse")):
                    full = _hidpp20_device_name(short, readers, n + 1)  # ask the mouse itself
                    if log:
                        log(f"  slot {n + 1}: asked the device itself -> {full!r}")
                    if full:
                        name = full
                if log:
                    log(f"  slot {n + 1}: wpid {wpid}, kind {kind:#x} ({HIDPP_POINTING_KINDS.get(kind, 'other')}), name {name!r}")
                if kind in HIDPP_POINTING_KINDS:
                    label = name or HIDPP_POINTING_KINDS[kind].title()
                    if not label.lower().startswith("logitech"):
                        label = f"Logitech {label}"
                    if label.lower() in ("logitech wireless mouse", "logitech mouse", "logitech touchpad", "logitech trackball"):
                        label += f" (ID {wpid})"  # the device only knows a generic name
                    names.append((wpid, label))
            if len(names) == 1:
                found[f"VID_046D&PID_{pid}"] = (f"LOGI_{names[0][0]}", names[0][1])
            elif names:
                found[f"VID_046D&PID_{pid}"] = (f"VID_046D&PID_{pid}", " + ".join(n for _, n in names))
        except Exception as e:
            if log:
                log(f"PID {pid}: error {e!r}")
        finally:
            for h in handles:
                h.close()
    DETECTED_NAMES.update(found)
    return found


def resource_path(name):
    """A file bundled into the exe (PyInstaller --add-data) or sitting beside the script."""
    base = getattr(sys, "_MEIPASS", APP_DIR)
    p = os.path.join(base, name)
    return p if os.path.exists(p) else os.path.join(APP_DIR, name)


ICON_FILE = "clunkyclicker.ico"


class ClickStats:
    """Lifetime click counts, persisted to stats.json beside the app.
    physical = from a real mouse; clunky = sent by ClunkyClicker; other = sent by some other program."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.dirty = False
        self.session = {"physical": 0, "clunky": 0, "other": 0}
        self.data = self._fresh()
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            for k, v in self._fresh().items():
                if isinstance(v, dict):
                    v.update(loaded.get(k, {}))
                    loaded[k] = v
                else:
                    loaded.setdefault(k, v)
            self.data = loaded
        except Exception:
            pass

    @staticmethod
    def _fresh():
        return {"since": time.strftime("%Y-%m-%d"), "physical": 0, "clunky": 0, "other": 0,
                "buttons": {"left": 0, "right": 0, "middle": 0, "x1": 0, "x2": 0}, "days": {}, "devices": {},
                "apps": {}}

    def add(self, kind, button, n=1, device=None, app=None):
        today = time.strftime("%Y-%m-%d")
        idx = {"physical": 0, "clunky": 1, "other": 2}[kind]
        with self.lock:
            d = self.data
            day = d["days"].get(today)
            if day is None:
                day = d["days"][today] = [0, 0, 0]
            day[idx] += n
            d[kind] += n
            if kind == "physical":
                d["buttons"][button] = d["buttons"].get(button, 0) + n
                if device:
                    key, name = device
                    dev = d["devices"].get(key)
                    if dev is None:
                        dev = d["devices"][key] = {"name": name, "alias": "", "clicks": 0, "first": today,
                                                   "buttons": {}}
                    dev["name"] = name
                    dev["clicks"] += n
                    dev["last"] = today
                    dev["buttons"][button] = dev["buttons"].get(button, 0) + n
            if app:  # per-app counts (only when "Count clicks per app" is on): [physical, by ClunkyClicker, other]
                row = d["apps"].get(app)
                if row is None:
                    row = d["apps"][app] = [0, 0, 0]
                row[idx] += n
            self.session[kind] += n
            self.dirty = True

    def snapshot(self):
        with self.lock:
            d = self.data
            today = d["days"].get(time.strftime("%Y-%m-%d"), [0, 0, 0])
            best = max(d["days"].items(), key=lambda kv: sum(kv[1]), default=(None, [0, 0, 0]))
            return {"total": d["physical"] + d["clunky"] + d["other"], "physical": d["physical"],
                    "virtual": d["clunky"] + d["other"], "clunky": d["clunky"], "other": d["other"],
                    "today": sum(today), "today_physical": today[0], "since": d["since"],
                    "buttons": dict(d["buttons"]), "best_day": best[0], "best_total": sum(best[1]),
                    "session": sum(self.session.values()),
                    "devices": {k: dict(v, buttons=dict(v.get("buttons", {}))) for k, v in d["devices"].items()},
                    "apps": {k: list(v) for k, v in d.get("apps", {}).items()}}

    def adopt_device(self, old_key, new_key, name):
        """Name a device row and, if it moved key (receiver -> mouse), merge its clicks into the new row."""
        with self.lock:
            devs = self.data["devices"]
            old = devs.pop(old_key, None) if old_key != new_key else None
            new = devs.get(new_key)
            if old is not None:
                if new is None:
                    new = devs[new_key] = old
                else:
                    new["clicks"] += old["clicks"]
                    for b, c in old.get("buttons", {}).items():
                        new.setdefault("buttons", {})[b] = new["buttons"].get(b, 0) + c
                    new["first"] = min(new.get("first", "9999"), old.get("first", "9999"))
                    new["last"] = max(new.get("last", ""), old.get("last", ""))
                    new["alias"] = new.get("alias") or old.get("alias", "")
            if new is not None and new.get("name") != name:
                new["name"] = name
                self.dirty = True
            elif old is not None:
                self.dirty = True

    def rename_device(self, key, alias):
        with self.lock:
            if key in self.data["devices"]:
                self.data["devices"][key]["alias"] = alias
                self.dirty = True
        self.save()

    def save(self, force=False):
        with self.lock:
            if not (self.dirty or force):
                return
            text = json.dumps(self.data, indent=1)
            self.dirty = False
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.path)
        except Exception:
            self.dirty = True

    def reset(self):
        with self.lock:
            self.data = self._fresh()
            self.session = {"physical": 0, "clunky": 0, "other": 0}
            self.dirty = True
        self.save(force=True)


# programs that are part of Windows itself: their clicks are counted under "Windows"
WINDOWS_PARTS = {"explorer.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe",
                 "searchapp.exe", "searchui.exe", "textinputhost.exe", "lockapp.exe", "dwm.exe", "csrss.exe",
                 "winlogon.exe", "systemsettings.exe", "applicationframehost.exe", "shellhost.exe", "sihost.exe",
                 "ctfmon.exe", "consent.exe", "rundll32.exe", "notificationui.exe", "widgets.exe",
                 "screenclippinghost.exe", "snippingtool.exe", "quickassist.exe", "logonui.exe"}


class TrayCounter(threading.Thread):
    """Hidden window on its own thread: counts every mouse click system-wide via Raw Input
    (async, so it never adds input lag) and owns the system-tray icon and its menu."""

    MENU_SHOW, MENU_CLICKER, MENU_INVERT, MENU_AWAKE, MENU_GAME, MENU_HELP, MENU_EXIT = 1, 2, 3, 4, 5, 6, 9

    def __init__(self, stats, post):
        super().__init__(daemon=True, name="tray")
        self.stats = stats
        self.post = post  # callable(kind, payload) -> App event queue
        self.hwnd = None
        self.tid = None
        self.ready = threading.Event()
        self.state = {"clicker": False, "invert": False, "awake": False, "game": False}
        self.tip = APP
        self.icon_ok = False
        self._wndproc = WNDPROC(self._proc)
        self._buf = RAWINPUT()
        self._bufsize = wt.UINT(ctypes.sizeof(RAWINPUT))
        self._bufref = ctypes.byref(self._buf)
        self._hdr = ctypes.sizeof(RAWINPUTHEADER)
        self.msg_taskbar = user32.RegisterWindowMessageW("TaskbarCreated")
        self.msg_show = user32.RegisterWindowMessageW("ClunkyClicker.ShowWindow")
        self.msg_exit = user32.RegisterWindowMessageW("ClunkyClicker.Exit")
        self.hicon = None
        self.dev_cache = {}
        self.raw_count = 0
        self.count_apps = False
        self._app_cache = {}

    # ---- tray icon ----
    def _nid(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = self.tip[:127]
        return nid

    def _add_icon(self):
        self.icon_ok = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP))))

    def set_tip(self, text):
        self.tip = text
        if self.hwnd and self.icon_ok:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid(NIF_TIP)))

    def balloon(self, title, text):
        if self.hwnd and self.icon_ok:
            nid = self._nid(NIF_INFO)
            nid.szInfoTitle = title[:63]
            nid.szInfo = text[:255]
            nid.dwInfoFlags = 0x1  # NIIF_INFO
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _menu(self):
        m = user32.CreatePopupMenu()
        chk = lambda on: MF_CHECKED if on else 0
        user32.AppendMenuW(m, MF_STRING, self.MENU_SHOW, "Show ClunkyClicker")
        user32.AppendMenuW(m, MF_STRING, self.MENU_HELP, "User guide")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING | chk(self.state["clicker"]), self.MENU_CLICKER, "Autoclicker running")
        user32.AppendMenuW(m, MF_STRING | chk(self.state["invert"]), self.MENU_INVERT, "Invert mouse")
        user32.AppendMenuW(m, MF_STRING | chk(self.state["awake"]), self.MENU_AWAKE, "Keep awake")
        user32.AppendMenuW(m, MF_STRING | chk(self.state["game"]), self.MENU_GAME, "Game mode (mute Windows/Sticky Keys shortcuts)")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, self.MENU_EXIT, "Exit")
        x, y = get_cursor()
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD, x, y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(m)
        actions = {self.MENU_SHOW: "show", self.MENU_CLICKER: "toggle_clicker", self.MENU_INVERT: "toggle_invert",
                   self.MENU_AWAKE: "toggle_awake", self.MENU_GAME: "toggle_game", self.MENU_HELP: "help",
                   self.MENU_EXIT: "exit"}
        if cmd in actions:
            self.post(actions[cmd], None)

    def _raw(self, lparam):
        """One WM_INPUT. Called straight from the message loop, which is much cheaper than a
        window-procedure callback (a 1000 Hz mouse sends 1000 of these a second while moving)."""
        self.raw_count += 1
        size = self._bufsize
        size.value = ctypes.sizeof(RAWINPUT)
        got = user32.GetRawInputData(lparam, RID_INPUT, self._bufref, ctypes.byref(size), self._hdr)
        if got == 0xFFFFFFFF or self._buf.header.dwType != RIM_TYPEMOUSE:
            return
        flags = self._buf.mouse.usButtonFlags
        if not flags:
            return  # plain movement: nothing to count
        hdev = self._buf.header.hDevice
        for bit, name in RAW_DOWN:
            if flags & bit:
                device = None
                if self._buf.mouse.ulExtraInformation == (MAGIC & 0xFFFFFFFF):
                    kind = "clunky"
                elif not hdev:
                    kind = "other"
                else:
                    kind = "physical"
                    device = self.dev_cache.get(hdev)
                    if device is None:
                        try:
                            device = describe_raw_device(hdev)
                        except Exception:
                            device = ("unknown", "Unknown mouse")
                        self.dev_cache[hdev] = device
                        if device[0].startswith("VID_046D&PID_") and device[0][-4:] in LOGI_RECEIVERS:
                            self.post("probe", None)  # new Logitech receiver: ask what's paired
                self.stats.add(kind, name, device=device, app=self._app_under_cursor() if self.count_apps else None)

    def _app_under_cursor(self):
        """Name of the program whose window is under the mouse ("Windows" for the desktop, taskbar, Start menu
        and other parts of Windows). Cached per window, so even 1000+ clicks a second cost next to nothing."""
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        hwnd = user32.GetAncestor(user32.WindowFromPoint(pt), 2) or 0
        now = time.monotonic()
        hit = self._app_cache.get(hwnd)
        if hit and now - hit[1] < 30:
            return hit[0]
        pid = window_pid(hwnd) if hwnd else 0
        if not pid:
            label = "Windows"
        elif pid == os.getpid():
            label = APP
        else:
            exe = pid_exe(pid)
            if not exe:
                label = "Unknown (protected program)"
            elif exe.lower() in WINDOWS_PARTS:
                label = "Windows"
            else:
                label = exe[:-4] if exe.lower().endswith(".exe") else exe
        if len(self._app_cache) > 500:
            self._app_cache.clear()
        self._app_cache[hwnd] = (label, now)
        return label

    # ---- window procedure ----
    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_INPUT:
                self._raw(lparam)
            elif msg == WM_TRAY:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self.post("show", None)
                elif ev == WM_RBUTTONUP:
                    self._menu()
                return 0
            elif msg == self.msg_show:
                self.post("show", None)
                return 0
            elif msg == self.msg_exit:
                self.post("exit", None)
                return 0
            elif msg == self.msg_taskbar:  # Explorer restarted: put the icon back
                self._add_icon()
            elif msg == WM_ENDSESSION and wparam:
                self.stats.save()
                DIAG.log("INFO", "Windows is signing out / shutting down")
        except Exception:
            DIAG.error("tray / counter window")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = HIDDEN_CLASS
        user32.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, HIDDEN_CLASS, APP, 0, 0, 0, 0, 0, None, None, hinst, None)
        rid = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, self.hwnd)  # generic desktop / mouse
        self.raw_ok = bool(user32.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(RAWINPUTDEVICE)))
        size = user32.GetSystemMetrics(SM_CXSMICON) or 16
        ico = resource_path(ICON_FILE)
        self.hicon = user32.LoadImageW(None, ico, IMAGE_ICON, size, size, LR_LOADFROMFILE) if os.path.exists(ico) else None
        if not self.hicon:
            self.hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        self._add_icon()
        self.ready.set()
        msg = wt.MSG()
        pmsg = ctypes.byref(msg)
        get, defproc, raw = user32.GetMessageW, user32.DefWindowProcW, self._raw
        while get(pmsg, None, 0, 0) > 0:
            if msg.message == WM_INPUT:  # fast path: no dispatch / callback
                try:
                    raw(msg.lParam)
                except Exception:
                    DIAG.error("raw input (click counter)")
                defproc(msg.hWnd, WM_INPUT, msg.wParam, msg.lParam)  # lets Windows clean up the raw input
                continue
            user32.TranslateMessage(pmsg)
            user32.DispatchMessageW(pmsg)
        if self.icon_ok:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
        user32.DestroyWindow(self.hwnd)

    def stop(self):
        if self.tid:
            if self.icon_ok:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                self.icon_ok = False
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# --------------------------------------------------------------------------------------
# Diagnostics: optional log, freeze watchdog, target-app watch, health samples
# --------------------------------------------------------------------------------------
import collections  # noqa: E402
import platform  # noqa: E402
import subprocess  # noqa: E402
import traceback  # noqa: E402
import zipfile  # noqa: E402

psapi = ctypes.WinDLL("psapi")


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260)]


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [(n, ctypes.c_size_t) for n in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


class _MSX(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD)] + [(n, ctypes.c_ulonglong) for n in (
        "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile", "ullTotalVirtual",
        "ullAvailVirtual", "ullAvailExtendedVirtual")]


kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.Process32FirstW.argtypes = kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PE32)]
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.GetProcessHandleCount.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(wt.FILETIME)] * 4
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MSX)]
psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(_PMC), wt.DWORD]
user32.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
user32.GetGuiResources.restype = wt.DWORD
user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetForegroundWindow.restype = wt.HWND
PROCESS_QUERY_LIMITED = 0x1000

SEND_STATS = {"calls": 0, "fails": 0}  # SendInput calls that Windows refused (e.g. blocked by an elevated window)


def proc_snapshot():
    """[(pid, exe name lower-case, thread count)] for every process."""
    snap = kernel32.CreateToolhelp32Snapshot(2, 0)
    pe = _PE32()
    pe.dwSize = ctypes.sizeof(_PE32)
    out = []
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            out.append((pe.th32ProcessID, pe.szExeFile.lower(), pe.cntThreads))
            ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        kernel32.CloseHandle(snap)
    return out


def proc_metrics(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        m = _PMC()
        m.cb = ctypes.sizeof(_PMC)
        psapi.GetProcessMemoryInfo(h, ctypes.byref(m), m.cb)
        hc = wt.DWORD()
        kernel32.GetProcessHandleCount(h, ctypes.byref(hc))
        t = [wt.FILETIME() for _ in range(4)]
        kernel32.GetProcessTimes(h, *[ctypes.byref(x) for x in t])
        cpu = sum((x.dwHighDateTime << 32 | x.dwLowDateTime) for x in t[2:]) / 1e7
        return {"ws": m.WorkingSetSize, "priv": m.PrivateUsage, "peak_ws": m.PeakWorkingSetSize,
                "handles": hc.value, "gdi": user32.GetGuiResources(h, 0), "user": user32.GetGuiResources(h, 1), "cpu": cpu}
    finally:
        kernel32.CloseHandle(h)


def pid_alive(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return False
    try:
        code = wt.DWORD()
        return bool(kernel32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(h)


def pid_exe(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        n = wt.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value)  # file name only: no folders in the log
        return ""
    finally:
        kernel32.CloseHandle(h)


def window_pid(hwnd):
    pid = wt.DWORD()
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def sys_memory():
    ms = _MSX()
    ms.dwLength = ctypes.sizeof(_MSX)
    kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
    return ms


_HOME = os.path.expanduser("~")


def scrub(text):
    """Remove folder paths and user names so a diagnostics file is safe to share
    (also catches JSON-escaped paths and any other drive path, keeping only the file name)."""
    text = str(text)
    for real, label in ((APP_DIR, "<app folder>"), (_HOME, "<home>")):
        for form in (real, real.replace("\\", "\\\\"), real.replace("\\", "/")):
            text = re.sub(re.escape(form), label.replace("\\", "\\\\"), text, flags=re.I)
    text = re.sub(r"(?i)([A-Z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/))[^\\/\s\"']+", r"\1<user>", text)
    # any other absolute folder path -> <folder>\name
    return re.sub(r"(?i)\b[A-Z]:(?:\\{1,2}|/)(?:[^\\/\s\"'<>|*?:]+(?:\\{1,2}|/))+", r"<folder>\\", text)


class Diagnostics:
    """Optional troubleshooting log: diagnostics\\clunkyclicker-diag.log beside the app (5 MB, one old copy kept).
    Only numbers, timings, exe names and error tracebacks; no window titles, paths or user names."""
    MAX_BYTES = 5 * 2 ** 20

    def __init__(self):
        self.enabled = False
        self.lock = threading.Lock()
        self.dir = os.path.join(APP_DIR, "diagnostics")
        self.path = os.path.join(self.dir, "clunkyclicker-diag.log")
        self.recent_errors = collections.deque(maxlen=40)
        self._last_err = {}

    def log(self, kind, msg):
        if not self.enabled:
            return
        t = time.time()
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))}.{int(t * 1000) % 1000:03d} [{kind}] {scrub(msg)}\n"
        with self.lock:
            try:
                os.makedirs(self.dir, exist_ok=True)
                if os.path.exists(self.path) and os.path.getsize(self.path) > self.MAX_BYTES:
                    os.replace(self.path, self.path + ".1")
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass

    def error(self, where, exc=None):
        """Record an exception (rate-limited per place, so a repeating error can't flood the log)."""
        tb = "".join(traceback.format_exception(exc)) if exc is not None else traceback.format_exc()
        now = time.time()
        last = self._last_err.get(where, (0, 0))
        if now - last[0] < 10:
            self._last_err[where] = (last[0], last[1] + 1)
            return
        suppressed = last[1]
        self._last_err[where] = (now, 0)
        text = f"{where}{f' (+{suppressed} more since last report)' if suppressed else ''}\n{tb.rstrip()}"
        self.recent_errors.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {scrub(text)}")
        self.log("ERROR", text)


DIAG = Diagnostics()


def describe_target(x, y):
    """The app whose window is under (x, y): {pid, exe}, or None for ClunkyClicker itself / nothing."""
    hwnd = user32.GetAncestor(user32.WindowFromPoint(POINT(int(x), int(y))), 2)  # GA_ROOT
    pid = window_pid(hwnd)
    if not pid or pid == os.getpid():
        return None
    exe = pid_exe(pid)
    return {"pid": pid, "exe": exe} if exe else None


class Watchdog(threading.Thread):
    """Once a second: is the window still responding (freeze watchdog, with the main thread's stack),
    is the app being clicked still alive, and (diagnostics on) a health sample every minute."""
    SAMPLE_EVERY = 60

    def __init__(self, app):
        super().__init__(daemon=True, name="watchdog")
        self.app = app
        self.stall_since = None
        self.last_stall_dump = 0
        self.last_sample = 0
        self.target = None          # {"pid", "exe", "group": set(pids)}
        self.evlog_at = None
        self.prev = {}              # counters at the previous sample
        self.stop_evt = threading.Event()

    def set_target(self, target):
        if target:
            target = dict(target, group={p for p, n, _ in proc_snapshot() if n == target["exe"].lower()}, last=None,
                          checked=0)
        self.target = target

    def run(self):
        main_id = threading.main_thread().ident
        while not self.stop_evt.wait(1.0):
            try:
                self._tick(main_id)
            except Exception:
                DIAG.error("watchdog")

    def _main_stack(self, main_id):
        frame = sys._current_frames().get(main_id)
        return "".join(traceback.format_stack(frame)).rstrip() if frame else "(no stack)"

    def _tick(self, main_id):
        now = time.monotonic()
        gap = now - self.app.heartbeat
        if gap > 120:  # PC was asleep (or the clock jumped): not a freeze
            DIAG.log("INFO", f"resumed after {gap:.0f} s without a heartbeat (sleep/hibernate?)")
            self.stall_since = None
            self.app.heartbeat = now
        elif gap > 2.5:
            if self.stall_since is None:
                self.stall_since = self.app.heartbeat
                self.last_stall_dump = now
                DIAG.log("FREEZE", f"window not responding for {gap:.1f} s; job={self._job()}; main thread is at:\n"
                                   f"{self._main_stack(main_id)}")
            elif now - self.last_stall_dump > 10:
                self.last_stall_dump = now
                DIAG.log("FREEZE", f"still not responding after {now - self.stall_since:.0f} s; main thread is at:\n"
                                   f"{self._main_stack(main_id)}")
        elif self.stall_since is not None:
            DIAG.log("FREEZE", f"responding again after {now - self.stall_since:.1f} s")
            self.stall_since = None
        self._watch_threads(now)
        self._watch_target(now)
        if self.evlog_at and now >= self.evlog_at:
            self.evlog_at = None
            self._log_crash_events()
        if DIAG.enabled and now - self.last_sample >= self.SAMPLE_EVERY:
            self.last_sample = now
            self.sample()

    def _watch_threads(self, now):
        """Hotkey/mouse hook thread answering? Clicking thread still sending clicks?"""
        hooks = getattr(self.app, "hooks", None)
        if hooks is not None and hooks.tid:
            age = now - hooks.pong
            if age > 3:
                if not getattr(self, "hook_stuck", False) or now - self.hook_dump > 10:
                    self.hook_stuck, self.hook_dump = True, now
                    frame = sys._current_frames().get(hooks.ident)
                    DIAG.log("FREEZE", f"hotkey/mouse hook thread not answering for {age:.0f} s; it is at:\n" +
                             ("".join(traceback.format_stack(frame)).rstrip() if frame else "(no stack)"))
            elif getattr(self, "hook_stuck", False):
                self.hook_stuck = False
                DIAG.log("FREEZE", "hotkey/mouse hook thread answering again")
            user32.PostThreadMessageW(hooks.tid, MSG_PING, 0, 0)
        w = self.app.worker
        calls = SEND_STATS["calls"]
        if w.running and w.kind in ("clicker", "ratetest") and calls == getattr(self, "last_calls", -1):
            self.no_send = getattr(self, "no_send", 0) + 1
            if self.no_send in (3, 30):
                frame = sys._current_frames().get(w.thread.ident) if w.thread else None
                DIAG.log("STALL", f"{w.kind} running but no clicks sent for {self.no_send} s; it is at:\n" +
                         ("".join(traceback.format_stack(frame)).rstrip() if frame else "(no stack)"))
        else:
            self.no_send = 0
        self.last_calls = calls

    def _job(self):
        w = self.app.worker
        return w.kind if w.running else "idle"

    def _watch_target(self, now):
        t = self.target
        if not t:
            return
        if not self.app.worker.running:
            self.target = None
            return
        if not pid_alive(t["pid"]):
            DIAG.log("TARGET", f"{t['exe']} (pid {t['pid']}) EXITED while {self._job()} was running; "
                               f"last sample: {t.get('last') or 'none yet'}")
            self.target = None
            self.evlog_at = now + 15  # give Windows Error Reporting a moment, then copy its events
            self.app.events.put(("target_exit", t["exe"]))
            return
        if now - t["checked"] >= 5:  # helper processes (e.g. a game's renderer) appearing / disappearing
            t["checked"] = now
            cur = {p for p, n, _ in proc_snapshot() if n == t["exe"].lower()}
            gone, new = t["group"] - cur, cur - t["group"]
            if gone:
                DIAG.log("TARGET", f"{t['exe']}: {len(gone)} helper process(es) exited (pids {sorted(gone)}); "
                                   f"{len(cur)} remain")
            if new:
                DIAG.log("TARGET", f"{t['exe']}: {len(new)} new helper process(es) started (pids {sorted(new)})")
            t["group"] = cur

    def _log_crash_events(self):
        """Copy recent Windows crash / hang reports (Application log) into the diagnostics log."""
        try:
            q = "*[System[(EventID=1000 or EventID=1001 or EventID=1002) and TimeCreated[timediff(@SystemTime) <= 180000]]]"
            r = subprocess.run(["wevtutil", "qe", "Application", f"/q:{q}", "/f:text", "/c:6", "/rd:true"],
                               capture_output=True, text=True, timeout=20, creationflags=0x08000000)
            text = r.stdout.strip() or "(no crash or hang reports in the last 3 minutes)"
            DIAG.log("WINDOWS", "recent Application crash/hang events:\n" + text[:6000])
        except Exception:
            DIAG.error("reading Windows event log")

    def sample(self):
        """One health line: ClunkyClicker, the job, the app being clicked (or the one in front), the system."""
        now = time.monotonic()
        snap = proc_snapshot()
        threads = {p: th for p, _, th in snap}
        me = proc_metrics(os.getpid()) or {}
        prev = self.prev
        dt = max(0.001, now - prev.get("t", now - self.SAMPLE_EVERY))
        cpu_pct = 100 * (me.get("cpu", 0) - prev.get("cpu", me.get("cpu", 0))) / dt
        w = self.app.worker
        st = w.status if w.running else {}
        clicks = st.get("clicks", 0)
        rate = (clicks - prev.get("clicks", 0)) / dt if w.running and prev.get("job") == id(st) else None
        late_n = st.get("late_n", 0)
        late = (f"late avg {1000 * st.get('late_sum', 0) / late_n:.2f} ms max {1000 * st.get('late_max', 0):.1f} ms"
                if late_n else "late -")
        if w.running:
            st["late_sum"] = st["late_n"] = st["late_max"] = 0
        fails = SEND_STATS["fails"] - prev.get("fails", SEND_STATS["fails"])
        calls = SEND_STATS["calls"] - prev.get("calls", SEND_STATS["calls"])
        tray = self.app.tray
        raw = (tray.raw_count - prev.get("raw", tray.raw_count)) / dt
        # app being clicked, else the app in front
        exe = (self.target or {}).get("exe") or pid_exe(window_pid(user32.GetForegroundWindow()))
        grp = [p for p, n, _ in snap if exe and n == exe.lower()]
        tot = {"ws": 0, "priv": 0, "handles": 0, "gdi": 0, "user": 0}
        mx = 0
        for p in grp:
            m = proc_metrics(p)
            if m:
                for k in tot:
                    tot[k] += m[k]
                mx = max(mx, m["priv"])
        ms = sys_memory()
        MB = 2 ** 20
        app_part = (f"app={exe or '-'} procs={len(grp)} private={tot['priv'] // MB} MB (largest {mx // MB} MB) "
                    f"ws={tot['ws'] // MB} MB handles={tot['handles']} gdi={tot['gdi']} user={tot['user']}")
        if self.target:
            self.target["last"] = app_part
        DIAG.log("SAMPLE",
                 f"self ws={me.get('ws', 0) // MB} MB private={me.get('priv', 0) // MB} MB handles={me.get('handles', 0)} "
                 f"gdi={me.get('gdi', 0)} user={me.get('user', 0)} threads={threads.get(os.getpid(), 0)} cpu={cpu_pct:.0f}% | "
                 f"job={w.kind if w.running else 'idle'} rate={'%.0f/s' % rate if rate is not None else '-'} {late} "
                 f"sendinput={calls} calls, {fails} refused | raw input {raw:.0f} events/s | {app_part} | "
                 f"system load={ms.dwMemoryLoad}% free={ms.ullAvailPhys // MB} MB commit_free={ms.ullAvailPageFile // MB} MB")
        self.prev = {"t": now, "cpu": me.get("cpu", 0), "clicks": clicks, "job": id(st) if w.running else None,
                     "fails": SEND_STATS["fails"], "calls": SEND_STATS["calls"], "raw": tray.raw_count}


def system_summary():
    mons = list_monitors()
    ms = sys_memory()
    return "\n".join([
        f"{APP} {VERSION}{' (exe)' if getattr(sys, 'frozen', False) else ' (source)'}",
        f"Windows {platform.version()} ({platform.release()}), {platform.machine()}, {os.cpu_count()} logical CPUs",
        f"Python {platform.python_version()}, Tk {tk.TkVersion}",
        f"RAM {ms.ullTotalPhys // 2 ** 30} GB, {ms.dwMemoryLoad}% in use",
        "Monitors: " + ", ".join(f"{w}x{h}{' (primary)' if p else ''}" for x, y, w, h, p in mons),
    ])


# --------------------------------------------------------------------------------------
# Rate test: find the fastest click rate an app keeps up with
# --------------------------------------------------------------------------------------
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT,
                                       ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_size_t

RATE_STEPS = [(20, False), (10, False), (5, False), (3, False), (2, False), (1, False), (2, True), (1, True)]


def window_latency_ms(hwnd, timeout_ms=2000):
    """How long the window's thread takes to answer an empty message (a hung window = timeout)."""
    res = ctypes.c_size_t()
    t = time.perf_counter()
    ok = user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x0002, timeout_ms, ctypes.byref(res))  # WM_NULL, SMTO_ABORTIFHUNG
    return (time.perf_counter() - t) * 1000 if ok else float(timeout_ms)


def root_window_at(x, y):
    return user32.GetAncestor(user32.WindowFromPoint(POINT(int(x), int(y))), 2)


def slope_per_min(points):
    """Least-squares slope of [(t seconds, value)] in value per minute."""
    if len(points) < 3:
        return 0.0
    n = len(points)
    mt = sum(t for t, _ in points) / n
    mv = sum(v for _, v in points) / n
    den = sum((t - mt) ** 2 for t, _ in points)
    return 60 * sum((t - mt) * (v - mv) for t, v in points) / den if den else 0.0


def envelope_slope_per_min(points):
    """Memory trend that ignores garbage-collection sawtooth: compare the lowest reading (the trough after a
    clean-up) in the first half of the samples with the lowest in the second half. A real backlog lifts the
    troughs; normal allocate-and-collect cycles shorter than half the step don't."""
    if len(points) < 6:
        return slope_per_min(points)
    pts = sorted(points)
    mid = (pts[0][0] + pts[-1][0]) / 2
    a = [p for p in pts if p[0] < mid]
    b = [p for p in pts if p[0] >= mid]
    ta = sum(t for t, _ in a) / len(a)
    tb = sum(t for t, _ in b) / len(b)
    return 60 * (min(v for _, v in b) - min(v for _, v in a)) / max(tb - ta, 0.001)


def rate_verdict(mem_slope, lat_med, catchup):
    """catchup: seconds the app stays busy after the clicks stop (its backlog of unprocessed clicks)."""
    if catchup > 1.5 or mem_slope > 60 or lat_med > 250:
        return "falling behind"
    if catchup <= 0.6 and mem_slope <= 25 and lat_med < 50:
        return "keeps up"
    return "borderline"


def catchup_seconds(rest, t_stop, idle_cpu, busy_cpu):
    """How long after t_stop the busiest process kept working near its clicking load (a backlog), until it has
    been below halfway between idle and that load for 0.75 s. At light load (under 25 points of CPU above idle)
    there is nothing to catch up, and fade-out animations or the app's own timers must not count."""
    if busy_cpu - idle_cpu < 25:
        return 0.0
    thresh = max(idle_cpu + 0.5 * (busy_cpu - idle_cpu), idle_cpu + 20)  # fade-outs (~+10-15) never reach it
    quiet_since = None
    for t, _, cpu, _ in rest:
        if cpu <= thresh:
            if quiet_since is None:
                quiet_since = t
            if t - quiet_since >= 0.7:
                return max(0.0, quiet_since - 0.25 - t_stop)
        else:
            quiet_since = None
    return float("inf")


class RateTest(threading.Thread):
    """Runs the autoclicker at faster and faster settings on one app and measures, per step: how fast its memory
    grows (a backlog of clicks it hasn't processed), how slowly its window answers, and how busy its busiest
    process is. Results go to the UI through app.events as ("rt", payload)."""
    BASELINE = 20
    WARMUP = 10

    def __init__(self, app, cfg, target, hwnd, steps, step_secs, rest_secs, stop_early, runs=1):
        super().__init__(daemon=True, name="ratetest")
        self.app, self.cfg, self.target, self.hwnd = app, cfg, target, hwnd
        self.runs = max(1, min(3, int(runs)))
        self.steps, self.step_secs, self.rest_secs, self.stop_early = steps, step_secs, rest_secs, stop_early
        self.abort_evt = threading.Event()
        self.abort_reason = ""
        self.results = []
        self.baseline = {"slope": 0.0, "cpu": 0.0, "lat": 0.0}
        self._prev_cpu = {}

    def post(self, *payload):
        self.app.events.put(("rt", payload))

    def abort(self, reason):
        if not self.abort_evt.is_set():
            self.abort_reason = reason
            self.abort_evt.set()

    def _group(self):
        return [p for p, n, _ in proc_snapshot() if n == self.target["exe"].lower()]

    def _sample(self, t0):
        """One second's worth: (t, private MB of the whole app, busiest process CPU %, window latency ms)."""
        now = time.perf_counter()
        priv, busiest = 0, 0.0
        for pid in self._group():
            m = proc_metrics(pid)
            if not m:
                continue
            priv += m["priv"]
            last = self._prev_cpu.get(pid)
            if last:
                busiest = max(busiest, 100 * (m["cpu"] - last[1]) / max(0.001, now - last[0]))
            self._prev_cpu[pid] = (now, m["cpu"])
        return now - t0, priv / 2 ** 20, busiest, window_latency_ms(self.hwnd)

    def _check(self):
        """Stop conditions checked every second; returns a reason or ''."""
        if self.abort_evt.is_set():
            return self.abort_reason or "stopped"
        if not pid_alive(self.target["pid"]):
            return f"{self.target['exe']} closed or crashed"
        if not self.cfg["fixed"]:
            pid = window_pid(root_window_at(*get_cursor()))
            if pid and pid not in self._group():
                return f"the cursor moved off {self.target['exe']}"
        return ""

    def _wait(self, secs, t0, samples, label, clicking, every=1.0):
        end = time.perf_counter() + secs
        while time.perf_counter() < end:
            if self.abort_evt.wait(every):
                return self.abort_reason or "stopped"
            if clicking and not self.app.worker.running:  # failsafe corner or an error ended the clicker
                return self.app.worker.status.get("msg") or "the clicker stopped"
            why = self._check()
            if why:
                return why
            samples.append(self._sample(t0))
            self.post("status", f"{label}: {int(end - time.perf_counter())} s left")
        return ""

    def run(self):
        try:
            self._run()
        except Exception as e:
            DIAG.error("rate test")
            self.abort_reason = f"error: {e}"
        finally:
            self.app.worker.status["end_reason"] = "rate test step"
            self.app.worker.stop()
            self.post("done", self.abort_reason)

    def _run(self):
        exe = self.target["exe"]
        DIAG.log("RATETEST", f"start on {exe} (pid {self.target['pid']}): steps "
                             f"{', '.join(f'{iv} ms {chr(68) if d else chr(83)}' for iv, d in self.steps)}, "
                             f"{self.step_secs} s each, {self.rest_secs} s rest")
        t0 = time.perf_counter()
        base = []
        self._sample(t0)  # prime CPU counters
        why = self._wait(self.BASELINE, t0, base, "Measuring the app at rest", False)
        if why:
            self.abort_reason = why
            return
        self.baseline = {"slope": envelope_slope_per_min([(t, m) for t, m, _, _ in base]),
                         "cpu": sum(c for _, _, c, _ in base) / len(base),
                         "lat": sorted(l for *_, l in base)[len(base) // 2]}
        self.post("baseline", self.baseline)
        i = 0
        while i < len(self.steps):
            iv, dbl = self.steps[i]
            name = f"{iv} ms {'Double' if dbl else 'Single'}"
            # runs per step: 1 = one run, a falling-behind result is repeated once to confirm; 2-3 = middle result
            runs, confirm = self.runs, self.runs == 1
            got = []
            while len(got) < runs:
                n = len(got) + 1
                label = name + (f" (run {n}/{runs})" if runs > 1 else (" (2nd run)" if n > 1 else ""))
                self.post("row", i, {"setting": name, "verdict": "re-checking…" if confirm and n > 1 else
                                     (f"run {n}/{runs}…" if runs > 1 else "testing…")})
                r, why = self._one_run(t0, i, iv, dbl, label)
                if r is None:
                    self.post("row", i, {"setting": name, "verdict": "stopped"})
                    self.abort_reason = why
                    return
                got.append(r)
                if why:
                    break
                if confirm and n == 1 and r["verdict"] == "falling behind":
                    DIAG.log("RATETEST", f"{name}: fell behind; repeating the step once to confirm")
                    runs = 2
            if confirm and len(got) == 2:
                r = got[1]  # the confirming run decides
                r["setting"] = name + " (2nd run)"
            else:
                r = self._middle(got, name)
            self.results.append(r)
            self.post("row", i, r)
            if why:
                self.abort_reason = why
                return
            if self.stop_early and r["verdict"] == "falling behind":
                self.abort_reason = ("stopped at the first step that fell behind" +
                                     (" (confirmed by a second run)" if confirm else f" (middle of {len(got)} runs)"))
                return
            i += 1

    @staticmethod
    def _middle(got, name):
        """Per-measurement middle value of 1-3 runs (median), with the verdict worked out from those."""
        if len(got) == 1:
            return got[0]
        med = lambda k: sorted(g[k] for g in got)[len(got) // 2]
        r = dict(got[0], setting=f"{name} (x{len(got)})")
        for k in ("rate", "mem_slope", "mem_end", "cpu", "lat_med", "recovered", "catchup"):
            r[k] = med(k)
        r["lat_max"] = max(g["lat_max"] for g in got)
        r["verdict"] = rate_verdict(r["mem_slope"], r["lat_med"], r["catchup"])
        return r

    def _one_run(self, t0, i, iv, dbl, label):
        """One step: click for step_secs, then rest. Returns (result, reason-to-stop) or (None, reason)."""
        cfg = dict(self.cfg, interval=iv, double=dbl, jitter=0, limit=0, limit_secs=0)
        self.app.worker.start("ratetest", run_clicker, cfg)
        st = self.app.worker.status
        samples = []
        ts = time.perf_counter()
        why = self._wait(self.step_secs, t0, samples, f"Step {i + 1}/{len(self.steps)} {label}", True)
        clicks = st.get("clicks", 0)
        dur = time.perf_counter() - ts
        st["end_reason"] = "rate test step"
        self.app.worker.stop()
        if why or not samples:
            return None, why or "no measurements"
        warm = [x for x in samples if x[0] - (ts - t0) >= self.WARMUP] or samples
        lats = sorted(l for *_, l in warm)
        r = {"setting": label, "interval": iv, "double": dbl,
             "rate": clicks * (2 if dbl else 1) / max(dur, 0.001),
             "mem_slope": envelope_slope_per_min([(t, m) for t, m, _, _ in warm]),
             "mem_end": warm[-1][1], "cpu": sum(c for _, _, c, _ in warm) / len(warm),
             "lat_med": lats[len(lats) // 2], "lat_max": lats[-1]}
        rest = []
        t_stop = time.perf_counter() - t0
        why = self._wait(self.rest_secs, t0, rest, f"Resting after {label}", False, every=0.25)
        r["recovered"] = r["mem_end"] - (rest[-1][1] if rest else r["mem_end"])
        r["catchup"] = catchup_seconds(rest, t_stop, self.baseline["cpu"], r["cpu"])
        r["verdict"] = rate_verdict(r["mem_slope"], r["lat_med"], r["catchup"])
        cu = "longer than the rest" if r["catchup"] == float("inf") else "%.2f s" % r["catchup"]
        DIAG.log("RATETEST", f"{label}: {r['rate']:,.0f} clicks/s, memory {r['mem_slope']:+.0f} MB/min, "
                             f"busiest process {r['cpu']:.0f}%, window answers in {r['lat_med']:.1f} ms "
                             f"(max {r['lat_max']:.0f}), catch-up {cu}, recovered {r['recovered']:.0f} MB -> {r['verdict']}")
        return r, why


_instance_mutex = None


def claim_single_instance():
    """True if we are the only ClunkyClicker. Otherwise asks the running one to show itself."""
    global _instance_mutex
    _instance_mutex = kernel32.CreateMutexW(None, False, "Local\\ClunkyClicker.SingleInstance")
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS or kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        hwnd = user32.FindWindowW(HIDDEN_CLASS, None)
        if hwnd:
            msg = "ClunkyClicker.Exit" if "--exit" in sys.argv else "ClunkyClicker.ShowWindow"
            user32.PostMessageW(hwnd, user32.RegisterWindowMessageW(msg), 0, 0)
        return False
    if "--exit" in sys.argv:  # nothing running to close
        return False
    return True


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def startup_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return f'"{pyw if os.path.exists(pyw) else exe}" "{os.path.abspath(__file__)}" --tray'


def get_startup():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, APP)[0]
    except OSError:
        return None


def set_startup(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(k, APP)
            except FileNotFoundError:
                pass


_settings_backed_up = False


def load_settings():
    """Read settings.json (tolerates a byte-order mark). A file that exists but can't be read is set aside as
    settings.json.unreadable-<time> instead of being silently replaced by defaults."""
    s = dict(DEFAULTS)
    if not os.path.exists(CONFIG_FILE):
        return s
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not a settings object")
        s.update(data)
    except Exception:
        try:
            os.replace(CONFIG_FILE, CONFIG_FILE + time.strftime(".unreadable-%Y%m%d-%H%M%S"))
        except OSError:
            pass
    return s


def save_settings(s):
    """Atomic save; the previous good file is kept once per run as settings.json.bak."""
    global _settings_backed_up
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        if not _settings_backed_up and os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
                    json.load(f)  # only back up a file that is valid
                shutil.copyfile(CONFIG_FILE, CONFIG_FILE + ".bak")
            except Exception:
                pass
            _settings_backed_up = True
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        os.replace(tmp, CONFIG_FILE)
    except Exception:
        pass


# --------------------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------------------
def clamp_int(var, lo, hi, default):
    try:
        v = int(float(var.get()))
    except Exception:
        v = default
    v = max(lo, min(hi, v))
    var.set(v)
    return v


# --------------------------------------------------------------------------------------
# Light / dark appearance
# --------------------------------------------------------------------------------------
THEME_CHOICES = {"system": "Match Windows", "light": "Light", "dark": "Dark"}
THEMES = {
    "light": {"bg": "SystemButtonFace", "fg": "SystemWindowText", "field": "SystemWindow", "muted": "#555555",
              "off_bg": "#d9d9d9", "off_fg": "black", "bar": "#20252c", "bar_fg": "white", "bar_muted": "#c4cbd4",
              "select": "SystemHighlight", "select_fg": "SystemHighlightText"},
    "dark": {"bg": "#1e2126", "fg": "#e6e8eb", "field": "#2b2f36", "muted": "#9aa3ad", "border": "#3d434c",
             "btn": "#30353d", "btn_active": "#3c424b", "tab": "#272b31", "off_bg": "#353a42", "off_fg": "#e6e8eb",
             "bar": "#111316", "bar_fg": "white", "bar_muted": "#aab2bc", "select": "#2a6fd6", "select_fg": "white"},
}
dwmapi = ctypes.WinDLL("dwmapi")
dwmapi.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.RedrawWindow.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]


def windows_prefers_dark():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def set_dark_titlebar(widget, dark):
    """Dark/light window title bar (Windows 10 20H1+ / 11)."""
    try:
        widget.update_idletasks()
        hwnd = int(widget.wm_frame(), 16)
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new id, then pre-20H1 id)
            if dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)) == 0:
                break
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # FRAMECHANGED
        user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0080 | 0x0100 | 0x0400)  # repaint frame + children now
        if widget.winfo_ismapped():
            # Windows 10 only repaints the caption properly after a size change: nudge 1 px and back
            g = widget.geometry()
            m = re.match(r"(\d+)x(\d+)([+-]-?\d+[+-]-?\d+)", g)
            if m:
                w, h, pos = int(m.group(1)), int(m.group(2)), m.group(3)
                widget.geometry(f"{w + 1}x{h}{pos}")
                widget.update_idletasks()
                widget.geometry(g)
    except Exception:
        pass


def apply_ttk_theme(root, dark):
    st = ttk.Style(root)
    if not dark:
        try:
            st.theme_use("vista")
        except tk.TclError:
            st.theme_use("winnative")
        st.configure("Muted.TLabel", foreground=THEMES["light"]["muted"])
        return
    P = THEMES["dark"]
    st.theme_use("clam")
    st.configure(".", background=P["bg"], foreground=P["fg"], fieldbackground=P["field"], bordercolor=P["border"],
                 darkcolor=P["bg"], lightcolor=P["border"], troughcolor=P["tab"], selectbackground=P["select"],
                 selectforeground=P["select_fg"], insertcolor=P["fg"], arrowcolor=P["fg"], focuscolor=P["select"])
    st.map(".", background=[("disabled", P["bg"])], foreground=[("disabled", P["muted"])])
    st.configure("TButton", background=P["btn"], foreground=P["fg"], bordercolor=P["border"], padding=(8, 3))
    st.map("TButton", background=[("pressed", P["btn_active"]), ("active", P["btn_active"])])
    st.configure("TNotebook", background=P["bg"], bordercolor=P["border"], tabmargins=(2, 4, 2, 0))
    st.configure("TNotebook.Tab", background=P["tab"], foreground=P["muted"], bordercolor=P["border"], padding=(8, 3))
    st.map("TNotebook.Tab", background=[("selected", P["bg"]), ("active", P["btn_active"])],
           foreground=[("selected", P["fg"]), ("active", P["fg"])])
    st.configure("TLabelframe", background=P["bg"], bordercolor=P["border"])
    st.configure("TLabelframe.Label", background=P["bg"], foreground=P["fg"])
    for w in ("TEntry", "TSpinbox", "TCombobox"):
        st.configure(w, fieldbackground=P["field"], foreground=P["fg"], background=P["btn"], arrowcolor=P["fg"],
                     bordercolor=P["border"], insertcolor=P["fg"])
    st.map("TCombobox", fieldbackground=[("readonly", P["field"])], foreground=[("readonly", P["fg"])],
           selectbackground=[("readonly", P["field"])], selectforeground=[("readonly", P["fg"])],
           background=[("active", P["btn_active"])])
    st.map("TSpinbox", background=[("active", P["btn_active"])])
    for w in ("TCheckbutton", "TRadiobutton"):
        st.configure(w, background=P["bg"], foreground=P["fg"], indicatorbackground=P["field"],
                     indicatorforeground=P["fg"], upperbordercolor=P["border"], lowerbordercolor=P["border"])
        st.map(w, background=[("active", P["bg"])], indicatorbackground=[("selected", P["select"]), ("active", P["btn"])],
               indicatorforeground=[("selected", "white")])
    st.configure("Treeview", background=P["field"], fieldbackground=P["field"], foreground=P["fg"], bordercolor=P["border"])
    st.map("Treeview", background=[("selected", P["select"])], foreground=[("selected", P["select_fg"])])
    st.configure("Treeview.Heading", background=P["btn"], foreground=P["fg"], bordercolor=P["border"])
    st.map("Treeview.Heading", background=[("active", P["btn_active"])])
    st.configure("TScrollbar", background=P["btn"], troughcolor=P["bg"], bordercolor=P["border"], arrowcolor=P["fg"])
    st.configure("TSeparator", background=P["border"])
    st.configure("Muted.TLabel", foreground=P["muted"])


# --------------------------------------------------------------------------------------
# Tooltips
# --------------------------------------------------------------------------------------
class Tooltips:
    """Hover help: appears after `delay` ms, follows the app's light/dark palette."""

    def __init__(self, app):
        self.app = app
        self.tip = None
        self.job = None

    def add(self, widget, text):
        """text may be a string or a callable returning one (for dynamic buttons)."""
        widget.bind("<Enter>", lambda e: self._schedule(widget, text, e), add="+")
        widget.bind("<Leave>", lambda e: self._hide(), add="+")
        widget.bind("<ButtonPress>", lambda e: self._hide(), add="+")

    def _schedule(self, widget, text, e):
        self._hide()
        if not self.app.v_tips.get():
            return
        try:
            delay = max(100, min(5000, int(float(self.app.v_tips_delay.get()))))
        except ValueError:
            delay = 1000
        self.job = self.app.root.after(delay, lambda: self._show(widget, text))

    def _show(self, widget, text):
        self.job = None
        try:
            if not widget.winfo_ismapped():
                return
            msg = text() if callable(text) else text
        except tk.TclError:
            return
        if not msg:
            return
        dark = self.app.theme_dark
        tw = tk.Toplevel(self.app.root)
        tw.overrideredirect(True)
        tw.attributes("-topmost", True)
        tk.Label(tw, text=msg, justify="left", wraplength=380, padx=8, pady=5, font=("Segoe UI", 9),
                 bg="#2b2f36" if dark else "#ffffff", fg="#e6e8eb" if dark else "#1e2329",
                 relief="solid", bd=1, highlightthickness=0).pack()
        x, y = get_cursor()
        tw.update_idletasks()
        vx, vy, vw, vh = virtual_screen()
        w, h = tw.winfo_reqwidth(), tw.winfo_reqheight()
        x = min(x + 14, vx + vw - w - 4)
        y = y + 22 if y + 22 + h < vy + vh else y - h - 10
        tw.geometry(f"+{x}+{y}")
        self.tip = tw

    def _hide(self):
        if self.job:
            self.app.root.after_cancel(self.job)
            self.job = None
        if self.tip:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


# Tooltip text for widgets matched by their label text (prefix match).
TIPS_BY_TEXT = {
    # autoclicker
    "Until stopped": "Keep clicking until you press the autoclicker hotkey (or click its box) again.",
    "Stop after ": "Click for this long (days / hours / minutes / seconds), then stop by itself. The estimate on the right shows roughly how many clicks that is.",
    "Stop after": "Stop by itself after this many clicks. The estimate on the right shows roughly how long that takes.",
    "Wherever the cursor is": "Click under the mouse pointer. You can move the mouse around while it clicks.",
    "Move to fixed spot": "Jump to the X / Y position before every click, so the clicks always land in the same place.",
    "Pick spot (3 s)": "Click this, then hover over the target. After 3 seconds the position is filled in for you.",
    # macro
    "Click": "Add a Click step: click at a spot (or wherever the cursor is) a set number of times, or keep clicking for a set number of seconds.",
    "Move": "Add a Move step: move the cursor somewhere without clicking.",
    "Wait": "Add a Wait step: pause for a number of milliseconds.",
    "Key press": "Add a Key press step: press a keyboard key a number of times, or keep pressing it for a number of seconds.",
    "Scroll": "Add a Scroll step: turn the mouse wheel up or down.",
    "Loop back": "Add a Loop back step: jump back to an earlier step to repeat a block, e.g. steps 2–4 five times.",
    "Edit": "Change the selected step (or just double-click it).",
    "Duplicate": "Make a copy of the selected step right below it.",
    "Move up": "Move the selected step up one place.",
    "Move down": "Move the selected step down one place.",
    "Delete": "Remove the selected step (the Delete key works too).",
    "Clear": "Remove all steps (asks first).",
    "Save…": "Save this macro to a .json file (the macros folder by default).",
    "Load…": "Open a saved macro. This replaces the current list.",
    # invert
    "Invert vertical": "Flip up/down while inversion is on: pushing the mouse forward looks down, like 'invert Y' in a game's settings.",
    "Invert horizontal": "Flip left/right too. Rarely wanted.",
    "Keep cursor away": "Only turn this on if looking up/down 'sticks' in a game. It re-centres the hidden cursor when it nears the screen edge.",
    # screenshot
    "Copy to clipboard": "Put the screenshot on the clipboard so you can paste it straight into Discord, Teams, Paint, an email...",
    "Save PNG to folder:": "Also save each screenshot as a PNG file in the folder on the right.",
    "Browse…": "Pick the folder screenshots are saved to.",
    "Open folder": "Open the screenshot folder in Explorer.",
    "Hide ClunkyClicker while capturing": "Keep ClunkyClicker's own window out of the picture.",
    # game mode
    "Windows key": "Swallow both Windows keys so a stray press can't pop the Start menu or fire a Win+ shortcut mid-game.",
    "Sticky Keys shortcut": "Stops the 'Do you want to turn on Sticky Keys?' pop-up from pressing Shift five times.",
    "Filter Keys shortcut": "Stops Filter Keys from offering to turn on when you hold right Shift for 8 seconds.",
    "Toggle Keys shortcut": "Stops Toggle Keys from offering to turn on when you hold Num Lock for 5 seconds.",
    "Mouse Keys shortcut": "Stops Left Alt + Left Shift + Num Lock from turning on Mouse Keys.",
    "High Contrast shortcut": "Stops Left Alt + Left Shift + Print Screen from switching Windows to High Contrast.",
    # stats
    "Reset stats…": "Set every click count back to zero (asks first). This can't be undone.",
    # settings
    "Change…": "Click, then press the key you want (a real, on-screen or touch keyboard all work), or pick it from the list. Esc cancels; Backspace, Delete or 'No hotkey' removes it.",
    "Keep the PC from sleeping": "While ticked, ClunkyClicker gently nudges the mouse (or presses F15) after you've been idle, so the PC doesn't sleep, lock or show you as Away. Nothing is typed.",
    "Failsafe: slam": "Slam the mouse into the top-left corner of the main screen to stop the autoclicker or a running macro instantly.",
    "Beep when things turn on": "High beep when something turns on, low beep when it turns off.",
    "Keep this window on top": "ClunkyClicker stays above other windows.",
    "Start with Windows": "Start quietly in the tray every time you sign in to Windows, so the click counter never misses a day. Untick to remove it from startup.",
    "Window's X button hides": "Clicking X hides ClunkyClicker to the tray instead of quitting, so it keeps counting clicks. Exit from the tray icon's right-click menu.",
    "Precise timing at every speed": "Off (recommended): at 10 ms and slower each click may land up to ~1 ms late, but the "
                                     "overall rate stays exact and CPU use is near zero. On: sub-millisecond accuracy at "
                                     "every speed, at the cost of more CPU while clicking.",
    "User guide (F1)": "Open the full ClunkyClicker guide (with screenshots) in your browser. F1 opens it from anywhere in this window, and it's in the tray menu too.",
    "Count clicks per app": "Also note which program each click went to (the window under the mouse), shown on the "
                            "Click stats tab. Desktop, taskbar, Start menu and other parts of Windows count as "
                            "\"Windows\". Off by default; stored only in stats.json next to the app.",
    "Emergency stop key also closes": "When the Emergency stop hotkey is pressed, also close ClunkyClicker completely "
                                      "(after letting go of everything). Off: it just stops everything.",
    "Stop clicking if the app being clicked": "Safety: when the window you're autoclicking into closes or crashes, stop "
                                              "clicking, so the clicks don't land on whatever is underneath.",

    "Find max rate": "Test which click speed the app under the cursor can keep up with: runs faster and faster steps "
                     "and measures its memory, CPU and how long it takes to catch up after each one.",
    "Diagnostics log": "Writes a small troubleshooting log (diagnostics folder next to the app): click rate and timing, "
                       "memory of ClunkyClicker and of the app being clicked, freezes, errors and crashes. No names or paths.",
    "Save diagnostics…": "Bundle the diagnostics log, system info and settings (paths removed) into one .zip to send to "
                         "whoever is helping you troubleshoot.",
    "Show tooltips": "Show these help pop-ups when you hover over things. Untick to turn them off.",
}


def _tip_for_text(text):
    if not text:
        return None
    if text in TIPS_BY_TEXT:
        return TIPS_BY_TEXT[text]
    best = None
    for k, v in TIPS_BY_TEXT.items():  # prefix match only for long, specific keys (not "Click", "Move"...)
        if len(k) >= 10 and text.startswith(k) and (best is None or len(k) > len(best[0])):
            best = (k, v)
    return best[1] if best else None


class StepDialog(tk.Toplevel):
    def __init__(self, app, step, index):
        super().__init__(app.root)
        self.withdraw()  # positioned at the mouse before it's shown (no flash in the corner)
        self.app = app
        self.result = None
        self.step = dict(step)
        self.index = index
        t = step["type"]
        self.title(f"{STEP_LABELS[t]} step")
        self.resizable(False, False)
        self.transient(app.root)
        if app.root.attributes("-topmost"):
            self.attributes("-topmost", True)
        self.configure(bg=app.pal["bg"])
        set_dark_titlebar(self, app.theme_dark)
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        self.vars = {}
        row = 0
        for key, label, kind in STEP_FIELDS[t]:
            val = self.step.get(key, STEP_DEFAULTS[t].get(key))
            if kind == "bool":
                v = tk.BooleanVar(value=bool(val))
                ttk.Checkbutton(frm, text=label, variable=v).grid(row=row, column=0, columnspan=2, sticky="w", pady=2)
            else:
                ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w", pady=2, padx=(0, 8))
                v = tk.StringVar(value=str(val))
                if kind.startswith("choice:"):
                    w = ttk.Combobox(frm, textvariable=v, values=kind[7:].split(","), state="readonly", width=12)
                else:
                    w = ttk.Entry(frm, textvariable=v, width=14)
                w.grid(row=row, column=1, sticky="w", pady=2)
                self.widgets = getattr(self, "widgets", {})
                self.widgets[key] = w
            self.vars[key] = (v, kind)
            row += 1
        step_tips = {
            "x": "Horizontal screen position in pixels. 'Pick position' fills X and Y in for you.",
            "y": "Vertical screen position in pixels.",
            "button": "Which mouse button to click.",
            "repeat_by": "Clicks: do a set number. Seconds: keep going for a set time, handy when you know how long to click "
                         "but not how many clicks that is.",
            "count": "How many times to click/press (when Repeat by = Clicks).",
            "seconds": "How long to keep clicking/pressing (when Repeat by = Seconds). Decimals are fine, e.g. 2.5.",
            "interval": "Milliseconds between clicks. 15 ms ≈ 67 per second. The estimate below shows the rate.",
            "ms": "How long to pause, in milliseconds (1000 = 1 second).",
            "key": "Key name, e.g. E, SPACE, ENTER, F5, NUM1, LSHIFT.",
            "hold": "How long each key press is held down, in ms.",
            "amount": "Wheel notches per scroll: positive scrolls up, negative scrolls down.",
            "to_step": "The step number to jump back to. Must be this step or an earlier one.",
            "times": "Total times the block runs, e.g. 3 = the block runs three times, then the macro carries on.",
        }
        for key, w in getattr(self, "widgets", {}).items():
            if key in step_tips:
                app.tips.add(w, step_tips[key])
        if "interval" in self.vars and t in ("click", "key"):
            self.est_lbl = ttk.Label(frm, text="", style="Muted.TLabel")
            self.est_lbl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 0))
            row += 1
            for k in ("interval", "count", "seconds", "repeat_by", "double"):
                if k in self.vars:
                    self.vars[k][0].trace_add("write", lambda *a: self._update_estimate())
            self._update_estimate()
        if t in ("click", "move"):
            self.pick_lbl = ttk.Label(frm, text="")
            ttk.Button(frm, text="Pick position (3 s)", command=self.pick).grid(row=row, column=0, sticky="w", pady=(8, 0))
            self.pick_lbl.grid(row=row, column=1, sticky="w", pady=(8, 0))
            row += 1
        bf = ttk.Frame(frm)
        bf.grid(row=row, column=0, columnspan=2, pady=(12, 0), sticky="e")
        ttk.Button(bf, text="OK", command=self.ok).pack(side="left", padx=4)
        ttk.Button(bf, text="Cancel", command=self.destroy).pack(side="left")
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        place_near_cursor(self)
        set_dark_titlebar(self, app.theme_dark)
        self.grab_set()
        self.focus_force()
        self.wait_window()

    def _update_estimate(self):
        try:
            cur = {k: v.get() for k, (v, kind) in self.vars.items()}
            by_time = cur.get("repeat_by") == "Seconds"
            if "count" in self.widgets:
                self.widgets["count"].configure(state="disabled" if by_time else "normal")
                self.widgets["seconds"].configure(state="normal" if by_time else "disabled")
            iv = max(1, int(float(cur["interval"])))
            per = 2 if cur.get("double") else 1
            noun = "clicks" if self.step["type"] == "click" else "presses"
            rate = 1000.0 / iv * per
            if by_time:
                secs = float(cur["seconds"])
                est = f"≈ {int(secs * 1000 / iv) * per:,} {noun} in {fmt_secs(secs)}"
            else:
                est = f"{int(float(cur['count'])):,} × {iv} ms ≈ {fmt_secs(int(float(cur['count'])) * iv / 1000)}"
            self.est_lbl.config(text=f"≈ {rate:,.1f} {noun}/sec  ·  {rate * 60:,.0f}/min  ·  {est}")
        except (ValueError, KeyError):
            self.est_lbl.config(text="")

    def pick(self):
        def done(x, y):
            self.vars["x"][0].set(str(x))
            self.vars["y"][0].set(str(y))
            if "use_current" in self.vars:
                self.vars["use_current"][0].set(False)
            self.pick_lbl.config(text=f"Got ({x}, {y})")
        self.app.countdown_pick(3, done, lambda n: self.pick_lbl.config(text=f"Hover the spot… {n}"))

    def ok(self):
        out = {"type": self.step["type"]}
        try:
            for key, (v, kind) in self.vars.items():
                if kind == "bool":
                    out[key] = bool(v.get())
                elif kind == "int":
                    out[key] = int(float(v.get()))
                elif kind == "float":
                    out[key] = round(float(v.get()), 3)
                else:
                    out[key] = v.get().strip()
            t = out["type"]
            if t == "key":
                parse_key(out["key"])
                out["key"] = out["key"].upper()
            for k in ("count", "times"):
                if k in out and out[k] < 1:
                    raise ValueError(f"{k} must be at least 1")
            if "seconds" in out and out.get("repeat_by") == "Seconds" and out["seconds"] <= 0:
                raise ValueError("Seconds must be more than 0")
            if "interval" in out:
                out["interval"] = max(1, min(600000, out["interval"]))
            if t == "wait" and out["ms"] < 0:
                raise ValueError("wait must be 0 or more")
            if t == "loop":
                limit = self.index + 1
                if not (1 <= out["to_step"] <= limit):
                    raise ValueError(f"Loop target must be a step from 1 to {limit} (at or before this step)")
        except Exception as e:
            messagebox.showerror(APP, str(e), parent=self)
            return
        self.result = out
        self.destroy()


class App:
    def __init__(self):
        self.s = load_settings()
        self.root = tk.Tk()
        self.root.title(f"{APP} {VERSION}")
        self.root.minsize(640, 520)
        self.events = queue.Queue()
        self.worker = Worker()
        self.inverting = False
        self.game_active = False
        self.access_guard = AccessibilityGuard()
        self.capturing_hotkey = None  # name of setting being assigned
        self.pick_pending = False
        self.shot_busy = False
        self.v_hk = {k: tk.StringVar(value=self.s[k]) for k in HOTKEY_KEYS}
        self.start_hidden = "--tray" in sys.argv
        self.stats = ClickStats(os.path.join(APP_DIR, "stats.json"))
        self._tick = 0
        try:
            self.root.iconbitmap(default=resource_path(ICON_FILE))
        except Exception:
            pass

        self.pal = dict(THEMES["light"])
        self.theme_dark = None
        self._wcache = {}
        self.tips = Tooltips(self)
        self.v_tips = tk.BooleanVar(value=self.s["tips_on"])
        self.v_tips_delay = tk.StringVar(value=self.s["tips_delay"])

        self._build_status()
        self._build_counter_bar()
        nb = ttk.Notebook(self.root)
        self.nb = nb
        nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        # every page scrolls when the window is too short for it (smaller monitor, low resolution)
        self.scroll_tabs = []
        for attr, title in (("tab_click", "Autoclicker"), ("tab_macro", "Macro"), ("tab_invert", "Invert mouse"),
                            ("tab_shot", "Screenshot"), ("tab_game", "Game mode"), ("tab_stats", "Click stats"),
                            ("tab_settings", "Hotkeys & settings")):
            page = ScrollTab(nb, padding=10)
            nb.add(page, text=f"  {title}  ")
            self.scroll_tabs.append(page)
            setattr(self, attr, page.body)
        self.root.bind_all("<MouseWheel>", self._on_wheel, add="+")
        self._fit_after = None
        self._fit_h = None  # height this picked to fit a smaller screen (None: your size / full size)
        self.root.bind("<Configure>", lambda e: e.widget is self.root and self._schedule_fit(), add="+")
        self._build_settings()  # first: creates shared vars (failsafe, beep, keep-awake)
        self._build_clicker()
        self._build_macro()
        self._build_invert()
        self._build_screenshot()
        self._build_stats()
        self._build_game()
        self._apply_hotkeys()
        self._attach_tooltips()
        self.root.bind_all("<F1>", lambda e: self.open_guide())
        # the title bar can only be recoloured once the window really exists on screen
        self.root.bind("<Map>", lambda e: e.widget is self.root and self.root.after(
            30, lambda: set_dark_titlebar(self.root, self.theme_dark)), add="+")
        self.apply_theme()
        self.root.after(5000, self._watch_system_theme)
        self.root.attributes("-topmost", bool(self.s["topmost"]))
        if re.fullmatch(r"\d{2,5}x\d{2,5}", self.s.get("win_size") or ""):
            self.root.geometry(self.s["win_size"])  # the size you last left it at (kept on screen by _fit)

        self.hooks = InputHooks(lambda vk: self.events.put(("key", vk)))
        self.hooks.start()
        self.hooks.ready.wait(2)
        self._sync_invert_opts()
        self._apply_hotkeys()  # again, now that the hooks exist (Hold hotkey and fixed keys)
        self.tray = TrayCounter(self.stats, lambda kind, payload: self.events.put((kind, payload)))
        self.tray.count_apps = bool(self.s.get("count_apps"))
        self.tray.start()
        self.tray.ready.wait(3)
        # diagnostics: heartbeat for the freeze watchdog, error capture, optional log
        self.heartbeat = time.monotonic()
        self._beat()
        DIAG.enabled = bool(self.s.get("diag_on"))
        self.root.report_callback_exception = lambda et, ev, tb: DIAG.error("window callback", ev)
        threading.excepthook = lambda a: DIAG.error(f"thread {a.thread.name if a.thread else '?'}", a.exc_value)
        sys.excepthook = lambda et, ev, tb: DIAG.error("main", ev)
        self._last_toggle = 0.0
        self.held_names = []
        self._hold_fg = None
        self.hooks.on_event = lambda kind, data: self.events.put((kind, data))
        self.hooks.on_panic = self._panic_now
        self.ratetest = None
        self.rt_win = None
        self.watchdog = Watchdog(self)
        self.watchdog.start()
        if DIAG.enabled:
            self._log_session_start()
        cur = get_startup()
        if cur and cur != startup_command():  # app folder moved: keep the startup entry pointing at us
            try:
                set_startup(True)
            except OSError:
                pass
        if self.s.get("game_on"):
            self.set_game(True, quiet=True)
        self._last_probe = 0.0
        self.root.after(2000, self.probe_devices)
        if self.start_hidden:
            self.root.withdraw()

        self.root.protocol("WM_DELETE_WINDOW", self.on_close_button)
        self.root.after(30000, self._stats_autosave)
        self.root.after(20, self._pump)
        self.root.after(100, self._refresh)
        self._apply_awake()
        self.root.after(2000, self._awake_tick)

    # ---------------- status bar ----------------
    def _build_status(self):
        bar = tk.Frame(self.root)
        self.status_frame = bar
        bar.pack(fill="x", padx=8, pady=8)
        mk = lambda: tk.Label(bar, text="", width=13, relief="raised", bd=2, cursor="hand2",
                              font=("Segoe UI", 10, "bold"))
        self.lbl_click, self.lbl_macro, self.lbl_inv, self.lbl_awake, self.lbl_game = mk(), mk(), mk(), mk(), mk()
        self.lbl_hold = mk()
        self.lbl_hold.bind("<Button-1>", lambda e: self.hooks.release_hold())
        # The status boxes are buttons too: click to toggle.
        self.lbl_click.bind("<Button-1>", lambda e: self._ui_toggle_clicker())
        self.lbl_macro.bind("<Button-1>", lambda e: self._ui_toggle_macro())
        self.lbl_inv.bind("<Button-1>", lambda e: self.toggle_invert())
        self.lbl_awake.bind("<Button-1>", lambda e: self.toggle_awake())
        self.lbl_game.bind("<Button-1>", lambda e: self.toggle_game())
        for w in (self.lbl_click, self.lbl_macro, self.lbl_inv, self.lbl_hold, self.lbl_awake, self.lbl_game):
            w.pack(side="left", padx=(0, 6), ipady=4, expand=True, fill="x")
        self.lbl_info = ttk.Label(self.root, text="", style="Muted.TLabel")
        self.lbl_info.pack(fill="x", padx=10)

    # ---------------- autoclicker tab ----------------
    def _build_clicker(self):
        f = self.tab_click
        s = self.s
        self.v_interval = tk.StringVar(value=s["interval"])
        self.v_jitter = tk.StringVar(value=s["jitter"])
        self.v_button = tk.StringVar(value=s["button"])
        self.v_ctype = tk.StringVar(value=s["click_type"])
        self.v_hold = tk.StringVar(value=s["hold"])
        self.v_repmode = tk.StringVar(value=s["repeat_mode"])
        self.v_repcount = tk.StringVar(value=s["repeat_count"])
        self.v_posmode = tk.StringVar(value=s["pos_mode"])
        self.v_fx = tk.StringVar(value=s["fixed_x"])
        self.v_fy = tk.StringVar(value=s["fixed_y"])

        g1 = ttk.LabelFrame(f, text="Click interval", padding=8)
        g1.pack(fill="x")
        ttk.Label(g1, text="Milliseconds between clicks (1–500):").grid(row=0, column=0, sticky="w")
        ttk.Spinbox(g1, from_=1, to=500, textvariable=self.v_interval, width=7).grid(row=0, column=1, padx=6)
        self.lbl_rate = ttk.Label(g1, text="", style="Muted.TLabel")
        self.lbl_rate.grid(row=0, column=2, sticky="w")
        ttk.Label(g1, text="Random offset ± ms (humanize):").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Spinbox(g1, from_=0, to=100, textvariable=self.v_jitter, width=7).grid(row=1, column=1, padx=6, pady=(4, 0))
        self.v_interval.trace_add("write", lambda *a: self._update_rate())
        self._update_rate()

        g2 = ttk.LabelFrame(f, text="Click options", padding=8)
        g2.pack(fill="x", pady=8)
        ttk.Label(g2, text="Button:").grid(row=0, column=0, sticky="w")
        ttk.Combobox(g2, textvariable=self.v_button, values=list(BUTTONS), state="readonly", width=8).grid(row=0, column=1, padx=6)
        ttk.Label(g2, text="Type:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        ttk.Combobox(g2, textvariable=self.v_ctype, values=["Single", "Double"], state="readonly", width=8).grid(row=0, column=3, padx=6)
        ttk.Label(g2, text="Hold (ms):").grid(row=0, column=4, sticky="w", padx=(12, 0))
        ttk.Spinbox(g2, from_=0, to=1000, textvariable=self.v_hold, width=6).grid(row=0, column=5, padx=6)

        g3 = ttk.LabelFrame(f, text="Repeat", padding=8)
        g3.pack(fill="x")
        ttk.Radiobutton(g3, text="Until stopped", value="forever", variable=self.v_repmode).grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(g3, text="Stop after", value="count", variable=self.v_repmode).grid(row=0, column=1, sticky="w", padx=(16, 0))
        cf = ttk.Frame(g3)
        cf.grid(row=0, column=2, columnspan=2, sticky="w", padx=6)
        ttk.Spinbox(cf, from_=1, to=10_000_000, textvariable=self.v_repcount, width=10).pack(side="left")
        ttk.Label(cf, text="clicks").pack(side="left", padx=(4, 0))
        total = max(1, int(self.s["repeat_secs"]))
        d, rem = divmod(total, 86400)
        h, rem = divmod(rem, 3600)
        m, sec = divmod(rem, 60)
        self.v_rep_d, self.v_rep_h = tk.StringVar(value=d), tk.StringVar(value=h)
        self.v_rep_m, self.v_rep_s = tk.StringVar(value=m), tk.StringVar(value=sec)
        ttk.Radiobutton(g3, text="Stop after ", value="time", variable=self.v_repmode).grid(row=1, column=1, sticky="w", padx=(16, 0), pady=(4, 0))
        tf = ttk.Frame(g3)
        tf.grid(row=1, column=2, columnspan=2, sticky="w", padx=6, pady=(4, 0))
        for var, unit, hi in ((self.v_rep_d, "d", 365), (self.v_rep_h, "h", 23), (self.v_rep_m, "m", 59), (self.v_rep_s, "s", 59)):
            ttk.Spinbox(tf, from_=0, to=hi, textvariable=var, width=4, wrap=False).pack(side="left")
            ttk.Label(tf, text=unit).pack(side="left", padx=(2, 8))
        self.lbl_rep_est = ttk.Label(g3, text="", style="Muted.TLabel")
        self.lbl_rep_est.grid(row=0, column=4, rowspan=2, sticky="w", padx=(8, 0))
        for v in (self.v_repcount, self.v_rep_d, self.v_rep_h, self.v_rep_m, self.v_rep_s, self.v_repmode, self.v_ctype):
            v.trace_add("write", lambda *a: self._update_rate())
        self._update_rate()  # fill the estimate straight away, not only after the first change

        g4 = ttk.LabelFrame(f, text="Cursor position", padding=8)
        g4.pack(fill="x", pady=8)
        ttk.Radiobutton(g4, text="Wherever the cursor is", value="current", variable=self.v_posmode).grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Radiobutton(g4, text="Move to fixed spot   X", value="fixed", variable=self.v_posmode).grid(row=1, column=0, sticky="w")
        ttk.Entry(g4, textvariable=self.v_fx, width=7).grid(row=1, column=1, padx=4)
        ttk.Label(g4, text="Y").grid(row=1, column=2)
        ttk.Entry(g4, textvariable=self.v_fy, width=7).grid(row=1, column=3, padx=4)
        ttk.Button(g4, text="Pick spot (3 s)", command=self._pick_fixed).grid(row=1, column=4, padx=(10, 0))

        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=(4, 0))
        self.btn_click = ttk.Button(bf, text="Start", command=self._ui_toggle_clicker)
        self.btn_click.pack(side="left", ipadx=20, ipady=4)
        self.lbl_count = ttk.Label(bf, text="", font=("Segoe UI", 10))
        self.lbl_count.pack(side="left", padx=12)
        ttk.Button(bf, text="Find max rate…", command=self.open_rate_test).pack(side="right")

    def repeat_seconds(self):
        """Total of the days/hours/minutes/seconds boxes (at least 1 second)."""
        def num(v):
            try:
                return max(0, int(float(v.get() or 0)))
            except ValueError:
                return 0
        return max(1, num(self.v_rep_d) * 86400 + num(self.v_rep_h) * 3600 + num(self.v_rep_m) * 60 + num(self.v_rep_s))

    def _update_rate(self):
        try:
            ms = max(1, min(500, int(float(self.v_interval.get()))))
            per = 2 if self.v_ctype.get() == "Double" else 1
            r = 1000 / ms * per
            self.lbl_rate.config(text=f"≈ {r:,.1f}/sec  ·  {r * 60:,.0f}/min  ·  {r * 3600:,.0f}/hour")
        except Exception:
            self.lbl_rate.config(text="")
            return
        if not hasattr(self, "lbl_rep_est"):
            return
        try:
            mode = self.v_repmode.get()
            if mode == "count":
                n = int(float(self.v_repcount.get()))
                txt = f"≈ {fmt_secs(n * ms / 1000 / per)} to finish"
            elif mode == "time":
                secs = self.repeat_seconds()
                txt = f"≈ {int(secs * r):,} clicks"
            else:
                txt = ""
            self.lbl_rep_est.config(text=txt)
        except Exception:
            self.lbl_rep_est.config(text="")

    def _pick_fixed(self):
        def done(x, y):
            self.v_fx.set(x)
            self.v_fy.set(y)
            self.v_posmode.set("fixed")
            self.info(f"Fixed spot set to ({x}, {y})")
        self.countdown_pick(3, done, lambda n: self.info(f"Hover over the spot… {n}"))

    def countdown_pick(self, secs, done, tick):
        if secs <= 0:
            x, y = get_cursor()
            done(x, y)
            return
        tick(secs)
        self.root.after(1000, lambda: self.countdown_pick(secs - 1, done, tick))

    def clicker_cfg(self):
        return {
            "interval": clamp_int(self.v_interval, 1, 500, 15),
            "jitter": clamp_int(self.v_jitter, 0, 100, 0),
            "button": self.v_button.get(),
            "double": self.v_ctype.get() == "Double",
            "hold": clamp_int(self.v_hold, 0, 1000, 0),
            "limit": clamp_int(self.v_repcount, 1, 10_000_000, 1000) if self.v_repmode.get() == "count" else 0,
            "limit_secs": self.repeat_seconds() if self.v_repmode.get() == "time" else 0,
            "fixed": self.v_posmode.get() == "fixed",
            "x": clamp_int(self.v_fx, -100000, 100000, 0),
            "y": clamp_int(self.v_fy, -100000, 100000, 0),
            "failsafe": self.v_failsafe.get(),
            "precise": bool(self.v_precise.get()),
        }

    def toggle_clicker(self, source="?"):
        now = time.monotonic()
        if now - self._last_toggle < 0.3:  # a key/menu firing repeatedly must not flip it on/off/on…
            DIAG.log("TOGGLE", f"ignored a toggle from {source} {1000 * (now - self._last_toggle):.0f} ms after the previous one")
            return
        self._last_toggle = now
        if self.ratetest is not None:
            self.ratetest.abort(f"stopped from {source}")
            return
        if self.worker.running and self.worker.kind == "clicker":
            DIAG.log("TOGGLE", f"autoclicker stopped from {source}")
            self.worker.stop()
            self.feedback(False)
        else:
            cfg = self.clicker_cfg()
            point = (cfg["x"], cfg["y"]) if cfg["fixed"] else get_cursor()
            if window_pid(root_window_at(*point)) == os.getpid():
                DIAG.log("TOGGLE", f"refused start from {source}: the click spot is on ClunkyClicker itself")
                self.info("Not started: the click spot is on ClunkyClicker itself. Point at the app you want to click.")
                return
            DIAG.log("TOGGLE", f"autoclicker started from {source}")
            self.worker.start("clicker", run_clicker, cfg)
            self._job_started("clicker", (cfg["x"], cfg["y"]) if cfg["fixed"] else get_cursor(),
                              f"interval {cfg['interval']} ms, jitter {cfg['jitter']}, {cfg['button']} "
                              f"{'double' if cfg['double'] else 'single'}, hold {cfg['hold']} ms, "
                              f"{'fixed spot' if cfg['fixed'] else 'at cursor'}, limit "
                              f"{cfg['limit'] or (fmt_secs(cfg['limit_secs']) if cfg['limit_secs'] else 'none')}, "
                              f"precise {'on' if cfg['precise'] or cfg['interval'] < PRECISE_BELOW_MS else 'off'}")
            self.feedback(True)

    def _ui_toggle_clicker(self):
        # Started from the button: give 2 s to move away so we don't click our own Stop button.
        if self.worker.running and self.worker.kind == "clicker":
            self.toggle_clicker("Start/Stop button")
            return
        def go(n):
            if n == 0:
                self.toggle_clicker("Start button (after countdown)")
            else:
                self.info(f"Starting in {n}… (tip: use {self.v_hk['hk_clicker'].get()} to start instantly)")
                self.root.after(1000, lambda: go(n - 1))
        go(2)

    # ---------------- macro tab ----------------
    def _build_macro(self):
        f = self.tab_macro
        self.macro = [dict(x) for x in self.s.get("macro", [])]
        self.v_mrepeat = tk.StringVar(value=self.s["macro_repeat"])
        top = ttk.Frame(f)
        top.pack(fill="both", expand=True)
        cols = ("n", "action", "details")
        self.tree = ttk.Treeview(top, columns=cols, show="headings", height=10, selectmode="browse")
        self.tree.heading("n", text="#")
        self.tree.heading("action", text="Action")
        self.tree.heading("details", text="Details")
        self.tree.column("n", width=36, anchor="center", stretch=False)
        self.tree.column("action", width=90, stretch=False)
        self.tree.column("details", width=360)
        sb = ttk.Scrollbar(top, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.edit_step())
        self.tree.bind("<Delete>", lambda e: self.delete_step())

        side = ttk.Frame(top, padding=(8, 0, 0, 0))
        side.pack(side="left", fill="y")
        ttk.Label(side, text="Add step:").pack(anchor="w")
        for t in STEP_TYPES:
            ttk.Button(side, text=STEP_LABELS[t], width=12, command=lambda t=t: self.add_step(t)).pack(pady=1)
        ttk.Separator(side).pack(fill="x", pady=6)
        for txt, cmd in (("Edit", self.edit_step), ("Duplicate", self.dup_step), ("Move up", lambda: self.move_step(-1)),
                         ("Move down", lambda: self.move_step(1)), ("Delete", self.delete_step)):
            ttk.Button(side, text=txt, width=12, command=cmd).pack(pady=1)

        cap = ttk.LabelFrame(f, text="Quick capture", padding=6)
        cap.pack(fill="x", pady=(8, 0))
        self.v_cap_btn = tk.StringVar(value=self.s["cap_button"])
        self.v_cap_count = tk.StringVar(value=self.s["cap_count"])
        self.v_cap_int = tk.StringVar(value=self.s["cap_interval"])
        self.v_cap_unit = tk.StringVar(value=self.s["cap_unit"])
        self.lbl_cap = ttk.Label(cap, text="")
        self.lbl_cap.grid(row=0, column=0, columnspan=8, sticky="w")
        ttk.Combobox(cap, textvariable=self.v_cap_btn, values=list(BUTTONS), state="readonly", width=7).grid(row=1, column=0, padx=(0, 4), pady=(4, 0))
        ttk.Spinbox(cap, from_=1, to=1_000_000, textvariable=self.v_cap_count, width=8).grid(row=1, column=1, padx=4, pady=(4, 0))
        ttk.Combobox(cap, textvariable=self.v_cap_unit, values=["clicks", "seconds"], state="readonly", width=8).grid(row=1, column=2, padx=4, pady=(4, 0))
        ttk.Label(cap, text="every").grid(row=1, column=3, pady=(4, 0))
        ttk.Spinbox(cap, from_=1, to=60000, textvariable=self.v_cap_int, width=6).grid(row=1, column=4, padx=4, pady=(4, 0))
        ttk.Label(cap, text="ms").grid(row=1, column=5, pady=(4, 0))
        self.lbl_cap_est = ttk.Label(cap, text="", style="Muted.TLabel")
        self.lbl_cap_est.grid(row=1, column=6, sticky="w", padx=(10, 0), pady=(4, 0))
        for v in (self.v_cap_count, self.v_cap_unit, self.v_cap_int):
            v.trace_add("write", lambda *a: self._update_cap_est())
        self._update_cap_est()

        bot = ttk.Frame(f)
        bot.pack(fill="x", pady=(8, 0))
        ttk.Label(bot, text="Repeat whole macro").pack(side="left")
        ttk.Spinbox(bot, from_=0, to=1_000_000, textvariable=self.v_mrepeat, width=7).pack(side="left", padx=4)
        ttk.Label(bot, text="times (0 = forever)").pack(side="left")
        self.btn_macro = ttk.Button(bot, text="Run", command=self._ui_toggle_macro)
        self.btn_macro.pack(side="right", ipadx=14, ipady=3)
        ttk.Button(bot, text="Load…", command=self.load_macro).pack(side="right", padx=4)
        ttk.Button(bot, text="Save…", command=self.save_macro).pack(side="right")
        ttk.Button(bot, text="Clear", command=self.clear_macro).pack(side="right", padx=4)
        self._redraw_macro()

    def _sel_index(self):
        sel = self.tree.selection()
        return self.tree.index(sel[0]) if sel else None

    def _redraw_macro(self, select=None):
        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(self.macro):
            self.tree.insert("", "end", values=(i + 1, STEP_LABELS.get(s["type"], s["type"]), describe_step(s)))
        if select is not None and 0 <= select < len(self.macro):
            iid = self.tree.get_children()[select]
            self.tree.selection_set(iid)
            self.tree.see(iid)

    def _macro_busy(self):
        if self.worker.running and self.worker.kind == "macro":
            self.info("Stop the macro before editing it.")
            return True
        return False

    def add_step(self, t):
        if self._macro_busy():
            return
        sel = self._sel_index()
        pos = len(self.macro) if sel is None else sel + 1
        base = dict(STEP_DEFAULTS[t], type=t)
        if t in ("click", "move"):
            base["x"], base["y"] = get_cursor()
        d = StepDialog(self, base, pos)
        if d.result:
            self.macro.insert(pos, d.result)
            self._redraw_macro(pos)

    def edit_step(self):
        if self._macro_busy():
            return
        i = self._sel_index()
        if i is None:
            return
        d = StepDialog(self, self.macro[i], i)
        if d.result:
            self.macro[i] = d.result
            self._redraw_macro(i)

    def dup_step(self):
        if self._macro_busy():
            return
        i = self._sel_index()
        if i is not None:
            self.macro.insert(i + 1, dict(self.macro[i]))
            self._redraw_macro(i + 1)

    def move_step(self, d):
        if self._macro_busy():
            return
        i = self._sel_index()
        if i is None or not (0 <= i + d < len(self.macro)):
            return
        self.macro[i], self.macro[i + d] = self.macro[i + d], self.macro[i]
        self._redraw_macro(i + d)

    def delete_step(self):
        if self._macro_busy():
            return
        i = self._sel_index()
        if i is not None:
            del self.macro[i]
            self._redraw_macro(min(i, len(self.macro) - 1))

    def clear_macro(self):
        if self._macro_busy() or not self.macro:
            return
        if messagebox.askyesno(APP, "Remove all macro steps?"):
            self.macro = []
            self._redraw_macro()

    def _cap_step(self, x, y):
        by_time = self.v_cap_unit.get() == "seconds"
        n = clamp_int(self.v_cap_count, 1, 1_000_000, 1)
        return {"type": "click", "x": x, "y": y, "use_current": False, "button": self.v_cap_btn.get(),
                "double": False, "repeat_by": "Seconds" if by_time else "Clicks",
                "count": 1 if by_time else n, "seconds": n if by_time else 10,
                "interval": clamp_int(self.v_cap_int, 1, 60000, 15)}

    def _update_cap_est(self):
        try:
            rate, est = step_estimate(self._cap_step(0, 0))
            self.lbl_cap_est.config(text=f"≈ {rate}  ·  {est}")
        except Exception:
            self.lbl_cap_est.config(text="")

    def capture_step(self):
        if self.worker.running and self.worker.kind == "macro":
            return
        x, y = get_cursor()
        step = self._cap_step(x, y)
        self.macro.append(step)
        self._redraw_macro(len(self.macro) - 1)
        self.info(f"Added step {len(self.macro)}: {describe_step(step)}")
        if self.v_beep.get():
            beep(True)

    def save_macro(self):
        os.makedirs(os.path.join(CONFIG_DIR, "macros"), exist_ok=True)
        p = filedialog.asksaveasfilename(parent=self.root, initialdir=os.path.join(CONFIG_DIR, "macros"),
                                         defaultextension=".json", filetypes=[("ClunkyClicker macro", "*.json")])
        if p:
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"app": APP, "repeat": clamp_int(self.v_mrepeat, 0, 1_000_000, 0), "steps": self.macro}, fh, indent=2)
            self.info(f"Saved {os.path.basename(p)}")

    def load_macro(self):
        if self._macro_busy():
            return
        os.makedirs(os.path.join(CONFIG_DIR, "macros"), exist_ok=True)
        p = filedialog.askopenfilename(parent=self.root, initialdir=os.path.join(CONFIG_DIR, "macros"),
                                       filetypes=[("ClunkyClicker macro", "*.json"), ("All files", "*.*")])
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            steps = data["steps"] if isinstance(data, dict) else data
            for s in steps:
                if s.get("type") not in STEP_TYPES:
                    raise ValueError(f"unknown step type {s.get('type')!r}")
                for k, v in STEP_DEFAULTS[s["type"]].items():
                    s.setdefault(k, v)
            self.macro = steps
            if isinstance(data, dict) and "repeat" in data:
                self.v_mrepeat.set(data["repeat"])
            self._redraw_macro()
            self.info(f"Loaded {os.path.basename(p)}")
        except Exception as e:
            messagebox.showerror(APP, f"Couldn't load macro:\n{e}")

    def toggle_macro(self):
        if self.ratetest is not None:
            self.ratetest.abort("stopped by the macro hotkey")
            return
        if self.worker.running and self.worker.kind == "macro":
            self.worker.stop()
            self.feedback(False)
            return
        if not self.macro:
            self.info("Macro is empty — add steps first (tip: hover and press "
                      f"{self.v_hk['hk_capture'].get()} to add a click step).")
            return
        reps = clamp_int(self.v_mrepeat, 0, 1_000_000, 0)
        self.worker.start("macro", run_macro, [dict(s) for s in self.macro], reps, self.v_failsafe.get(),
                          bool(self.v_precise.get()))
        first = next((st for st in self.macro if st["type"] == "click" and not st.get("use_current")), None)
        self._job_started("macro", (first["x"], first["y"]) if first else get_cursor(),
                          f"{len(self.macro)} steps, repeat {reps or 'forever'}")
        self.feedback(True)

    def _ui_toggle_macro(self):
        if self.worker.running and self.worker.kind == "macro":
            self.toggle_macro()
            return
        def go(n):
            if n == 0:
                self.toggle_macro()
            else:
                self.info(f"Macro starting in {n}…")
                self.root.after(1000, lambda: go(n - 1))
        go(2)

    # ---------------- invert tab ----------------
    def _build_invert(self):
        f = self.tab_invert
        self.v_inv_y = tk.BooleanVar(value=self.s["invert_y"])
        self.v_inv_x = tk.BooleanVar(value=self.s["invert_x"])
        self.v_recenter = tk.BooleanVar(value=self.s["recenter"])
        g = ttk.LabelFrame(f, text="Axes to flip while inversion is on", padding=8)
        g.pack(fill="x")
        ttk.Checkbutton(g, text="Invert vertical (Y) — up is down", variable=self.v_inv_y, command=self._sync_invert_opts).pack(anchor="w")
        ttk.Checkbutton(g, text="Invert horizontal (X)", variable=self.v_inv_x, command=self._sync_invert_opts).pack(anchor="w")
        ttk.Checkbutton(g, text="Keep cursor away from screen edges (helps games that don't re-center the cursor)",
                        variable=self.v_recenter, command=self._sync_invert_opts).pack(anchor="w", pady=(6, 0))
        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=10)
        self.btn_inv = ttk.Button(bf, text="Turn inversion ON", command=self.toggle_invert)
        self.btn_inv.pack(side="left", ipadx=10, ipady=4)
        notes = (
            "How it works: while ON, ClunkyClicker swallows your real mouse movement and re-sends it with the "
            "chosen axis flipped. Games see the flipped movement as normal mouse input.\n\n"
            "For the cleanest 1:1 feel:\n"
            "  • Turn OFF Windows 'Enhance pointer precision' (Mouse settings → Additional mouse settings → Pointer Options).\n"
            "  • Leave Windows pointer speed at the default (middle notch, 10).\n"
            "  • If a game ignores it, run ClunkyClicker as administrator (games running elevated can't be fed input "
            "from a normal-privilege app).\n\n"
            "Turn it OFF before using the desktop — the regular cursor will be inverted too.\n"
            "Some online games with kernel anti-cheat reject or flag injected input; use it in single-player titles."
        )
        ttk.Label(f, text=notes, wraplength=520, justify="left", style="Muted.TLabel").pack(anchor="w")

    def _sync_invert_opts(self):
        if hasattr(self, "hooks"):
            self.hooks.invert_y = bool(self.v_inv_y.get())
            self.hooks.invert_x = bool(self.v_inv_x.get())
            self.hooks.recenter = bool(self.v_recenter.get())

    def toggle_invert(self):
        self.inverting = not self.inverting
        DIAG.log("TOGGLE", f"mouse inversion {'on' if self.inverting else 'off'}"
                           f"{' (autoclicker running)' if self.worker.running and self.worker.kind == 'clicker' else ''}")
        self._sync_invert_opts()
        self.hooks.set_inversion(self.inverting)
        self.feedback(self.inverting)

    # ---------------- settings tab ----------------
    def _build_settings(self):
        f = self.tab_settings
        g = ttk.LabelFrame(f, text="Hotkeys (work even while a game has focus)", padding=8)
        g.pack(fill="x")
        rows = [("hk_clicker", "Start / stop autoclicker"), ("hk_invert", "Toggle mouse inversion"),
                ("hk_macro", "Start / stop macro"), ("hk_capture", "Add click step at cursor (macro)"),
                ("hk_shot", "Take screenshot"), ("hk_game", "Toggle Game mode"),
                ("hk_hold", "Hold the keys / mouse buttons you're holding"),
                ("hk_panic", "Emergency stop (stops everything)")]
        for r, (key, label) in enumerate(rows):
            ttk.Label(g, text=label).grid(row=r, column=0, sticky="w", pady=2)
            ttk.Label(g, textvariable=self.v_hk[key], width=12, relief="sunken", anchor="center").grid(row=r, column=1, padx=8)
            ttk.Button(g, text="Change…", command=lambda k=key: self._begin_hotkey(k)).grid(row=r, column=2)

        self.v_awake = tk.BooleanVar(value=self.s["awake"])
        self.v_awake_min = tk.StringVar(value=self.s["awake_minutes"])
        self.v_awake_method = tk.StringVar(value=self.s["awake_method"] if self.s["awake_method"] in AWAKE_METHODS
                                           else AWAKE_METHODS[0])
        gh = ttk.LabelFrame(f, text="Hold keys (e.g. W to keep walking, Shift to keep running)", padding=8)
        gh.pack(fill="x", pady=(8, 0))
        self.lbl_hold_help = ttk.Label(gh, wraplength=620, justify="left")
        self.lbl_hold_help.grid(row=0, column=0, columnspan=3, sticky="w")
        self.v_hold_focus = tk.BooleanVar(value=self.s.get("hold_release_focus", True))
        ttk.Checkbutton(gh, text="Let go of held keys when I switch to another window (Alt+Tab etc.)",
                        variable=self.v_hold_focus, command=self._snapshot).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(gh, text="Keys to hold when nothing is held:").grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.v_hold_fixed = tk.StringVar(value=self.s.get("hold_fixed", ""))
        e_fixed = ttk.Entry(gh, textvariable=self.v_hold_fixed, width=24)
        e_fixed.grid(row=2, column=1, sticky="w", padx=4, pady=(4, 0))
        e_fixed.bind("<FocusOut>", lambda e: (self._apply_hold_fixed(), self._snapshot()))
        e_fixed.bind("<Return>", lambda e: (self._apply_hold_fixed(), self._snapshot()))
        ttk.Label(gh, text="e.g. W  or  W, LSHIFT  or  LMB (blank = off)", style="Muted.TLabel").grid(
            row=2, column=2, sticky="w", pady=(4, 0))
        self.tips.add(e_fixed, "Optional. Keys or mouse buttons (LMB, RMB, MMB, MOUSE4, MOUSE5) to hold when you press the "
                               "Hold hotkey without holding anything. Press the hotkey again (or the key itself) to let go. "
                               "Separate several with commas.")

        ga = ttk.LabelFrame(f, text="Keep awake", padding=8)
        ga.pack(fill="x", pady=(8, 0))
        ttk.Checkbutton(ga, text="Keep the PC from sleeping, locking or showing me as Away",
                        variable=self.v_awake, command=self._apply_awake).grid(row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(ga, text="Nudge after").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Spinbox(ga, from_=0.5, to=120, increment=0.5, textvariable=self.v_awake_min, width=6).grid(row=1, column=1, padx=4, pady=(4, 0))
        ttk.Label(ga, text="minutes idle, using").grid(row=1, column=2, sticky="w", pady=(4, 0))
        ttk.Combobox(ga, textvariable=self.v_awake_method, values=AWAKE_METHODS, state="readonly", width=28).grid(row=1, column=3, padx=4, pady=(4, 0))
        ttk.Label(ga, style="Muted.TLabel", wraplength=520, justify="left",
                  text="Only nudges when you've actually been idle that long. Neither method types a character, so open "
                       "SSH / terminal sessions aren't touched. Also tells Windows not to sleep or blank the screen.").grid(
            row=2, column=0, columnspan=4, sticky="w", pady=(4, 0))

        self.v_failsafe = tk.BooleanVar(value=self.s["failsafe"])
        self.v_beep = tk.BooleanVar(value=self.s["beep"])
        self.v_top = tk.BooleanVar(value=self.s["topmost"])
        g2 = ttk.LabelFrame(f, text="General", padding=8)
        g2.pack(fill="x", pady=8)
        ttk.Checkbutton(g2, text="Failsafe: slam the cursor into the top-left corner to stop clicking / macro",
                        variable=self.v_failsafe).pack(anchor="w")
        ttk.Checkbutton(g2, text="Beep when things turn on / off", variable=self.v_beep).pack(anchor="w")
        ttk.Checkbutton(g2, text="Keep this window on top", variable=self.v_top,
                        command=lambda: self.root.attributes("-topmost", bool(self.v_top.get()))).pack(anchor="w")
        row = ttk.Frame(g2)
        row.pack(anchor="w", pady=(4, 0))
        ttk.Label(row, text="Appearance:").pack(side="left")
        theme = self.s.get("theme", "system")
        self.v_theme = tk.StringVar(value=THEME_CHOICES.get(theme, THEME_CHOICES["system"]))
        cb = ttk.Combobox(row, textvariable=self.v_theme, values=list(THEME_CHOICES.values()), state="readonly", width=16)
        cb.pack(side="left", padx=6)
        cb.bind("<<ComboboxSelected>>", lambda e: self.apply_theme())
        self.tips.add(cb, "Match Windows follows your Windows light/dark setting automatically. Light or Dark stays fixed.")
        self.v_precise = tk.BooleanVar(value=self.s.get("precise_timing", False))
        ttk.Checkbutton(g2, text="Precise timing at every speed (uses more CPU; below 10 ms it's always precise)",
                        variable=self.v_precise).pack(anchor="w", pady=(4, 0))
        self.v_stop_target = tk.BooleanVar(value=self.s.get("stop_on_target_exit", True))
        ttk.Checkbutton(g2, text="Stop clicking if the app being clicked closes or crashes",
                        variable=self.v_stop_target).pack(anchor="w", pady=(4, 0))
        self.v_count_apps = tk.BooleanVar(value=self.s.get("count_apps", False))
        ttk.Checkbutton(g2, text="Count clicks per app (shown on the Click stats tab)",
                        variable=self.v_count_apps, command=self._apply_count_apps).pack(anchor="w", pady=(4, 0))
        self.v_panic_exit = tk.BooleanVar(value=self.s.get("panic_exit", False))
        ttk.Checkbutton(g2, text="Emergency stop key also closes ClunkyClicker",
                        variable=self.v_panic_exit, command=self._snapshot).pack(anchor="w", pady=(4, 0))
        rowd = ttk.Frame(g2)
        rowd.pack(anchor="w", pady=(4, 0))
        self.v_diag = tk.BooleanVar(value=self.s.get("diag_on", False))
        ttk.Checkbutton(rowd, text="Diagnostics log (for troubleshooting)", variable=self.v_diag,
                        command=self._toggle_diag).pack(side="left")
        ttk.Button(rowd, text="Save diagnostics…", command=self.save_diagnostics).pack(side="left", padx=(10, 0))
        row2 = ttk.Frame(g2)
        row2.pack(anchor="w", pady=(4, 0))
        ttk.Checkbutton(row2, text="Show tooltips after", variable=self.v_tips).pack(side="left")
        sp = ttk.Spinbox(row2, from_=100, to=5000, increment=100, textvariable=self.v_tips_delay, width=6)
        sp.pack(side="left", padx=4)
        ttk.Label(row2, text="ms of hovering").pack(side="left")
        self.tips.add(sp, "How long to hover before a tooltip appears, in milliseconds (1000 = 1 second).")
        self.v_startup = tk.BooleanVar(value=bool(get_startup()))
        self.v_close_tray = tk.BooleanVar(value=self.s["close_to_tray"])
        g3 = ttk.LabelFrame(f, text="Startup & tray", padding=8)
        g3.pack(fill="x")
        ttk.Checkbutton(g3, text="Start with Windows (opens quietly in the tray, so no clicks are missed)",
                        variable=self.v_startup, command=self._apply_startup).pack(anchor="w")
        ttk.Checkbutton(g3, text="Window's X button hides to the tray (keeps counting). Exit from the tray icon's menu.",
                        variable=self.v_close_tray).pack(anchor="w")
        bottom = ttk.Frame(f)
        bottom.pack(fill="x", pady=(6, 0))
        self.btn_guide = ttk.Button(bottom, text="User guide (F1)", command=self.open_guide)
        self.btn_guide.pack(side="left")
        b_size = ttk.Button(bottom, text="Reset window size", command=self.reset_window_size)
        b_size.pack(side="left", padx=(6, 0))
        self.tips.add(b_size, "Make the window its full size again. Drag its edges to make it smaller; the pages scroll "
                              "(mouse wheel) and that size is remembered.")
        ttk.Label(bottom, text=f"Settings, macros, screenshots and stats live in {APP_DIR}",
                  style="Muted.TLabel").pack(side="left", padx=(10, 0))

    # ---------------- keep awake ----------------
    def toggle_awake(self):
        self.v_awake.set(not self.v_awake.get())
        self._apply_awake()

    def _apply_awake(self):
        on = bool(self.v_awake.get())
        if on:
            kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        else:
            kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        if getattr(self, "_awake_ready", False):
            self.info("Keep awake ON" if on else "Keep awake off")
            self.feedback(on)
        self._awake_ready = True

    def _awake_tick(self):
        try:
            if self.v_awake.get():
                try:
                    mins = max(0.5, min(120.0, float(self.v_awake_min.get())))
                except ValueError:
                    mins = 5.0
                if idle_ms() >= mins * 60_000:
                    if self.v_awake_method.get().startswith("F15"):
                        key_down(0x7E)
                        key_up(0x7E)
                    else:
                        mouse_rel_move(1, 0)
                        time.sleep(0.02)
                        mouse_rel_move(-1, 0)
                    self.last_nudge = time.strftime("%H:%M:%S")
        finally:
            self.root.after(2000, self._awake_tick)

    # ---------------- screenshot ----------------
    def _build_screenshot(self):
        f = self.tab_shot
        self.v_shot_mode = tk.StringVar(value=self.s["shot_mode"])
        self.v_shot_save = tk.BooleanVar(value=self.s["shot_save"])
        self.v_shot_clip = tk.BooleanVar(value=self.s["shot_clip"])
        self.v_shot_dir = tk.StringVar(value=self.s["shot_dir"])
        self.v_shot_hide = tk.BooleanVar(value=self.s["shot_hide"])

        g = ttk.LabelFrame(f, text="What to capture", padding=8)
        g.pack(fill="x")
        self.cb_mode = ttk.Combobox(g, textvariable=self.v_shot_mode, state="readonly", width=40,
                                    postcommand=self._refresh_monitors)
        self.cb_mode.pack(anchor="w")
        self._refresh_monitors()
        ttk.Label(g, style="Muted.TLabel", text="Select area: drag a box (Esc or right-click cancels).").pack(anchor="w", pady=(4, 0))

        g2 = ttk.LabelFrame(f, text="Where it goes", padding=8)
        g2.pack(fill="x", pady=8)
        ttk.Checkbutton(g2, text="Copy to clipboard", variable=self.v_shot_clip).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(g2, text="Save PNG to folder:", variable=self.v_shot_save).grid(row=1, column=0, sticky="w")
        ttk.Entry(g2, textvariable=self.v_shot_dir, width=44).grid(row=1, column=1, padx=4)
        ttk.Button(g2, text="Browse…", command=self._pick_shot_dir).grid(row=1, column=2)
        ttk.Button(g2, text="Open folder", command=self._open_shot_dir).grid(row=2, column=2, pady=(4, 0))

        g3 = ttk.LabelFrame(f, text="Options", padding=8)
        g3.pack(fill="x")
        ttk.Checkbutton(g3, text="Hide ClunkyClicker while capturing", variable=self.v_shot_hide).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(g3, text="Hotkey:").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Label(g3, textvariable=self.v_hk["hk_shot"], width=12, relief="sunken", anchor="center").grid(row=1, column=1, padx=8, pady=(4, 0))
        ttk.Button(g3, text="Change…", command=lambda: self._begin_hotkey("hk_shot")).grid(row=1, column=2, pady=(4, 0))

        bf = ttk.Frame(f)
        bf.pack(fill="x", pady=10)
        self.btn_shot = ttk.Button(bf, text="", command=self.take_screenshot)
        self.btn_shot.pack(side="left", ipadx=14, ipady=4)

    def _refresh_monitors(self):
        self.monitors = list_monitors()
        vals = ["Select area", "All screens"]
        for i, (x, y, w, h, prim) in enumerate(self.monitors):
            vals.append(f"Monitor {i + 1}{' (primary)' if prim else ''} — {w}×{h}")
        self.cb_mode.configure(values=vals)
        cur = self.v_shot_mode.get()
        if cur not in vals:
            m = re.match(r"Monitor (\d+)", cur)
            match = [v for v in vals if m and v.startswith(f"Monitor {m.group(1)}")]
            self.v_shot_mode.set(match[0] if match else "Select area")

    def _pick_shot_dir(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.v_shot_dir.get() or os.path.expanduser("~"))
        if d:
            self.v_shot_dir.set(os.path.normpath(d))
            self.v_shot_save.set(True)

    def _open_shot_dir(self):
        d = self.v_shot_dir.get()
        os.makedirs(d, exist_ok=True)
        os.startfile(d)

    def take_screenshot(self):
        if self.shot_busy:
            return
        if not (self.v_shot_save.get() or self.v_shot_clip.get()):
            self.info("Screenshot: tick 'Copy to clipboard' and/or 'Save PNG' first.")
            return
        self.shot_busy = True
        if self.v_shot_hide.get():
            self.root.attributes("-alpha", 0.0)
        mode = self.v_shot_mode.get()
        if mode == "Select area":
            self.root.after(60, self._select_area)
            return
        if mode == "All screens":
            rect = virtual_screen()
        else:
            self._refresh_monitors()
            m = re.match(r"Monitor (\d+)", self.v_shot_mode.get())
            idx = int(m.group(1)) - 1 if m else 0
            if idx >= len(self.monitors):
                idx = 0
            rect = self.monitors[idx][:4]
        self.root.after(150, lambda: self._capture(*rect))

    def _select_area(self):
        vx, vy, vw, vh = virtual_screen()
        ov = tk.Toplevel(self.root)
        ov.overrideredirect(True)
        ov.geometry(f"{vw}x{vh}+{vx}+{vy}")
        ov.attributes("-alpha", 0.35)
        ov.attributes("-topmost", True)
        c = tk.Canvas(ov, bg="black", highlightthickness=0, cursor="crosshair")
        c.pack(fill="both", expand=True)
        prim = next((m for m in list_monitors() if m[4]), (0, 0, vw, vh, True))
        c.create_text(prim[0] - vx + prim[2] // 2, prim[1] - vy + 50, fill="white", font=("Segoe UI", 16, "bold"),
                      text="Drag to select an area  ·  Esc / right-click to cancel")
        st = {"x0": 0, "y0": 0, "rect": None}

        def press(e):
            st["x0"], st["y0"] = e.x, e.y
            st["rect"] = c.create_rectangle(e.x, e.y, e.x, e.y, outline="#ff3030", width=2, fill="white")

        def drag(e):
            if st["rect"]:
                c.coords(st["rect"], st["x0"], st["y0"], e.x, e.y)

        def release(e):
            x1, y1 = min(st["x0"], e.x), min(st["y0"], e.y)
            w, h = abs(e.x - st["x0"]), abs(e.y - st["y0"])
            ov.destroy()
            if w < 4 or h < 4:
                self._shot_done("Screenshot cancelled")
            else:
                self.root.after(120, lambda: self._capture(x1 + vx, y1 + vy, w, h))

        def cancel(e=None):
            ov.destroy()
            self._shot_done("Screenshot cancelled")

        c.bind("<ButtonPress-1>", press)
        c.bind("<B1-Motion>", drag)
        c.bind("<ButtonRelease-1>", release)
        c.bind("<Button-3>", cancel)
        ov.bind("<Escape>", cancel)
        ov.focus_force()
        ov.grab_set()

    def _capture(self, x, y, w, h):
        try:
            bgra = grab_screen(x, y, w, h)
        except Exception as e:
            self._shot_done(f"Screenshot failed: {e}")
            return
        self.root.attributes("-alpha", 1.0)
        msgs = []
        if self.v_shot_clip.get():
            try:
                copy_image_to_clipboard(int(self.root.wm_frame(), 16), w, h, bgra)
                msgs.append("copied to clipboard")
            except Exception as e:
                msgs.append(f"clipboard failed ({e})")
        if self.v_shot_save.get():
            folder = self.v_shot_dir.get()
            name = time.strftime(f"{APP}_%Y-%m-%d_%H-%M-%S")

            def save():
                try:
                    os.makedirs(folder, exist_ok=True)
                    path = os.path.join(folder, name + ".png")
                    n = 2
                    while os.path.exists(path):
                        path = os.path.join(folder, f"{name}_{n}.png")
                        n += 1
                    with open(path, "wb") as fh:
                        fh.write(encode_png(w, h, bgra))
                    out = f"saved {os.path.basename(path)}"
                except Exception as e:
                    out = f"save failed ({e})"
                self.events.put(("info", f"Screenshot {w}×{h}: " + ", ".join(msgs + [out])))

            threading.Thread(target=save, daemon=True).start()
            self._shot_done(None)
        else:
            self._shot_done(f"Screenshot {w}×{h}: " + ", ".join(msgs))
        if self.v_beep.get():
            beep(True)

    def _shot_done(self, msg):
        self.root.attributes("-alpha", 1.0)
        self.shot_busy = False
        if msg:
            self.info(msg)

    def open_guide(self):
        """Open README.html (beside the exe, or the copy bundled inside it) in the default browser."""
        for path in (os.path.join(APP_DIR, "README.html"), resource_path("README.html")):
            if os.path.exists(path):
                try:
                    os.startfile(path)
                    self.info("Opened the user guide in your browser")
                    return
                except OSError as e:
                    messagebox.showerror(APP, f"Couldn't open the user guide:\n{e}")
                    return
        messagebox.showinfo(APP, "The user guide (README.html) isn't next to ClunkyClicker.exe.")

    # ---------------- tooltips ----------------
    def _attach_tooltips(self):
        hk = lambda k: self.v_hk[k].get()
        by_var = {
            str(self.v_interval): "Time between clicks in milliseconds (1–500). 15 ms ≈ 67 clicks per second; lower is faster.",
            str(self.v_jitter): "Randomly varies each gap by up to ± this many ms, so the clicking looks less robotic. 0 = perfectly even.",
            str(self.v_button): "Which mouse button to click.",
            str(self.v_ctype): "Single or double click each time. Double counts as two clicks in the rate.",
            str(self.v_hold): "How long each click is held down, in ms. Leave at 0 unless a game misses very fast clicks (then try 10–30).",
            str(self.v_repcount): "Number of clicks before it stops (with 'Stop after … clicks' selected).",
            str(self.v_rep_d): "Days before it stops (with the time 'Stop after' selected).",
            str(self.v_rep_h): "Hours (0–23) before it stops.",
            str(self.v_rep_m): "Minutes (0–59) before it stops.",
            str(self.v_rep_s): "Seconds (0–59) before it stops.",
            str(self.v_fx): "Horizontal screen position in pixels. 'Pick spot' fills this in.",
            str(self.v_fy): "Vertical screen position in pixels.",
            str(self.v_cap_btn): "Mouse button for steps added with the capture hotkey.",
            str(self.v_cap_count): "How many clicks, or how many seconds of clicking, for steps added with the capture hotkey.",
            str(self.v_cap_unit): "Clicks: a set number. Seconds: keep clicking for that long.",
            str(self.v_cap_int): "Milliseconds between clicks for captured steps.",
            str(self.v_mrepeat): "How many times to run the whole macro. 0 = forever (until you stop it).",
            str(self.v_shot_dir): "Folder screenshots are saved in.",
            str(self.v_awake_min): "How many idle minutes before keep-awake nudges. It only nudges when you're really idle.",
            str(self.v_awake_method): "Mouse wiggle: moves 1 px and back. F15: presses a key no keyboard has. Neither types anything.",
        }
        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, (ttk.Labelframe, ttk.Notebook, ttk.Frame, tk.Frame)):
                    walk(c)
                    continue
                text = None
                try:
                    text = c.cget("text")
                except tk.TclError:
                    pass
                tip = _tip_for_text(text) if isinstance(text, str) else None
                if tip is None:
                    try:
                        tip = by_var.get(str(c.cget("textvariable")))
                    except tk.TclError:
                        pass
                if tip:
                    self.tips.add(c, tip)
                walk(c)
        walk(self.root)
        self.tips.add(self.cb_mode, "What to capture: drag a box, every screen at once, or one monitor.")
        self.tips.add(self.tree, "The macro's steps, run top to bottom. Double-click a step to edit it; the Delete key removes it.")
        self.tips.add(self.dev_tree, "Physical clicks per mouse/trackpad. Logitech wireless receivers are asked which mouse is "
                                     "paired, so the mouse's own name shows. Double-click a device to give it your own name.")
        self.tips.add(self.btn_click, lambda: f"Start/stop the autoclicker. From this button it waits 2 s so it won't click itself; {hk('hk_clicker')} starts instantly.")
        self.tips.add(self.btn_macro, lambda: f"Run/stop the macro (2 s delay from the button). Hotkey: {hk('hk_macro')}.")
        self.tips.add(self.btn_inv, lambda: f"Turn mouse inversion on/off. Hotkey: {hk('hk_invert')}. Turn it off before using the desktop.")
        self.tips.add(self.btn_shot, lambda: f"Take a screenshot now. Hotkey: {hk('hk_shot')}.")
        self.tips.add(self.btn_game, "Turn Game mode on/off: mutes the Windows key and the accessibility shortcuts ticked above.")
        self.tips.add(self.lbl_click, lambda: f"Autoclicker. Click to start/stop (2 s delay). Hotkey: {hk('hk_clicker')}.")
        self.tips.add(self.lbl_macro, lambda: f"Macro. Click to run/stop (2 s delay). Hotkey: {hk('hk_macro')}.")
        self.tips.add(self.lbl_inv, lambda: f"Mouse inversion. Click to turn on/off. Hotkey: {hk('hk_invert')}.")
        self.tips.add(self.lbl_hold, lambda: (f"Hold keys: hold a key or mouse button and press {hk('hk_hold')} to keep it "
                                              f"held. Press the key again to let go. Click here to let go of everything."))
        self.tips.add(self.lbl_awake, "Keep awake. Click to turn on/off; settings are on the Hotkeys & settings tab.")
        self.tips.add(self.lbl_game, "Game mode: mutes the Windows key and accessibility shortcuts. Click to turn on/off.")
        for w in (self.counter_bar, self.lbl_total, self.lbl_split):
            self.tips.add(w, "Lifetime clicks on this PC. Click for the full breakdown by source, button and device.")
        self.tips.add(self.lbl_shotkey, "Your screenshot hotkey (change it on the Hotkeys & settings or Screenshot tab). "
                                        "Click here to take a screenshot now.")

    # ---------------- game mode ----------------
    GAME_OPTS = [("win", "Windows key (Start menu and all Win+ shortcuts)"),
                 ("sticky", "Sticky Keys shortcut (press Shift 5 times)"),
                 ("filter", "Filter Keys shortcut (hold right Shift 8 seconds)"),
                 ("toggle", "Toggle Keys shortcut (hold Num Lock 5 seconds)"),
                 ("mouse", "Mouse Keys shortcut (Left Alt + Left Shift + Num Lock)"),
                 ("contrast", "High Contrast shortcut (Left Alt + Left Shift + Print Screen)")]

    def _build_game(self):
        f = self.tab_game
        ttk.Label(f, wraplength=600, justify="left",
                  text="Game mode stops the keys that pop up Windows features in the middle of a game. Tick what "
                       "to block, then turn it on with the button, the Game mode box at the top, the tray menu or "
                       "a hotkey (set one on the Hotkeys & settings tab).").pack(anchor="w")
        g = ttk.LabelFrame(f, text="Block while Game mode is on", padding=8)
        g.pack(fill="x", pady=10)
        self.v_game = {}
        for key, label in self.GAME_OPTS:
            v = tk.BooleanVar(value=self.s.get(f"game_{key}", True))
            self.v_game[key] = v
            ttk.Checkbutton(g, text=label, variable=v, command=self._game_opts_changed).pack(anchor="w", pady=1)
        bf = ttk.Frame(f)
        bf.pack(fill="x")
        self.btn_game = ttk.Button(bf, text="Turn Game mode ON", command=self.toggle_game)
        self.btn_game.pack(side="left", ipadx=10, ipady=4)
        ttk.Label(f, style="Muted.TLabel", wraplength=600, justify="left",
                  text="The accessibility features themselves aren't touched, only their keyboard shortcuts, so if you "
                       "actually use Sticky Keys it keeps working. Changes last for this Windows session only and are "
                       "put back exactly when Game mode turns off or ClunkyClicker exits (or at the latest when you "
                       "sign out). Ctrl+Alt+Del always works.").pack(anchor="w", pady=(10, 0))

    def _game_keys(self):
        return [k for k, v in self.v_game.items() if v.get() and k != "win"]

    def set_game(self, on, quiet=False):
        if on:
            self.access_guard.apply(self._game_keys())
            self.hooks.block_win = bool(self.v_game["win"].get())
        else:
            self.access_guard.restore()
            self.hooks.block_win = False
        changed = self.game_active != on
        self.game_active = on
        if changed and not quiet:
            self.info("Game mode ON: Windows key and accessibility shortcuts muted" if on else "Game mode off")
            self.feedback(on)

    def toggle_game(self):
        self.set_game(not self.game_active)

    def _game_opts_changed(self):
        if self.game_active:
            self.set_game(True, quiet=True)

    def _apply_count_apps(self):
        self.tray.count_apps = bool(self.v_count_apps.get())
        self._snapshot()
        DIAG.log("INFO", f"count clicks per app {'on' if self.tray.count_apps else 'off'}")

    # ---------------- emergency stop ----------------
    def _panic_now(self):
        """Runs on the hook thread the moment the key is pressed: only thread-safe signals here."""
        self.worker.stop_evt.set()
        if self.ratetest is not None:
            self.ratetest.abort("emergency stop")
        self.events.put(("panic", None))
        if self.s.get("panic_exit") and getattr(self, "panic_force_exit", True):
            def force():  # if the window doesn't close by itself (frozen), end the process anyway
                time.sleep(4)
                DIAG.log("PANIC", "window didn't close in 4 s; ending the process")
                os._exit(0)
            threading.Thread(target=force, daemon=True, name="panic-exit").start()

    def emergency_stop(self, source="?"):
        """Stop everything that acts on the mouse / keyboard: autoclicker, macro, rate test, inversion, held keys."""
        was = [n for n, on in (("autoclicker", self.worker.running and self.worker.kind == "clicker"),
                               ("macro", self.worker.running and self.worker.kind == "macro"),
                               ("rate test", self.ratetest is not None), ("inversion", self.inverting),
                               ("held keys", bool(self.held_names))) if on]
        self.worker.stop()
        if self.ratetest is not None:
            self.ratetest.abort("emergency stop")
        if self.inverting:
            self.inverting = False
            self._sync_invert_opts()
            self.hooks.set_inversion(False)
        self.hooks.release_hold()
        DIAG.log("PANIC", f"emergency stop from {source}: stopped {', '.join(was) or 'nothing was running'}")
        self.feedback(False)
        if self.v_panic_exit.get():
            self.quit_app()
            return "closed"
        self.info("Emergency stop: " + (f"stopped {', '.join(was)}" if was else "nothing was running"))

    # ---------------- fitting on smaller screens ----------------
    WHEEL_OWN = {"TSpinbox", "Spinbox", "TCombobox", "Treeview", "Text", "Listbox", "Scale", "TScale"}

    def _on_wheel(self, e):
        """Mouse wheel over a page scrolls it (unless the widget under the mouse uses the wheel itself)."""
        try:
            w = self.root.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):
            return
        if w is None or w.winfo_class() in self.WHEEL_OWN:
            return
        while w is not None:
            tab = getattr(w, "scroll_tab", None) or (w if isinstance(w, ScrollTab) else None)
            if tab is not None:
                tab.wheel(e.delta)
                return
            w = w.master

    def _schedule_fit(self):
        if self._fit_after:
            self.root.after_cancel(self._fit_after)
        self._fit_after = self.root.after(400, self._fit_to_monitor)  # once the window stops moving

    def _fit_to_monitor(self):
        """Keep the window on the screen it's on. It only steps in when the window runs off the screen
        (taller than the screen, or past its top or bottom): then it shrinks / moves it and the pages scroll.
        It never makes a window bigger that you resized yourself. Moving back to a bigger screen restores the
        full size only if the window is still at the size this picked."""
        self._fit_after = None
        try:
            if self.root.state() != "normal":
                return
            hwnd = int(self.root.wm_frame(), 16)
            r = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            work = window_work_area(hwnd)
            outer = r.bottom - r.top
            frame = outer - self.root.winfo_height()  # title bar + borders
            avail = work.bottom - work.top
            natural = self.root.winfo_reqheight() + frame
            if outer > avail or r.bottom > work.bottom or r.top < work.top:
                h = min(self.root.winfo_height(), avail - frame)
                y = max(work.top, min(r.top, work.bottom - (h + frame)))
                self.root.geometry(f"{self.root.winfo_width()}x{h}+{r.left}+{y}")
                if h < self.root.winfo_height():
                    self._fit_h = h  # this size was our choice, not yours
            elif (self._fit_h is not None and abs(self.root.winfo_height() - self._fit_h) <= 2
                  and natural <= avail):
                self._fit_h = None
                self.root.geometry("")  # bigger screen again and you haven't resized it: full size
                if r.top + natural > work.bottom:
                    self.root.geometry(f"+{r.left}+{max(work.top, work.bottom - natural)}")
        except (tk.TclError, ValueError, OSError):
            pass

    def reset_window_size(self):
        self._fit_h = None
        self.s["win_size"] = ""
        self.root.geometry("")
        self._schedule_fit()
        self.info("Window back to its full size")

    def _window_size_to_save(self):
        """'WxH' when you made the window smaller than its full size, else '' (full size)."""
        try:
            if not self.root.winfo_ismapped():  # not shown yet / hidden in the tray: keep what was saved
                return self.s.get("win_size", "")
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if w < 300 or h < 200:
                return self.s.get("win_size", "")
            if self._fit_h is not None and abs(h - self._fit_h) <= 2:
                return self.s.get("win_size", "")  # our own shrink for a small screen: keep what you had
            if h < self.root.winfo_reqheight() - 4 or w < self.root.winfo_reqwidth() - 4:
                return f"{w}x{h}"
        except tk.TclError:
            pass
        return ""

    # ---------------- hold keys ----------------
    def _apply_hold_fixed(self):
        vks = []
        for part in re.split(r"[,+\s]+", self.v_hold_fixed.get().strip()) if hasattr(self, "v_hold_fixed") else []:
            if not part:
                continue
            try:
                v = parse_key(part)
            except ValueError:
                self.info(f"Hold: unknown key {part!r} (examples: W, LSHIFT, SPACE, LMB)")
                continue
            if v not in vks and v not in (0x5B, 0x5C):
                vks.append(v)
        self.hooks.hold_fixed = vks

    def _foreground_root(self):
        return user32.GetAncestor(user32.GetForegroundWindow(), 2) or None

    def _hold_focus_check(self):
        """Let go of held keys when a different window comes to the front (not ClunkyClicker's own)."""
        if not self.held_names or not self._hold_fg or not self.v_hold_focus.get():
            return
        fg = self._foreground_root()
        if fg and fg != self._hold_fg and window_pid(fg) != os.getpid():
            DIAG.log("TOGGLE", "hold: another window came to the front, letting go")
            self._hold_fg = None
            self.hooks.release_hold()

    # ---------------- rate test ----------------
    def open_rate_test(self):
        if self.rt_win is not None:
            self.rt_win.deiconify()
            self.rt_win.lift()
            return
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("Find max rate")
        win.transient(self.root)
        if self.root.attributes("-topmost"):
            win.attributes("-topmost", True)
        self.rt_win = win
        f = ttk.Frame(win, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, wraplength=640, justify="left", text=(
            "Finds the fastest click speed an app keeps up with. It clicks faster and faster in steps, using the "
            "Autoclicker's button and position settings, and measures the app at each one: how fast its memory grows, "
            "how long it stays busy catching up after the clicks stop, and how quickly its window responds. "
            "Keep the cursor on the target (or use a fixed spot). Moving off it, the failsafe corner, the hotkey "
            "or Stop end the test.")).pack(anchor="w")
        opts = ttk.Frame(f)
        opts.pack(anchor="w", pady=(8, 4))
        self.v_rt_step = tk.StringVar(value=str(self.s.get("rt_step_secs", 60)))
        self.v_rt_rest = tk.StringVar(value=str(self.s.get("rt_rest_secs", 15)))
        self.v_rt_early = tk.BooleanVar(value=self.s.get("rt_stop_early", True))
        ttk.Label(opts, text="Seconds per step").pack(side="left")
        ttk.Spinbox(opts, from_=15, to=600, increment=15, textvariable=self.v_rt_step, width=5).pack(side="left", padx=(4, 12))
        ttk.Label(opts, text="Rest between steps").pack(side="left")
        ttk.Spinbox(opts, from_=5, to=120, increment=5, textvariable=self.v_rt_rest, width=5).pack(side="left", padx=(4, 12))
        self.v_rt_runs = tk.StringVar(value=str(self.s.get("rt_runs", 1)))
        ttk.Label(opts, text="Runs per step").pack(side="left")
        sp_runs = ttk.Spinbox(opts, from_=1, to=3, increment=1, textvariable=self.v_rt_runs, width=3)
        sp_runs.pack(side="left", padx=(4, 12))
        self.tips.add(sp_runs, "1 = one run per step (a step that falls behind is run again to confirm). 2-3 = run every "
                               "step that many times and use the middle result: steadier for noisy games, but the test "
                               "takes 2-3 times as long.")
        ttk.Checkbutton(opts, text="Stop at the first step that falls behind", variable=self.v_rt_early).pack(side="left")
        cols = ("setting", "rate", "mem", "catchup", "cpu", "lat", "verdict")
        heads = ("Setting", "Clicks/s", "Memory MB/min", "Catch-up s", "Busiest CPU %", "Window ms", "Result")
        hfont = tkfont.nametofont("TkHeadingFont")
        widths = [max(w_, hfont.measure(h) + 24) for h, w_ in
                  zip(heads, (160, 80, 120, 95, 115, 95, 120))]
        tree = ttk.Treeview(f, columns=cols, show="headings", height=len(RATE_STEPS), selectmode="none")
        for c, h, w_ in zip(cols, heads, widths):
            tree.heading(c, text=h)
            tree.column(c, width=w_, anchor="center")
        tree.pack(fill="x", pady=(4, 4))
        for iv, dbl in RATE_STEPS:
            tree.insert("", "end", values=(f"{iv} ms {'Double' if dbl else 'Single'}", "", "", "", "", "", ""))
        self.rt_tree = tree
        self.rt_status = ttk.Label(f, text="Point at the app, then press Start test.", wraplength=640, justify="left")
        self.rt_status.pack(anchor="w", pady=(4, 0))
        self.rt_summary = ttk.Label(f, text="", wraplength=640, justify="left", font=("Segoe UI", 10, "bold"))
        self.rt_summary.pack(anchor="w", pady=(4, 0))
        bf = ttk.Frame(f)
        bf.pack(anchor="e", pady=(10, 0))
        self.rt_btn = ttk.Button(bf, text="Start test (3 s)", command=self._rt_start_stop)
        self.rt_btn.pack(side="left", padx=(0, 4))
        self.rt_use = ttk.Button(bf, text="Use fastest safe setting", state="disabled", command=self._rt_use_best)
        self.rt_use.pack(side="left", padx=(0, 4))
        ttk.Button(bf, text="Close", command=self._rt_close).pack(side="left")
        win.protocol("WM_DELETE_WINDOW", self._rt_close)
        self.rt_best = None
        place_near_cursor(win)
        set_dark_titlebar(win, self.theme_dark)

    def _rt_close(self):
        if self.ratetest is not None:
            self.ratetest.abort("window closed")
        if self.rt_win is not None:
            self.rt_win.destroy()
            self.rt_win = None

    def _rt_start_stop(self):
        if self.ratetest is not None:
            self.ratetest.abort("Stop pressed")
            return
        if self.worker.running:
            self.rt_status.config(text="Stop the autoclicker or macro first.")
            return
        self.s["rt_step_secs"] = clamp_int(self.v_rt_step, 15, 600, 60)
        self.s["rt_rest_secs"] = clamp_int(self.v_rt_rest, 5, 120, 15)
        self.s["rt_stop_early"] = bool(self.v_rt_early.get())
        self.s["rt_runs"] = clamp_int(self.v_rt_runs, 1, 3, 1)
        for item in self.rt_tree.get_children():
            vals = self.rt_tree.item(item, "values")
            self.rt_tree.item(item, values=(vals[0], "", "", "", "", "", ""))
        self.rt_summary.config(text="")
        self.rt_use.config(state="disabled")
        self.rt_btn.config(text="Stop test")
        cfg = dict(self.clicker_cfg())
        self._rt_countdown(3 if not cfg["fixed"] else 0, cfg)

    def _rt_countdown(self, n, cfg):
        if self.rt_win is None or self.rt_btn.cget("text") != "Stop test" or self.ratetest is not None:
            return
        if n > 0:
            self.rt_status.config(text=f"Hover over the app to test… {n}")
            self.root.after(1000, lambda: self._rt_countdown(n - 1, cfg))
            return
        point = (cfg["x"], cfg["y"]) if cfg["fixed"] else get_cursor()
        hwnd = root_window_at(*point)
        target = describe_target(*point)
        if not target:
            self.rt_status.config(text="That spot is on ClunkyClicker (or nothing). Point at the app and try again.")
            self.rt_btn.config(text="Start test (3 s)")
            return
        steps = list(RATE_STEPS)
        self.ratetest = RateTest(self, cfg, target, hwnd, steps, self.s["rt_step_secs"], self.s["rt_rest_secs"],
                                 self.s["rt_stop_early"], self.s["rt_runs"])
        self.rt_target = target
        self.rt_status.config(text=f"Testing {target['exe']}…")
        self.ratetest.start()

    def _rt_event(self, payload):
        kind = payload[0]
        if kind == "done":
            rt, self.ratetest = self.ratetest, None
            self.feedback(False)
            self._rt_finish(rt, payload[1])
            return
        if self.rt_win is None:
            return
        if kind == "status":
            self.rt_status.config(text=payload[1])
        elif kind == "baseline":
            b = payload[1]
            self.rt_status.config(text=f"At rest: busiest process {b['cpu']:.0f}% CPU, "
                                       f"window answers in {b['lat']:.1f} ms. Starting the steps…")
        elif kind == "row":
            i, r = payload[1], payload[2]
            item = self.rt_tree.get_children()[i]
            if "rate" in r:
                cu = "> rest" if r["catchup"] == float("inf") else f"{r['catchup']:.2f}"
                mem = "steady" if abs(r["mem_slope"]) <= 25 else f"{r['mem_slope']:+.0f}"
                vals = (r["setting"], f"{r['rate']:,.0f}", mem, cu, f"{r['cpu']:.0f}",
                        f"{r['lat_med']:.1f}", r["verdict"])
            else:
                vals = (r["setting"], "", "", "", "", "", r["verdict"])
            self.rt_tree.item(item, values=vals)

    def _rt_finish(self, rt, reason):
        results = rt.results if rt else []
        ok = [r for r in results if r["verdict"] == "keeps up"]
        self.rt_best = max(ok, key=lambda r: r["rate"]) if ok else None
        if self.rt_best:
            self.rt_best = dict(self.rt_best, setting=f"{self.rt_best['interval']} ms "
                                                       f"{'Double' if self.rt_best['double'] else 'Single'}")
        exe = rt.target["exe"] if rt else "the app"
        if self.rt_best:
            b = self.rt_best
            summary = (f"Fastest setting {exe} keeps up with: {b['setting']} (about {b['rate']:,.0f} clicks/s).")
        elif results:
            summary = f"{exe} didn't fully keep up even at the slowest step tested. Try slower than {results[0]['setting']}."
        else:
            summary = "No steps finished."
        path = ""
        if rt and results:
            path = self._rt_save(rt, summary, reason)
        DIAG.log("RATETEST", f"done ({reason or 'all steps finished'}): {summary}")
        if self.rt_win is None:
            if self.rt_best:
                self.info(summary)
            return
        self.rt_btn.config(text="Start test (3 s)")
        self.rt_use.config(state="normal" if self.rt_best else "disabled",
                           text=f"Use {self.rt_best['setting']}" if self.rt_best else "Use fastest safe setting")
        self.rt_summary.config(text=summary)
        self.rt_win.geometry("")  # grow to fit a two-line summary so the buttons stay visible
        self.rt_status.config(text=(f"Test ended: {reason}. " if reason else "Test finished. ") +
                                   (f"Results saved to diagnostics\\{os.path.basename(path)}" if path else ""))

    def _rt_save(self, rt, summary, reason):
        try:
            os.makedirs(DIAG.dir, exist_ok=True)
            exe = re.sub(r"[^A-Za-z0-9]+", "-", os.path.splitext(rt.target["exe"])[0]).strip("-") or "app"
            path = os.path.join(DIAG.dir, time.strftime(f"rate-test-{exe}-%Y%m%d-%H%M%S.txt"))
            b = rt.baseline
            lines = [f"{APP} {VERSION} rate test: {rt.target['exe']}  ({time.strftime('%Y-%m-%d %H:%M')})",
                     f"{rt.step_secs} s per step, {rt.rest_secs} s rest, {rt.runs} run(s) per step. Button {rt.cfg['button']}, "
                     f"{'fixed spot' if rt.cfg['fixed'] else 'at cursor'}, hold {rt.cfg['hold']} ms.",
                     f"At rest: memory {b['slope']:+.1f} MB/min, busiest process {b['cpu']:.0f}% CPU, window {b['lat']:.1f} ms.",
                     "", f"{'Setting':<22}{'Clicks/s':>10}{'Mem MB/min':>12}{'Catch-up s':>12}{'CPU %':>8}"
                         f"{'Window ms':>11}{'Max ms':>8}{'Recovered MB':>14}  Result"]
            for r in rt.results:
                cu = "  > rest" if r["catchup"] == float("inf") else f"{r['catchup']:.2f}"
                lines.append(f"{r['setting']:<22}{r['rate']:>10,.0f}{r['mem_slope']:>+12.1f}{cu:>12}{r['cpu']:>8.0f}"
                             f"{r['lat_med']:>11.1f}{r['lat_max']:>8.0f}{r['recovered']:>14.0f}  {r['verdict']}")
            lines += ["", summary, f"Ended: {reason or 'all steps finished'}", "",
                      "Memory MB/min: how fast the app's memory grew during the step (steady growth = a backlog of unprocessed clicks).",
                      "Catch-up s: how long the app stayed busy after the clicks stopped.",
                      "Memory trend compares the low points after clean-ups in each half of the step, so normal garbage "
                      "collection doesn't count; within +/-25 MB/min is shown as steady in the window. Longer steps give "
                      "steadier memory numbers.",
                      "Catch-up only counts while the app stays at least halfway between idle and its clicking load, "
                      "and is 0 at light load, so fade-out animations don't count. A step that falls behind is "
                      "repeated once to confirm.",
                      "Keeps up = catch-up <= 0.6 s, memory <= 25 MB/min and window < 50 ms; falling behind = "
                      "catch-up > 1.5 s, memory > 60 MB/min or window > 250 ms.",
                      "The 'at rest' numbers are for reference only; they are not subtracted from the steps."]
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            return path
        except OSError:
            DIAG.error("saving rate test results")
            return ""

    def _rt_use_best(self):
        if not self.rt_best:
            return
        self.v_interval.set(str(self.rt_best["interval"]))
        self.v_ctype.set("Double" if self.rt_best["double"] else "Single")
        self._snapshot()
        self.info(f"Autoclicker set to {self.rt_best['setting']}")

    # ---------------- diagnostics ----------------
    def _beat(self):
        self.heartbeat = time.monotonic()  # the watchdog thread treats a stale heartbeat as a frozen window
        self.root.after(250, self._beat)

    def _job_started(self, kind, point, details):
        target = describe_target(*point)
        self.watchdog.set_target(target)
        DIAG.log("JOB", f"{kind} started: {details}; clicking into "
                        f"{target['exe'] + ' (pid %d)' % target['pid'] if target else 'nothing tracked'}")

    def _log_session_start(self):
        keys = ("interval", "jitter", "button", "click_type", "hold", "repeat_mode", "pos_mode", "precise_timing",
                "theme", "close_to_tray", "game_on", "awake", "stop_on_target_exit")
        DIAG.log("START", system_summary().replace("\n", " | ") + " | settings: " +
                 ", ".join(f"{k}={self.s.get(k)}" for k in keys))
        self.watchdog.last_sample = 0  # first health sample right away

    def _toggle_diag(self):
        DIAG.enabled = bool(self.v_diag.get())
        self._snapshot()
        if DIAG.enabled:
            self._log_session_start()
            self.info(f"Diagnostics log on: {os.path.join('diagnostics', os.path.basename(DIAG.path))}")
        else:
            self.info("Diagnostics log off")

    def save_diagnostics(self):
        """Zip the log + system summary + settings (paths removed) into one file to send to whoever helps."""
        os.makedirs(DIAG.dir, exist_ok=True)
        path = os.path.join(DIAG.dir, time.strftime(f"{APP}-diagnostics-%Y%m%d-%H%M%S.zip"))
        settings = {k: v for k, v in self.s.items() if k not in ("macro",)}
        sn = self.stats.snapshot()
        summary = {k: sn[k] for k in ("total", "physical", "virtual", "clunky", "other", "today", "since")}
        summary["devices"] = {(dv.get("alias") or dv["name"]): dv["clicks"] for dv in sn["devices"].values()}
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("system.txt", scrub(system_summary()) + "\n")
                z.writestr("settings.json", scrub(json.dumps(settings, indent=2)))
                z.writestr("click-stats.json", json.dumps(summary, indent=2))
                z.writestr("recent-errors.txt", "\n\n".join(DIAG.recent_errors) or "(none)")
                for f in (DIAG.path, DIAG.path + ".1"):
                    if os.path.exists(f):
                        z.write(f, os.path.basename(f))
            subprocess.Popen(["explorer", "/select,", path])
            self.info(f"Saved {os.path.basename(path)}")
        except OSError as e:
            messagebox.showerror(APP, f"Couldn't save diagnostics:\n{e}")

    # ---------------- appearance ----------------
    def theme_mode(self):
        label = self.v_theme.get()
        return next((k for k, v in THEME_CHOICES.items() if v == label), "system")

    def apply_theme(self):
        mode = self.theme_mode()
        dark = mode == "dark" or (mode == "system" and windows_prefers_dark())
        self.theme_dark = dark
        self.pal = dict(THEMES["dark" if dark else "light"])
        self._wcache = {}
        P = self.pal
        apply_ttk_theme(self.root, dark)
        self.root.configure(bg=P["bg"])
        self.status_frame.configure(bg=P["bg"])
        self.counter_bar.configure(bg=P["bar"])
        self.lbl_total.configure(bg=P["bar"], fg=P["bar_fg"])
        self.lbl_split.configure(bg=P["bar"], fg=P["bar_muted"])
        self.lbl_shotkey.configure(bg=P["bar"], fg=P["bar_muted"])
        page_bg = ttk.Style(self.root).lookup("TFrame", "background") or P["bg"]
        for page in getattr(self, "scroll_tabs", []):
            page.set_bg(page_bg)
        self.root.option_add("*Toplevel.background", P["bg"])
        for opt, key in (("background", "field"), ("foreground", "fg"), ("selectBackground", "select"),
                         ("selectForeground", "select_fg")):
            self.root.option_add(f"*TCombobox*Listbox.{opt}", P[key])
        self._theme_popdowns(self.root)
        set_dark_titlebar(self.root, dark)

    def _theme_popdowns(self, w):
        """Combobox drop-down lists are plain Tk listboxes created once; recolour the existing ones."""
        P = self.pal
        for child in w.winfo_children():
            if isinstance(child, ttk.Combobox):
                try:
                    pd = child.tk.call("ttk::combobox::PopdownWindow", child)
                    child.tk.call(f"{pd}.f.l", "configure", "-background", P["field"], "-foreground", P["fg"],
                                  "-selectbackground", P["select"], "-selectforeground", P["select_fg"])
                except tk.TclError:
                    pass
            self._theme_popdowns(child)

    def _watch_system_theme(self):
        if self.theme_mode() == "system" and windows_prefers_dark() != self.theme_dark:
            self.apply_theme()
        self.root.after(5000, self._watch_system_theme)

    def _apply_startup(self):
        try:
            set_startup(bool(self.v_startup.get()))
            self.info("Will start with Windows (in the tray)" if self.v_startup.get() else "Removed from Windows startup")
        except OSError as e:
            self.v_startup.set(bool(get_startup()))
            messagebox.showerror(APP, f"Couldn't change Windows startup:\n{e}")

    # ---------------- click counter ----------------
    def _build_counter_bar(self):
        bar = tk.Frame(self.root, bg="#20252c", cursor="hand2")
        self.counter_bar = bar
        bar.pack(side="bottom", fill="x")
        self.lbl_total = tk.Label(bar, text="", bg="#20252c", fg="white", font=("Segoe UI", 11, "bold"), cursor="hand2")
        self.lbl_total.pack(side="left", padx=(10, 14), pady=5)
        self.lbl_split = tk.Label(bar, text="", bg="#20252c", fg="#c4cbd4", font=("Segoe UI", 10), cursor="hand2")
        self.lbl_split.pack(side="left", pady=5)
        for w in (bar, self.lbl_total, self.lbl_split):
            w.bind("<Button-1>", lambda e: self.nb.select(self.tab_stats.scroll_tab))
        self.lbl_shotkey = tk.Label(bar, text="", bg="#20252c", fg="#c4cbd4", font=("Segoe UI", 10), cursor="hand2")
        self.lbl_shotkey.pack(side="right", padx=(10, 12), pady=5)
        self.lbl_shotkey.bind("<Button-1>", lambda e: self.take_screenshot())

    def _build_stats(self):
        f = self.tab_stats
        top = ttk.Frame(f)
        top.pack(fill="x")
        self.st_big = ttk.Label(top, text="0", font=("Segoe UI", 30, "bold"))
        self.st_big.pack(anchor="w")
        self.st_since = ttk.Label(top, text="", style="Muted.TLabel")
        self.st_since.pack(anchor="w")

        g = ttk.LabelFrame(f, text="Where the clicks came from", padding=8)
        g.pack(fill="x", pady=(10, 0))
        self.st_rows = {}
        rows = [("physical", "Physical (your actual mouse)"), ("clunky", "Virtual: sent by ClunkyClicker"),
                ("other", "Virtual: sent by other programs"), ("today", "Today"), ("session", "Since ClunkyClicker started"),
                ("best", "Best day")]
        for r, (key, label) in enumerate(rows):
            ttk.Label(g, text=label).grid(row=r, column=0, sticky="w", pady=1)
            v = ttk.Label(g, text="0", font=("Segoe UI", 10, "bold"))
            v.grid(row=r, column=1, sticky="e", padx=(30, 0), pady=1)
            self.st_rows[key] = v

        g2 = ttk.LabelFrame(f, text="Physical clicks by button", padding=8)
        g2.pack(fill="x", pady=8)
        self.st_btn = {}
        for c, (key, label) in enumerate([("left", "Left"), ("right", "Right"), ("middle", "Middle"),
                                          ("x1", "Back"), ("x2", "Forward")]):
            ttk.Label(g2, text=label, style="Muted.TLabel").grid(row=0, column=c, padx=14)
            v = ttk.Label(g2, text="0", font=("Segoe UI", 11, "bold"))
            v.grid(row=1, column=c, padx=14)
            self.st_btn[key] = v

        g3 = ttk.LabelFrame(f, text="Physical clicks by device (double-click a device to rename it)", padding=8)
        g3.pack(fill="x")
        self.dev_tree = ttk.Treeview(g3, columns=("name", "clicks", "share", "last"), show="headings", height=4,
                                     selectmode="browse")
        for col, txt, w, anchor in (("name", "Device", 300, "w"), ("clicks", "Clicks", 90, "e"),
                                    ("share", "Share", 60, "e"), ("last", "Last used", 100, "center")):
            self.dev_tree.heading(col, text=txt)
            self.dev_tree.column(col, width=w, anchor=anchor, stretch=(col == "name"))
        self.dev_tree.pack(fill="x")
        self.dev_tree.bind("<Double-1>", lambda e: self._rename_device())
        self._dev_rows = None

        g4 = ttk.LabelFrame(f, text="Clicks by app", padding=8)
        g4.pack(fill="x", pady=(8, 0))
        self.app_tree = ttk.Treeview(g4, columns=("app", "clicks", "physical", "virtual", "share"), show="headings",
                                     height=5, selectmode="none")
        for col, txt, w, anchor in (("app", "App", 230, "w"), ("clicks", "Clicks", 90, "e"),
                                    ("physical", "Physical", 90, "e"), ("virtual", "Virtual", 90, "e"),
                                    ("share", "Share", 60, "e")):
            self.app_tree.heading(col, text=txt)
            self.app_tree.column(col, width=w, anchor=anchor, stretch=(col == "app"))
        self.app_tree.pack(fill="x")
        self.app_note = ttk.Label(g4, style="Muted.TLabel", wraplength=560, justify="left")
        self.app_note.pack(anchor="w", pady=(4, 0))
        self._app_rows = None

        bot = ttk.Frame(f)
        bot.pack(fill="x", pady=(8, 0))
        ttk.Button(bot, text="Reset stats…", command=self._reset_stats).pack(side="left")
        ttk.Label(bot, style="Muted.TLabel", wraplength=470, justify="left",
                  text="Counts every click on this PC while ClunkyClicker runs (window or tray). Physical = a real "
                       "device's hardware ID; virtual = sent by software.").pack(side="left", padx=(12, 0))

    def _update_counters(self):
        sn = self.stats.snapshot()
        self._set(self.lbl_total, text=f"{sn['total']:,} lifetime clicks")
        self._set(self.lbl_split, text=f"Physical {sn['physical']:,}   ·   Virtual {sn['virtual']:,}   ·   Today {sn['today']:,}")
        self._set(self.st_big, text=f"{sn['total']:,}")
        try:
            since = time.strftime("%b %d, %Y", time.strptime(sn["since"], "%Y-%m-%d"))
        except ValueError:
            since = sn["since"]
        self._set(self.st_since, text=f"lifetime clicks since {since}")
        r = self.st_rows
        self._set(r["physical"], text=f"{sn['physical']:,}")
        self._set(r["clunky"], text=f"{sn['clunky']:,}")
        self._set(r["other"], text=f"{sn['other']:,}")
        self._set(r["today"], text=f"{sn['today']:,}  ({sn['today_physical']:,} physical)")
        self._set(r["session"], text=f"{sn['session']:,}")
        self._set(r["best"], text=f"{sn['best_total']:,} on {sn['best_day']}" if sn["best_day"] else "—")
        for k, v in self.st_btn.items():
            self._set(v, text=f"{sn['buttons'].get(k, 0):,}")
        rows = []
        devs = sn["devices"]
        names = [dv.get("alias") or dv["name"] for dv in devs.values()]
        for key, dv in sorted(devs.items(), key=lambda kv: -kv[1]["clicks"]):
            name = dv.get("alias") or dv["name"]
            if names.count(name) > 1:  # e.g. two "Logitech USB Receiver"s: tell them apart
                name += f"  ·  {key.replace('VID_', 'VID ').replace('&PID_', ' / PID ')}"
            rows.append((key, name, dv["clicks"], dv.get("last", "")))
        unattributed = sn["physical"] - sum(dv["clicks"] for dv in devs.values())
        if unattributed > 0:
            rows.append(("", "Unattributed (counted before v1.2)", unattributed, ""))
        if rows != self._dev_rows:  # only redraw when something changed (keeps the selection stable)
            self._dev_rows = rows
            sel = self.dev_tree.selection()
            self.dev_tree.delete(*self.dev_tree.get_children())
            total = max(1, sn["physical"])
            for key, name, clicks, last in rows:
                self.dev_tree.insert("", "end", iid=key or "_unattributed",
                                     values=(name, f"{clicks:,}", f"{100 * clicks / total:.0f}%", last))
            if sel and self.dev_tree.exists(sel[0]):
                self.dev_tree.selection_set(sel[0])
        apps = sorted(sn["apps"].items(), key=lambda kv: -sum(kv[1]))
        if apps != self._app_rows:
            self._app_rows = apps
            self.app_tree.delete(*self.app_tree.get_children())
            total = max(1, sum(sum(v) for _, v in apps))
            for name, (ph, cl, ot) in apps:
                n = ph + cl + ot
                self.app_tree.insert("", "end", values=(name, f"{n:,}", f"{ph:,}", f"{cl + ot:,}", f"{100 * n / total:.0f}%"))
        note = ("Counting clicks per app. Desktop, taskbar, Start menu and other parts of Windows are listed as "
                "\"Windows\"." if self.v_count_apps.get() else
                "Off. Tick \"Count clicks per app\" on the Hotkeys & settings tab to see which programs your clicks go to.")
        self._set(self.app_note, text=note)
        if self._tick % 30 == 1:
            self.tray.set_tip(f"{APP}\n{sn['total']:,} lifetime clicks\nToday: {sn['today']:,}")

    def probe_devices(self):
        """Ask Logitech receivers which mouse is paired (background thread, read-only)."""
        if time.time() - self._last_probe < 30:
            return
        self._last_probe = time.time()

        def work():
            try:
                found = probe_logitech_receivers()
            except Exception:
                return
            for rkey, (dkey, name) in found.items():
                self.stats.adopt_device(rkey, dkey, name)
            self.tray.dev_cache.clear()  # next click re-resolves to the mouse's own row
            self._dev_rows = None
        threading.Thread(target=work, daemon=True, name="probe").start()

    def _rename_device(self):
        sel = self.dev_tree.selection()
        if not sel or sel[0] == "_unattributed":
            return
        key = sel[0]
        dv = self.stats.snapshot()["devices"].get(key, {})
        from tkinter import simpledialog
        new = simpledialog.askstring(APP, f"Name for this device\n({dv.get('name', key)} · {key})\n\n"
                                          "Leave blank to use the device's own name.",
                                     initialvalue=dv.get("alias") or dv.get("name", ""), parent=self.root)
        if new is not None:
            new = new.strip()
            self.stats.rename_device(key, "" if new == dv.get("name") else new)
            self._dev_rows = None
            self._update_counters()

    def _stats_autosave(self):
        self.stats.save()
        self.root.after(30000, self._stats_autosave)

    def _reset_stats(self):
        if messagebox.askyesno(APP, "Reset all click stats to zero? This can't be undone."):
            self.stats.reset()
            self._update_counters()
            self.info("Click stats reset")

    HOTKEY_LABELS = {"hk_clicker": "Start / stop autoclicker", "hk_invert": "Toggle mouse inversion",
                     "hk_macro": "Start / stop macro", "hk_capture": "Add click step at cursor (macro)",
                     "hk_shot": "Take screenshot", "hk_game": "Toggle Game mode",
                     "hk_hold": "Hold the keys / mouse buttons you're holding",
                     "hk_panic": "Emergency stop (stops everything)"}

    @staticmethod
    def _picker_keys():
        names = [f"F{i}" for i in range(1, 25)] + list("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
        names += [f"NUM{i}" for i in range(10)] + ["NUM*", "NUM+", "NUM-", "NUM.", "NUM/"]
        names += ["PAUSE", "SCROLLLOCK", "INSERT", "DELETE", "HOME", "END", "PAGEUP", "PAGEDOWN",
                  "UP", "DOWN", "LEFT", "RIGHT", "SPACE", "ENTER", "TAB", "BACKSPACE", "CAPSLOCK", "NUMLOCK",
                  "PRINTSCREEN", "`", "-", "=", "[", "]", "\\", ";", "'", ",", ".", "/",
                  "LSHIFT", "RSHIFT", "LCTRL", "RCTRL", "LALT", "RALT"]
        return names

    def _begin_hotkey(self, key):
        """Wait for a key press (real, on-screen or touch keyboard) and also offer a pick-list,
        so the hotkey can be set with just a mouse or touchscreen."""
        self._close_hotkey_picker()
        self.capturing_hotkey = key
        self.hooks.capturing = True
        self.v_hk[key].set("press a key…")
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("Set hotkey")
        win.resizable(False, False)
        win.transient(self.root)
        if self.root.attributes("-topmost"):
            win.attributes("-topmost", True)
        self._hk_picker = win
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"Hotkey for: {self.HOTKEY_LABELS.get(key, key)}", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(frm, wraplength=330, justify="left",
                  text="Press the key you want now (a real, on-screen or touch keyboard all work), "
                       "or pick it from the list:").pack(anchor="w", pady=(4, 6))
        names = self._picker_keys()
        cur = self.s.get(key, "NONE")
        v = tk.StringVar(value=pretty_key(cur) if cur in names else pretty_key("F6"))
        pretty_to_name = {pretty_key(n): n for n in names}
        cb = ttk.Combobox(frm, textvariable=v, values=[pretty_key(n) for n in names], state="readonly", height=16, width=22)
        cb.pack(anchor="w")
        self._theme_popdowns(frm)
        bf = ttk.Frame(frm)
        bf.pack(anchor="e", pady=(10, 0))
        ttk.Button(bf, text="Use this key",
                   command=lambda: self._assign_hotkey(key, pretty_to_name.get(v.get()))).pack(side="left", padx=(0, 4))
        ttk.Button(bf, text="No hotkey", command=lambda: self._assign_hotkey(key, "NONE")).pack(side="left", padx=(0, 4))
        ttk.Button(bf, text="Cancel", command=lambda: self._assign_hotkey(key, None)).pack(side="left")
        win.protocol("WM_DELETE_WINDOW", lambda: self._assign_hotkey(key, None))
        place_near_cursor(win)
        set_dark_titlebar(win, self.theme_dark)

    def _close_hotkey_picker(self):
        win = getattr(self, "_hk_picker", None)
        self._hk_picker = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    def _assign_hotkey(self, key, name):
        """name: a key name, "NONE" for no hotkey, or None to cancel."""
        self.capturing_hotkey = None
        self.hooks.capturing = False
        self._close_hotkey_picker()
        if name is None:
            self.v_hk[key].set(self.s[key])
            return
        if name != "NONE":
            for other, v in self.v_hk.items():  # swap if already in use
                if other != key and v.get() == name:
                    v.set(self.s[key])
        self.v_hk[key].set(name)
        self._snapshot()
        self._apply_hotkeys()

    def _apply_hotkeys(self):
        self.hotkeys = {}
        actions = {"hk_clicker": lambda: self.toggle_clicker(f"hotkey {self.v_hk['hk_clicker'].get()}"),
                   "hk_invert": self.toggle_invert,
                   "hk_macro": self.toggle_macro, "hk_capture": self.capture_step,
                   "hk_shot": self.take_screenshot, "hk_game": self.toggle_game}
        for key, fn in actions.items():
            try:
                self.hotkeys[parse_key(self.v_hk[key].get())] = fn
            except Exception:
                pass
        if getattr(self, "hooks", None) is not None:
            try:
                self.hooks.hold_vk = None if self.v_hk["hk_hold"].get() == "NONE" else parse_key(self.v_hk["hk_hold"].get())
            except Exception:
                self.hooks.hold_vk = None
            try:
                self.hooks.panic_vk = None if self.v_hk["hk_panic"].get() == "NONE" else parse_key(self.v_hk["hk_panic"].get())
            except Exception:
                self.hooks.panic_vk = None
            self.hooks.no_lock = {v for v in self.hotkeys} | ({self.hooks.panic_vk} if self.hooks.panic_vk else set())
            self._apply_hold_fixed()
        hk = pretty_key(self.v_hk["hk_hold"].get())
        if getattr(self, "lbl_hold_help", None) is not None:
            self.lbl_hold_help.config(text=(
                f"Hold a key or mouse button (or several), press {hk}, and let go: it stays held. Press that key again "
                f"to let go of it, or press {hk} on its own to let go of everything." if hk != "NONE" else
                "Set a Hold hotkey above to use this."))
        self.btn_click.config(text=f"Start ({self.v_hk['hk_clicker'].get()})")
        self.lbl_cap.config(text=f"Hover a spot and press {self.v_hk['hk_capture'].get()} to add a step:")

    # ---------------- event pump / refresh ----------------
    def _pump(self):
        try:
            while True:
                kind, vk = self.events.get_nowait()
                if kind == "info":
                    self.info(vk)
                    continue
                if kind == "panic":
                    if self.emergency_stop(f"hotkey {self.v_hk['hk_panic'].get()}") == "closed":
                        return
                    continue
                if kind == "hold":
                    what, changed, now_held = vk
                    first = not self.held_names and now_held
                    self.held_names = now_held
                    if first:
                        self._hold_fg = self._foreground_root()
                    DIAG.log("TOGGLE", f"hold {what}: {', '.join(changed)}; now held: {', '.join(now_held) or 'nothing'}")
                    self.feedback(bool(now_held) and what.startswith("locked"))
                    if not now_held:
                        self._hold_fg = None
                    continue
                if kind == "rt":
                    self._rt_event(vk)
                    continue
                if kind == "target_exit":
                    if self.worker.running and self.v_stop_target.get():
                        self.worker.status["msg"] = f"{vk} closed or crashed"
                        self.worker.stop()
                        self.feedback(False)
                        self.info(f"Stopped clicking: {vk} closed or crashed")
                    continue
                if kind == "probe":
                    self.probe_devices()
                    continue
                if kind == "help":
                    self.open_guide()
                    continue
                if kind in ("show", "exit", "toggle_clicker", "toggle_invert", "toggle_awake", "toggle_game"):
                    {"show": self.show_window, "exit": self.quit_app, "toggle_clicker": lambda: self.toggle_clicker("tray menu"),
                     "toggle_invert": self.toggle_invert, "toggle_awake": self.toggle_awake,
                     "toggle_game": self.toggle_game}[kind]()
                    if kind == "exit":
                        return
                    continue
                if kind != "key":
                    continue
                if self.capturing_hotkey:
                    key = self.capturing_hotkey
                    if vk == 0x1B:  # Esc cancels
                        self._assign_hotkey(key, None)
                    elif vk in (0x08, 0x2E):  # Backspace / Delete: no hotkey
                        self._assign_hotkey(key, "NONE")
                    else:
                        self._assign_hotkey(key, vk_name(vk))
                    continue
                fn = self.hotkeys.get(vk)
                if fn:
                    fn()
        except queue.Empty:
            pass
        self.root.after(20, self._pump)

    def _set(self, widget, **kw):
        """widget.config(**kw), but only when something actually changed (avoids needless redraws)."""
        key = str(widget)
        if self._wcache.get(key) != kw:
            self._wcache[key] = kw
            widget.config(**kw)

    def _refresh(self):
        w = self.worker
        running_click = w.running and w.kind == "clicker"
        running_macro = w.running and w.kind == "macro"
        awake = bool(self.v_awake.get())
        game = self.game_active
        self.tray.state.update(clicker=running_click, invert=self.inverting, awake=awake, game=game)
        self._tick += 1
        self._hold_focus_check()
        if self.root.state() == "withdrawn":  # hidden in the tray: only keep the tray tooltip fresh
            if self._tick % 20 == 1:
                sn = self.stats.snapshot()
                self.tray.set_tip(f"{APP}\n{sn['total']:,} lifetime clicks\nToday: {sn['today']:,}")
            st = w.status
            if st.get("msg") and not w.running:
                self.info(st["msg"])
                st["msg"] = ""
            self.root.after(500, self._refresh)
            return
        hk = {k: v.get() for k, v in self.v_hk.items()}
        self._set(self.lbl_click, text=f"Clicker [{hk['hk_clicker']}]: {'ON' if running_click else 'off'}",
                              bg="#2e9d4b" if running_click else self.pal["off_bg"], fg="white" if running_click else self.pal["off_fg"])
        self._set(self.lbl_macro, text=f"Macro [{hk['hk_macro']}]: {'RUNNING' if running_macro else 'idle'}",
                              bg="#2a6fd6" if running_macro else self.pal["off_bg"], fg="white" if running_macro else self.pal["off_fg"])
        self._set(self.lbl_inv, text=f"Invert [{hk['hk_invert']}]: {'ON' if self.inverting else 'off'}",
                            bg="#d6812a" if self.inverting else self.pal["off_bg"], fg="white" if self.inverting else self.pal["off_fg"])
        self._set(self.btn_click, text=f"Stop ({hk['hk_clicker']})" if running_click else f"Start ({hk['hk_clicker']})")
        self._set(self.btn_macro, text=f"Stop ({hk['hk_macro']})" if running_macro else f"Run ({hk['hk_macro']})")
        self._set(self.btn_inv, text=f"Turn inversion {'OFF' if self.inverting else 'ON'} ({hk['hk_invert']})")
        held = self.held_names
        hhk = hk.get("hk_hold", "NONE")
        held_txt = "Held: " + "+".join(short_key(n) for n in held)
        self._set(self.lbl_hold, text=(held_txt if len(held_txt) <= 17 else held_txt[:16] + "…") if held
                  else (f"Hold [{short_key(hhk)}]: off" if hhk != "NONE" else "Hold: off"),
                  bg="#1f8a8a" if held else self.pal["off_bg"], fg="white" if held else self.pal["off_fg"])
        self._set(self.lbl_awake, text=f"Awake: {'ON' if awake else 'off'}",
                              bg="#8a4fc4" if awake else self.pal["off_bg"], fg="white" if awake else self.pal["off_fg"])
        self._set(self.btn_shot, text=f"Take screenshot ({hk['hk_shot']})")
        self._set(self.lbl_shotkey, text=f"Screenshot: {pretty_key(hk['hk_shot'])}" if hk["hk_shot"] != "NONE"
                                else "Screenshot: no hotkey")
        hk_game = f" [{hk['hk_game']}]" if hk["hk_game"] != "NONE" else ""
        self._set(self.lbl_game, text=f"Game mode{hk_game}: {'ON' if game else 'off'}",
                             bg="#c0392b" if game else self.pal["off_bg"], fg="white" if game else self.pal["off_fg"])
        self._set(self.btn_game, text=f"Turn Game mode {'OFF' if game else 'ON'}" + (f" ({hk['hk_game']})" if hk_game else ""))
        if self._tick % 3 == 1:
            self._update_counters()
        st = w.status
        if w.kind == "clicker" and st:
            clicks = st.get("clicks", 0)
            el = time.perf_counter() - st.get("started", time.perf_counter())
            rate = clicks / el if running_click and el > 0.5 else 0
            self._set(self.lbl_count, text=f"{clicks:,} clicks" + (f"  ·  {rate:.1f}/s" if rate else ""))
        if w.kind == "macro" and st and running_macro:
            self.info(f"Macro: {st.get('step', '')}  ·  {st.get('clicks', 0):,} clicks")
        if st.get("msg") and not w.running:
            self.info(st["msg"])
            st["msg"] = ""
            if self.v_beep.get():
                beep(False)
        self.root.after(100, self._refresh)

    def info(self, text):
        self.lbl_info.config(text=text)

    def feedback(self, on):
        if self.v_beep.get():
            beep(on)

    def _snapshot(self):
        s = self.s
        try:
            s.update({
                "interval": clamp_int(self.v_interval, 1, 500, 15), "jitter": clamp_int(self.v_jitter, 0, 100, 0),
                "button": self.v_button.get(), "click_type": self.v_ctype.get(),
                "hold": clamp_int(self.v_hold, 0, 1000, 0), "repeat_mode": self.v_repmode.get(),
                "repeat_count": clamp_int(self.v_repcount, 1, 10_000_000, 1000), "pos_mode": self.v_posmode.get(),
                "repeat_secs": self.repeat_seconds(),
                "fixed_x": clamp_int(self.v_fx, -100000, 100000, 0), "fixed_y": clamp_int(self.v_fy, -100000, 100000, 0),
                "invert_y": bool(self.v_inv_y.get()), "invert_x": bool(self.v_inv_x.get()),
                "recenter": bool(self.v_recenter.get()), "failsafe": bool(self.v_failsafe.get()),
                "beep": bool(self.v_beep.get()), "topmost": bool(self.v_top.get()),
                "macro": self.macro, "macro_repeat": clamp_int(self.v_mrepeat, 0, 1_000_000, 0),
                "cap_button": self.v_cap_btn.get(), "cap_count": clamp_int(self.v_cap_count, 1, 1_000_000, 1),
                "cap_interval": clamp_int(self.v_cap_int, 1, 60000, 15), "cap_unit": self.v_cap_unit.get(),
                "awake": bool(self.v_awake.get()), "awake_method": self.v_awake_method.get(),
                "shot_mode": self.v_shot_mode.get(), "shot_save": bool(self.v_shot_save.get()),
                "shot_clip": bool(self.v_shot_clip.get()), "shot_dir": self.v_shot_dir.get(),
                "shot_hide": bool(self.v_shot_hide.get()),
                "close_to_tray": bool(self.v_close_tray.get()),
                "theme": self.theme_mode(),
                "game_on": self.game_active,
                **{f"game_{k}": bool(v.get()) for k, v in self.v_game.items()},
                "tips_on": bool(self.v_tips.get()), "precise_timing": bool(self.v_precise.get()),
                "diag_on": bool(self.v_diag.get()), "stop_on_target_exit": bool(self.v_stop_target.get()),
                "hold_release_focus": bool(self.v_hold_focus.get()), "hold_fixed": self.v_hold_fixed.get().strip(),
                "panic_exit": bool(self.v_panic_exit.get()), "count_apps": bool(self.v_count_apps.get()),
                "win_size": self._window_size_to_save(), "tips_delay": clamp_int(self.v_tips_delay, 100, 5000, 1000),
            })
            try:
                s["awake_minutes"] = max(0.5, min(120.0, float(self.v_awake_min.get())))
            except ValueError:
                pass
            for k, v in self.v_hk.items():
                if v.get() != "NONE":
                    parse_key(v.get())
                s[k] = v.get()
        except Exception:
            pass
        save_settings(s)

    def on_close_button(self):
        """The window's X: hide to the tray (keeps counting) unless that option is off."""
        if self.v_close_tray.get() and self.tray.icon_ok:
            self._snapshot()
            self.root.withdraw()
            if not self.s.get("tray_hint_shown"):
                self.tray.balloon(APP, "Still running in the tray, counting clicks. Right-click the icon to exit.")
                self.s["tray_hint_shown"] = True
                save_settings(self.s)
        else:
            self.quit_app()

    def show_window(self):
        self.root.deiconify()
        self.root.after(50, lambda: set_dark_titlebar(self.root, self.theme_dark))
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", bool(self.v_top.get())))
        self.root.focus_force()

    def quit_app(self):
        DIAG.log("INFO", "ClunkyClicker exiting")
        if getattr(self, "hooks", None) is not None and self.hooks.locked:
            self.hooks.release_hold()
            time.sleep(0.25)  # let the releases go out before the hooks close
        self.watchdog.stop_evt.set()
        self.worker.stop()
        if self.inverting:
            self.hooks.set_inversion(False)
        self._snapshot()
        self.set_game(False, quiet=True)
        self.stats.save(force=True)
        self.tray.stop()
        self.hooks.stop()
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        self.root.destroy()

    on_close = quit_app

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    sys.setswitchinterval(0.001)  # keep hook callbacks snappy while worker threads run
    if claim_single_instance():
        App().run()
