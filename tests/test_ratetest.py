"""Find max rate on a stand-in app that needs 4 ms per click: 20 ms keeps up, 1 ms falls behind."""
import os, time
from _harness import *

R = Results("ratetest")
tgt = Target(slow=0.004)
cc = load(pos_mode="fixed", fixed_x=tgt.center[0], fixed_y=tgt.center[1])
cc.RATE_STEPS[:] = [(20, False), (1, False)]
cc.RateTest.BASELINE = 6


def scenario(app):
    on_ui(app, app.open_rate_test)
    on_ui(app, lambda: (app.v_rt_step.set("15"), app.v_rt_rest.set("5"), app.v_rt_early.set(False), app.v_rt_runs.set("1")))
    on_ui(app, app._rt_start_stop)
    for _ in range(150):
        time.sleep(0.5)
        if app.ratetest is None and app.rt_btn.cget("text").startswith("Start"):
            break
    rows = [app.rt_tree.item(i, "values") for i in app.rt_tree.get_children()]
    print("   ", rows)
    R.check("20 ms: keeps up", rows and rows[0][-1] == "keeps up")
    R.check("1 ms: falling behind", len(rows) > 1 and rows[1][-1].startswith("falling behind"))
    R.check("report file saved", any(f.startswith("rate-test-") for f in os.listdir(cc.TEST_TMP)))


run_app(cc, scenario, R)
tgt.close()
sys.exit(R.finish(cc))
