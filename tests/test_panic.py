"""Emergency stop: stops the autoclicker, macro, inversion and held keys (also while the window is frozen),
and with "also closes ClunkyClicker" on, closes it after letting go of everything."""
import time, threading
from _harness import *

R = Results("panic")
tgt = Target()
cc = load(pos_mode="fixed", fixed_x=tgt.center[0], fixed_y=tgt.center[1], interval=5)
W = 0x57


def scenario(app):
    tap(cc, F20); time.sleep(0.5)
    on_ui(app, app.toggle_invert); time.sleep(0.3)
    key(cc, W, True); time.sleep(0.1); tap(cc, F22); time.sleep(0.1); key(cc, W, False); time.sleep(0.4)
    busy = app.worker.running and app.inverting and is_down(W)
    tap(cc, F23); time.sleep(1.0)
    R.check("emergency stop: autoclicker, inversion and held W all stopped",
            busy and not app.worker.running and not app.inverting and not is_down(W) and not app.hooks.inv_on,
            f"busy before={busy}")
    # macro
    on_ui(app, lambda: setattr(app, "macro", [{"type": "click", "x": tgt.center[0], "y": tgt.center[1],
                                               "count": 100000, "interval": 5, "button": "Left"}]))
    tap(cc, F24); time.sleep(0.6)
    m = app.worker.running and app.worker.kind == "macro"
    tap(cc, F23); time.sleep(0.8)
    R.check("emergency stop ends a running macro", m and not app.worker.running)
    # window frozen: the stop must still reach the clicking thread and the held keys
    tap(cc, F20); time.sleep(0.5)
    key(cc, W, True); time.sleep(0.1); tap(cc, F22); time.sleep(0.1); key(cc, W, False); time.sleep(0.4)
    app.root.after(0, lambda: time.sleep(3))  # freeze the window for 3 s
    time.sleep(0.3)
    a = cc.SEND_STATS["calls"]
    tap(cc, F23); time.sleep(0.8)
    sends_after = cc.SEND_STATS["calls"] - a
    stopped = app.worker.thread is not None and not app.worker.thread.is_alive()
    R.check("works while the window is frozen (clicking and held keys stop at once)",
            stopped and not is_down(W), f"{sends_after} clicks sent after the stop")
    time.sleep(3)
    # "also closes ClunkyClicker"
    on_ui(app, lambda: (app.v_panic_exit.set(True), app._snapshot()))
    tap(cc, F20); time.sleep(0.4)
    key(cc, W, True); time.sleep(0.1); tap(cc, F22); time.sleep(0.1); key(cc, W, False); time.sleep(0.3)
    tap(cc, F23); time.sleep(2.0)
    try:
        alive = bool(app.root.winfo_exists())
    except Exception:
        alive = False
    R.check("with 'also closes ClunkyClicker': it closes and lets go of W", not alive and not is_down(W))


run_app(cc, scenario, R)
tgt.close()
sys.exit(R.finish(cc, expected=("[FREEZE]",)))  # the test freezes the window on purpose
