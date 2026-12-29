"""Hold keys: lock, press again, several keys, hotkey alone, fixed list, mouse button, switching windows,
with autoclicker + inversion, closing."""
import time, tkinter as tk
from _harness import *

R = Results("hold")
cc = load()
W, LSHIFT, X1 = 0x57, 0xA0, 5


def xbtn(down):
    i = cc.INPUT(); i.type = 0; i.mi = cc.MOUSEINPUT(0, 0, 1, 0x80 if down else 0x100, 0, 0)
    u.SendInput(1, ctypes.byref(i), ctypes.sizeof(cc.INPUT))


def lock(*vks):
    for v in vks: key(cc, v, True)
    time.sleep(0.1); tap(cc, F22); time.sleep(0.1)
    for v in vks: key(cc, v, False)
    time.sleep(0.35)


def scenario(app):
    P = 0.35
    tw = on_ui(app, lambda: tk.Toplevel(app.root))
    on_ui(app, lambda: (tw.title("hold test target"), tw.geometry("360x220+300+300"), tk.Text(tw).pack(fill="both", expand=True)))
    on_ui(app, lambda: (tw.lift(), tw.focus_force())); time.sleep(0.5)
    cx, cy = tw.winfo_rootx() + 150, tw.winfo_rooty() + 100
    cc.set_cursor(cx, cy)
    lock(W)
    R.check("hold W + hotkey, let go: W stays held", is_down(W) and app.held_names == ["W"], str(app.held_names))
    tap(cc, W); time.sleep(P)
    R.check("press W again: let go", not is_down(W) and not app.held_names)
    lock(W, LSHIFT)
    R.check("W + Shift held together", is_down(W) and is_down(LSHIFT))
    tap(cc, F22); time.sleep(P)
    R.check("hotkey alone lets go of everything", not is_down(W) and not is_down(LSHIFT) and not app.held_names)
    on_ui(app, lambda: (app.v_hold_fixed.set("W"), app._apply_hold_fixed())); time.sleep(0.2)
    tap(cc, F22); time.sleep(P)
    R.check("fixed list: hotkey alone holds W", is_down(W) and app.held_names == ["W"])
    tap(cc, F22); time.sleep(P)
    R.check("fixed list: hotkey again lets go", not is_down(W))
    tap(cc, F22); time.sleep(P); tap(cc, W); time.sleep(P)
    R.check("fixed list: pressing W ends it", not is_down(W) and not app.held_names)
    on_ui(app, lambda: (app.v_hold_fixed.set(""), app._apply_hold_fixed())); time.sleep(0.2)
    xbtn(True); time.sleep(0.1); tap(cc, F22); time.sleep(0.15); xbtn(False); time.sleep(P)
    R.check("Mouse 4 held (mouse hook on)", is_down(X1) and app.held_names == ["MOUSE4"] and app.hooks.ms_hook)
    xbtn(True); time.sleep(0.05); xbtn(False); time.sleep(P)
    R.check("Mouse 4 again: let go (mouse hook off)", not is_down(X1) and not app.hooks.ms_hook)
    lock(W)
    real = cc.window_pid; cc.window_pid = lambda h: 0; app._hold_fg = 0x12345
    time.sleep(0.7); cc.window_pid = real
    R.check("another program's window in front: lets go", not is_down(W) and not app.held_names)
    app.worker.start("clicker", cc.run_clicker, dict(app.clicker_cfg(), fixed=True, x=cx, y=cy)); time.sleep(0.4)
    on_ui(app, app.toggle_invert); time.sleep(0.3)
    lock(W); time.sleep(1.2)
    ok = is_down(W) and app.worker.running and time.monotonic() - app.hooks.pong < 3
    tap(cc, W); time.sleep(P)
    on_ui(app, app.toggle_invert); app.worker.stop(); time.sleep(0.4)
    R.check("hold works with autoclicker + inversion running", ok and not is_down(W))
    lock(W)
    app.events.put(("exit", None)); time.sleep(1.5)
    R.check("closing ClunkyClicker lets go", not is_down(W))


run_app(cc, scenario, R)
sys.exit(R.finish(cc))
