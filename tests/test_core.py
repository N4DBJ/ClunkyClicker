"""Core: autoclicker hotkey start/stop and clicks arriving, rapid-toggle guard, own-window guard, macro,
stop when the clicked app closes, clicks per app, settings file safety."""
import json, os, time
from _harness import *

R = Results("core")
tgt = Target()
cc = load(pos_mode="fixed", fixed_x=tgt.center[0], fixed_y=tgt.center[1], interval=5, click_type="Single",
          count_apps=True, macro=[{"type": "click", "x": tgt.center[0], "y": tgt.center[1], "count": 20,
                                    "interval": 10, "button": "Left"}, {"type": "wait", "ms": 50}],
          macro_repeat=3)


def scenario(app):
    c0 = tgt.clicks()
    tap(cc, F20); time.sleep(1.0)
    R.check("F20 starts the autoclicker", app.worker.running and app.worker.kind == "clicker")
    tap(cc, F20); time.sleep(0.5)
    got = tgt.clicks() - c0
    R.check("F20 stops it, and its clicks arrived", not app.worker.running and got >= 100, f"{got} clicks arrived")
    # a key firing twice within 0.3 s must not flip it on and off again
    tap(cc, F20, 0.01); time.sleep(0.05); tap(cc, F20, 0.01); time.sleep(0.5)
    R.check("a second press within 0.3 s is ignored", app.worker.running)
    tap(cc, F20); time.sleep(0.5)
    R.check("stopped again", not app.worker.running)
    # refuses to click its own window
    on_ui(app, lambda: (app.v_fx.set(str(app.root.winfo_rootx() + 60)), app.v_fy.set(str(app.root.winfo_rooty() + 60))))
    time.sleep(0.4); tap(cc, F20); time.sleep(0.6)
    R.check("won't start on ClunkyClicker's own window", not app.worker.running)
    on_ui(app, lambda: (app.v_fx.set(str(tgt.center[0])), app.v_fy.set(str(tgt.center[1]))))
    time.sleep(0.4)
    # macro: 3 runs x 20 clicks
    c1 = tgt.clicks()
    tap(cc, F24); time.sleep(0.4)
    R.check("F24 runs the macro", app.worker.running and app.worker.kind == "macro")
    for _ in range(40):
        if not app.worker.running:
            break
        time.sleep(0.1)
    got = tgt.clicks() - c1
    R.check("macro finished its 3 runs (60 clicks)", not app.worker.running and got >= 55, f"{got} clicks")
    # clicks per app: the test window's process (pythonw) got them
    sn = app.stats.snapshot()
    R.check("clicks per app counted the test window", sn["apps"].get("pythonw", [0, 0, 0])[1] >= 100, str(sn["apps"]))
    # stops when the app being clicked closes
    tap(cc, F20); time.sleep(1.0)
    running = app.worker.running
    tgt.close(); time.sleep(3.0)
    R.check("stops clicking when the clicked app closes", running and not app.worker.running)


app = run_app(cc, scenario, R)
tgt.close()

# settings file: byte-order mark, backup, broken file set aside (on a temporary copy)
import importlib.util, tempfile
spec = importlib.util.spec_from_file_location("cc2", SRC); c2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(c2)
d = tempfile.mkdtemp(); c2.CONFIG_DIR = d; c2.CONFIG_FILE = os.path.join(d, "settings.json")
open(c2.CONFIG_FILE, "wb").write(b"\xef\xbb\xbf" + json.dumps({"interval": 3}).encode())
R.check("settings with a byte-order mark load", c2.load_settings()["interval"] == 3)
c2.save_settings(dict(c2.load_settings(), interval=4))
R.check("saving keeps a .bak of the previous file", os.path.exists(c2.CONFIG_FILE + ".bak"))
open(c2.CONFIG_FILE, "w").write("{broken")
c2.load_settings()
R.check("an unreadable settings file is set aside, not overwritten",
        any(f.startswith("settings.json.unreadable-") for f in os.listdir(d)))
sys.exit(R.finish(cc))
