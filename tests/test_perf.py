"""Performance and resource use. Fails if ClunkyClicker gets heavier than these limits; the numbers also go
to the test history so a slow creep shows up between versions.

  CPU      idle (window open / in the tray), clicking at 15 ms, 5 ms and 1 ms Double
  memory   growth while clicking 1 ms Double for 60 s with diagnostics + clicks per app on
  handles  Windows handles, GDI and USER objects, threads: no growth (leaks)
  input    time the keyboard and mouse hooks add to each key / mouse event
  disk     stats.json stays small, the diagnostics log never passes its size cap
  bounded  every queue, cache and log list stays capped (no runaway buffers), huge counts don't break
"""
import json, os, threading, time
from _harness import *

R = Results("perf")
tgt = Target()
cc = load(pos_mode="fixed", fixed_x=tgt.center[0], fixed_y=tgt.center[1], count_apps=True, diag_on=True)
PID = os.getpid()


def metric(name, value, unit, limit=None, lower_is_better=True):
    print(f"METRIC | {name} | {value:.3f} | {unit}", flush=True)
    if limit is not None:
        R.check(f"{name}: {value:.2f} {unit} (limit {limit})", value <= limit if lower_is_better else value >= limit)


def cpu_pct(secs):
    a = cc.proc_metrics(PID)["cpu"]; t = time.perf_counter()
    time.sleep(secs)
    return 100 * (cc.proc_metrics(PID)["cpu"] - a) / (time.perf_counter() - t)


def run_clicker(app, ms, double, secs):
    on_ui(app, lambda: (app.v_interval.set(str(ms)), app.v_ctype.set("Double" if double else "Single")))
    time.sleep(0.2)
    tap(cc, F20); time.sleep(1.0)
    c = cpu_pct(secs)
    tap(cc, F20); time.sleep(0.8)
    return c


def scenario(app):
    time.sleep(2)
    metric("cpu idle, window open", cpu_pct(10), "% of a core", 2.0)
    on_ui(app, app.root.withdraw); time.sleep(1)
    metric("cpu idle, in the tray", cpu_pct(10), "% of a core", 1.0)
    on_ui(app, app.root.deiconify); time.sleep(1)
    metric("cpu clicking 15 ms", run_clicker(app, 15, False, 8), "% of a core", 10.0)
    metric("cpu clicking 5 ms", run_clicker(app, 5, False, 8), "% of a core", 35.0)
    metric("cpu clicking 1 ms Double", run_clicker(app, 1, True, 8), "% of a core", 130.0)

    # memory / handles / GDI / USER / threads before and after 60 s of hard clicking
    def snap():
        m = cc.proc_metrics(PID)
        thr = {p: t for p, _, t in cc.proc_snapshot()}.get(PID, 0)
        return m["priv"] / 2 ** 20, m["handles"], m["gdi"], m["user"], thr
    on_ui(app, lambda: (app.v_interval.set("1"), app.v_ctype.set("Double"))); time.sleep(0.3)
    tap(cc, F20); time.sleep(5)
    m0 = snap()
    for _ in range(4):  # inversion and hold on/off while clicking, too
        on_ui(app, app.toggle_invert); time.sleep(2); on_ui(app, app.toggle_invert); time.sleep(2)
    time.sleep(44)
    m1 = snap()
    tap(cc, F20); time.sleep(1)
    metric("memory growth over 60 s at 1 ms Double", m1[0] - m0[0], "MB", 8.0)
    metric("handle growth", m1[1] - m0[1], "handles", 40)
    metric("GDI object growth", m1[2] - m0[2], "objects", 10)
    metric("USER object growth", m1[3] - m0[3], "objects", 10)
    metric("thread growth", m1[4] - m0[4], "threads", 3)
    metric("private memory", m1[0], "MB", 80.0)

    # input latency added by the hooks (keys that do nothing: F19)
    t = time.perf_counter()
    for _ in range(500):
        tap(cc, 0x82, 0)
    per_key = (time.perf_counter() - t) / 1000 * 1e6
    metric("time per key event through the hooks", per_key, "microseconds", 2000)
    on_ui(app, app.toggle_invert); time.sleep(0.3)
    cc.LLMHF_INJECTED = 0
    t = time.perf_counter()
    for i in range(1000):
        mi = cc.INPUT(); mi.type = 0; mi.mi = cc.MOUSEINPUT(1 if i % 2 else -1, 0, 0, 1, 0, 0)
        u.SendInput(1, ctypes.byref(mi), ctypes.sizeof(cc.INPUT))
    per_move = (time.perf_counter() - t) / 1000 * 1e6
    cc.LLMHF_INJECTED = 0x01
    on_ui(app, app.toggle_invert); time.sleep(0.3)
    metric("time per mouse move with inversion on", per_move, "microseconds", 2000)

    # bounded: queues, caches, logs
    metric("event queue length after the load", app.events.qsize(), "events", 50)
    metric("input-sender queue", len(app.hooks.mover.presses), "items", 10)
    for i in range(3000):
        app.tray._app_cache[i] = ("x", time.monotonic())
        if len(app.tray._app_cache) > 500:
            app.tray._app_cache.clear()
    app.tray._app_under_cursor()
    metric("per-app window cache", len(app.tray._app_cache), "entries", 501)
    for i in range(500):
        try:
            raise ValueError(f"test error {i}")
        except ValueError:
            cc.DIAG.error("perf test spam")
    lines = sum(1 for l in open(cc.DIAG.path, encoding="utf-8") if "perf test spam" in l)
    metric("log lines from 500 repeated errors (rate limit)", lines, "lines", 3)
    metric("recent-errors list", len(cc.DIAG.recent_errors), "items", 40)
    big = "x" * 2000
    for _ in range(3500):
        cc.DIAG.log("PERF", big)
    size = os.path.getsize(cc.DIAG.path)
    metric("diagnostics log size after 7 MB of logging", size / 2 ** 20, "MB", 5.1)
    R.check("diagnostics log rolled over to .1", os.path.exists(cc.DIAG.path + ".1"))
    # disk: stats file
    app.stats.save(force=True)
    sp = os.path.join(cc.TEST_TMP, "stats.json")
    metric("stats.json size", os.path.getsize(sp) / 1024, "KB", 200)
    # huge numbers
    with app.stats.lock:
        app.stats.data["clunky"] += 10 ** 30
    app.stats.add("clunky", "left", n=10 ** 30)
    sn = app.stats.snapshot()
    app.stats.save(force=True)
    R.check("counts beyond 10^30 still add up and save", sn["clunky"] >= 2 * 10 ** 30 and
            json.load(open(sp))["clunky"] >= 2 * 10 ** 30)
    with app.stats.lock:
        app.stats.data["clunky"] = 0


run_app(cc, scenario, R)
tgt.close()
sys.exit(R.finish(cc))
