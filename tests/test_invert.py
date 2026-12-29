"""Mouse inversion: direction is right, and toggling it while the autoclicker runs (5 ms and 1 ms)
never freezes the hotkeys or the clicking."""
import threading, time
from _harness import *

R = Results("invert")
tgt = Target()
cc = load(pos_mode="fixed", fixed_x=tgt.center[0], fixed_y=tgt.center[1], click_type="Double")
cc.LLMHF_INJECTED = 0  # treat the test's mouse moves as a physical mouse
moving = threading.Event()


def mover():
    d = 3
    while True:
        moving.wait()
        mi = cc.INPUT(); mi.type = 0; mi.mi = cc.MOUSEINPUT(d, d, 0, 1, 0, 0)
        u.SendInput(1, ctypes.byref(mi), ctypes.sizeof(cc.INPUT)); d = -d
        time.sleep(0.002)


threading.Thread(target=mover, daemon=True).start()


def moved(app, inv_x, inv_y):
    app.hooks.invert_x, app.hooks.invert_y = inv_x, inv_y
    cc.set_cursor(800, 600); time.sleep(0.2)
    x0, y0 = cc.get_cursor()
    for _ in range(5):
        mi = cc.INPUT(); mi.type = 0; mi.mi = cc.MOUSEINPUT(4, 4, 0, 1, 0, 0)
        u.SendInput(1, ctypes.byref(mi), ctypes.sizeof(cc.INPUT)); time.sleep(0.02)
    time.sleep(0.3)
    x1, y1 = cc.get_cursor()
    return x1 - x0, y1 - y0


def scenario(app):
    dx, dy = moved(app, False, True)
    R.check("inversion off: moves normally", dx > 5 and dy > 5, f"({dx:+}, {dy:+})")
    on_ui(app, app.toggle_invert); time.sleep(0.3)
    dx, dy = moved(app, False, True)
    R.check("invert vertical: only up/down flipped", dx > 5 and dy < -5, f"({dx:+}, {dy:+})")
    dx, dy = moved(app, True, True)
    R.check("invert both: both flipped", dx < -5 and dy < -5, f"({dx:+}, {dy:+})")
    app.hooks.invert_x, app.hooks.invert_y = False, True
    on_ui(app, app.toggle_invert); time.sleep(0.3)
    for ms in (5, 1):
        on_ui(app, lambda: app.v_interval.set(str(ms)))
        for it in range(1, 5):
            with_clicker = it % 2 == 1
            if with_clicker:
                tap(cc, F20); time.sleep(0.6)
            tap(cc, F21); time.sleep(0.4)
            moving.set(); time.sleep(2.0); moving.clear()
            tap(cc, F21); time.sleep(0.4)
            off = not app.inverting
            if not with_clicker:
                tap(cc, F20); time.sleep(0.6)
            a = cc.SEND_STATS["calls"]; time.sleep(1.0); rate = cc.SEND_STATS["calls"] - a
            tap(cc, F20); time.sleep(1.2)
            stopped = not app.worker.running
            hook_ok = time.monotonic() - app.hooks.pong < 3
            R.check(f"{ms} ms round {it} ({'clicker first' if with_clicker else 'inversion first'})",
                    off and rate > 100 and stopped and hook_ok, f"{rate} sends/s, stopped={stopped}, hook ok={hook_ok}")
            time.sleep(0.5)


run_app(cc, scenario, R)
tgt.close()
sys.exit(R.finish(cc))
