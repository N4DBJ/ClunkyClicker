"""Shared helpers for ClunkyClicker's automated tests (Windows only).

Each test loads clunkyclicker.pyw into its own process with temporary settings/stats, so your real
settings, stats and log are never touched. Tests drive ClunkyClicker the way a person would: they press
its hotkeys with simulated key presses (spare keys F20-F24, which no normal app uses), click into a small
test window of their own, and read Windows' own key state to check the result.
"""
import ctypes
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback

u = ctypes.windll.user32
# Same screen coordinates as ClunkyClicker (which is DPI aware): without this, window positions measured
# here are scaled on a 125 % / 150 % display and clicks land beside the test window.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    u.SetProcessDPIAware()
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(os.path.dirname(HERE), "clunkyclicker.pyw")

# spare hotkeys used by the tests
F20, F21, F22, F23, F24 = 0x83, 0x84, 0x85, 0x86, 0x87
TEST_HOTKEYS = dict(hk_clicker="F20", hk_invert="F21", hk_hold="F22", hk_panic="F23", hk_macro="F24",
                    hk_capture="NONE", hk_shot="NONE", hk_game="NONE")


def load(**settings):
    """Import ClunkyClicker with temporary files and the given settings (on top of the defaults)."""
    spec = importlib.util.spec_from_file_location("cc", SRC)
    cc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cc)
    tmp = tempfile.mkdtemp(prefix="cc_test_")
    cc.TEST_TMP = tmp
    cc.DIAG.dir = tmp
    cc.DIAG.path = os.path.join(tmp, "diag.log")
    orig = cc.ClickStats
    cc.ClickStats = lambda p: orig(os.path.join(tmp, "stats.json"))
    cc.probe_logitech_receivers = lambda log=None: {}
    cc.save_settings = lambda s: None
    base = dict(cc.DEFAULTS, beep=False, diag_on=True, failsafe=False, interval=5, pos_mode="current",
                shot_dir=os.path.join(tmp, "shots"), close_to_tray=False, awake=False, game_on=False)
    base.update(TEST_HOTKEYS)
    base.update(settings)
    cc.load_settings = lambda: dict(base)
    return cc


class Results:
    def __init__(self, name):
        self.name = name
        self.items = []

    def check(self, label, ok, info=""):
        ok = bool(ok)
        self.items.append((label, ok))
        print(f"{'PASS' if ok else 'FAIL'}  {label}  {info}".rstrip(), flush=True)
        return ok

    def finish(self, cc=None, expected=()):
        """expected: log tags the test caused on purpose (e.g. "[FREEZE]" when it freezes the window)."""
        n_ok = sum(ok for _, ok in self.items)
        if cc is not None and os.path.exists(cc.DIAG.path):
            bad = [l.rstrip() for l in open(cc.DIAG.path, encoding="utf-8")
                   if any(t in l for t in ("[ERROR]", "[STALL]", "[FREEZE]") if t not in expected)]
            self.check("no errors, stalls or freezes in the log", not bad, "; ".join(x[:120] for x in bad[:3]))
            n_ok = sum(ok for _, ok in self.items)
        total = len(self.items)
        print(f"{'ALL PASS' if total and n_ok == total else 'SOME FAILED'} ({n_ok}/{total})", flush=True)
        return 0 if total and n_ok == total else 1


def key(cc, vk, down):
    """A key press that looks like a real one to ClunkyClicker (not tagged as its own)."""
    i = cc.INPUT()
    i.type = 1
    i.ki = cc.KEYBDINPUT(vk, u.MapVirtualKeyW(vk, 0), 0 if down else 2, 0, 0)
    u.SendInput(1, ctypes.byref(i), ctypes.sizeof(cc.INPUT))


def tap(cc, vk, gap=0.05):
    key(cc, vk, True)
    time.sleep(gap)
    key(cc, vk, False)


def is_down(vk):
    return bool(u.GetAsyncKeyState(vk) & 0x8000)


def release_all(cc, vks=(0x57, 0xA0, 0x10)):
    """Never leave a test key stuck down, whatever happened."""
    for vk in vks:
        if is_down(vk):
            key(cc, vk, False)
    for vk, up in ((5, 0x100),):
        if is_down(vk):
            i = cc.INPUT(); i.type = 0; i.mi = cc.MOUSEINPUT(0, 0, 1, up, 0, 0)
            u.SendInput(1, ctypes.byref(i), ctypes.sizeof(cc.INPUT))


TARGET_CODE = r'''
import ctypes, sys
from ctypes import wintypes as wt
u=ctypes.windll.user32; k=ctypes.windll.kernel32
L=ctypes.c_ssize_t; P=ctypes.WINFUNCTYPE(L,wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM)
u.DefWindowProcW.argtypes=[wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM]; u.DefWindowProcW.restype=L
k.GetModuleHandleW.restype=wt.HMODULE
u.CreateWindowExW.argtypes=[wt.DWORD,wt.LPCWSTR,wt.LPCWSTR,wt.DWORD,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wt.HWND,wt.HMENU,wt.HINSTANCE,wt.LPVOID]
u.SetWindowTextW.argtypes=[wt.HWND,wt.LPCWSTR]
n=[0]; SLOW=float(sys.argv[1]) if len(sys.argv)>1 else 0
import time
def proc(h,m,w,l):
    if m==0x201:
        n[0]+=1
        if SLOW:
            t=time.perf_counter()
            while time.perf_counter()-t<SLOW: pass
        if n[0]%10==0: u.SetWindowTextW(h,"cc test target %d"%n[0])
        return 0
    if m==2: u.PostQuitMessage(0); return 0
    return u.DefWindowProcW(h,m,w,l)
cb=P(proc)
class WC(ctypes.Structure): _fields_=[("s",wt.UINT),("p",P),("a",ctypes.c_int),("b",ctypes.c_int),("i",wt.HINSTANCE),("ic",wt.HICON),("c",wt.HANDLE),("bg",wt.HBRUSH),("m",wt.LPCWSTR),("n",wt.LPCWSTR)]
wc=WC(0,cb,0,0,k.GetModuleHandleW(None),None,None,ctypes.c_void_p(6),None,"CCTestTarget"); u.RegisterClassW(ctypes.byref(wc))
u.CreateWindowExW.restype=wt.HWND
h=u.CreateWindowExW(0x8,"CCTestTarget","cc test target 0",0x10CF0000,260,260,420,300,None,None,wc.i,None)
m=wt.MSG()
while u.GetMessageW(ctypes.byref(m),None,0,0)>0: u.TranslateMessage(ctypes.byref(m)); u.DispatchMessageW(ctypes.byref(m))
'''


class Target:
    """A small always-on-top window in its own process that counts the left clicks it gets
    (slow=seconds of work per click, to imitate a game that can't keep up)."""

    def __init__(self, slow=0.0):
        exe = sys.executable.replace("python.exe", "pythonw.exe")
        self.proc = subprocess.Popen([exe, "-c", TARGET_CODE, str(slow)])
        self.hwnd = None
        for _ in range(60):
            time.sleep(0.1)
            self.hwnd = u.FindWindowW("CCTestTarget", None)
            if self.hwnd:
                break
        if not self.hwnd:
            raise RuntimeError("the test target window did not open")
        r = (ctypes.c_long * 4)()
        u.GetWindowRect(self.hwnd, r)
        self.center = ((r[0] + r[2]) // 2, (r[1] + r[3]) // 2)

    def clicks(self):
        buf = ctypes.create_unicode_buffer(64)
        u.GetWindowTextW(self.hwnd, buf, 64)
        try:
            return int(buf.value.rsplit(" ", 1)[1])
        except (ValueError, IndexError):
            return 0

    def close(self):
        self.proc.kill()


def run_app(cc, scenario, results, settle=1.2):
    """Create the app, run scenario(app) on a helper thread while the window runs, then close."""
    app = cc.App()
    app.root.geometry("+1150+80")
    app.panic_force_exit = False  # the emergency-stop "close" option must not end the test process
    done = threading.Event()

    def body():
        try:
            time.sleep(settle)
            scenario(app)
        except Exception:
            traceback.print_exc()
            results.check("scenario ran without an exception", False)
        finally:
            done.set()
            try:
                app.events.put(("exit", None))
            except Exception:
                pass

    th = threading.Thread(target=body, daemon=True)
    th.start()
    app.run()
    th.join(10)
    release_all(cc)
    return app


def on_ui(app, fn):
    """Run fn on the window's thread and wait for it."""
    out, ev = [], threading.Event()
    app.root.after(0, lambda: (out.append(fn()), ev.set()))
    ev.wait(5)
    return out[0] if out else None
