"""Run every ClunkyClicker test and write a report.

    python tests\\run_all.py                  (tests clunkyclicker.pyw next to this folder)
    python tests\\run_all.py path\\to\\clunkyclicker.pyw   [test names...]

Don't touch the mouse or keyboard while it runs (about 8-10 minutes). A running ClunkyClicker is closed
first (so the test clicks don't land in your real click stats) and started again at the end.
Reports go to tests\\reports\\: test-report-<time>.txt, plus perf-history.csv with every performance
number, compared against the previous run.
"""
import csv, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
args = sys.argv[1:]
src = os.path.abspath(args.pop(0)) if args and args[0].endswith(".pyw") else os.path.join(ROOT, "clunkyclicker.pyw")
ORDER = ["ui", "core", "hold", "invert", "panic", "ratetest", "perf"]
wanted = [a.replace("test_", "").replace(".py", "") for a in args] or ORDER
version = re.search(r'VERSION = "([^"]+)"', open(src, encoding="utf-8").read()).group(1)
reports = os.path.join(HERE, "reports")
os.makedirs(reports, exist_ok=True)

# close a running ClunkyClicker (it would count the test clicks and react to its own hotkeys)
exe = os.path.join(os.path.dirname(src), "ClunkyClicker.exe")
was_running = b"ClunkyClicker.exe" in subprocess.run(["tasklist", "/FI", "IMAGENAME eq ClunkyClicker.exe"],
                                                     capture_output=True).stdout
if was_running and os.path.exists(exe):
    print("Closing the running ClunkyClicker for the tests…")
    subprocess.run([exe, "--exit"])
    time.sleep(4)

print(f"Testing ClunkyClicker {version}: {src}\nDon't touch the mouse or keyboard until it's done.\n")
results, metrics, log = [], [], []
t_all = time.time()
for name in wanted:
    path = os.path.join(HERE, f"test_{name}.py")
    print(f"=== {name} ===", flush=True)
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, "-u", path, src], capture_output=True, text=True, timeout=900,
                           encoding="utf-8", errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        out, code = p.stdout + p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        out, code = (e.stdout or "") + "\nTIMED OUT", 1
    lines = [l for l in out.splitlines() if not re.match(r'^(invalid command name|    while executing|\("after" script\)|"\d+)', l)]
    passes = sum(l.startswith("PASS") for l in lines)
    fails = [l for l in lines if l.startswith("FAIL") or "Traceback" in l or "TIMED OUT" in l]
    for l in lines:
        if l.startswith(("PASS", "FAIL")):
            print("  " + l)
        if l.startswith("METRIC | "):
            _, name_, value_, unit_ = [x.strip() for x in l.split("|")]
            metrics.append((name_, float(value_), unit_))
    ok = code == 0 and not fails and passes > 0
    results.append((name, ok, passes, len(fails), time.time() - t0))
    log.append(f"=== {name}: {'PASS' if ok else 'FAIL'} ({passes} passed, {len(fails)} failed, {time.time() - t0:.0f} s)\n"
               + "\n".join(lines) + "\n")
    print(f"  -> {'PASS' if ok else 'FAIL'} ({time.time() - t0:.0f} s)\n", flush=True)

# performance history: compare with the previous run
hist = os.path.join(reports, "perf-history.csv")
prev = {}
if os.path.exists(hist):
    with open(hist, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            prev[row["metric"]] = (float(row["value"]), row["version"], row["date"])
stamp = time.strftime("%Y-%m-%d %H:%M")
trend = []
for name, value, unit in metrics:
    p = prev.get(name)
    note = ""
    if p:
        old = p[0]
        worse = value - old
        if worse > max(abs(old) * 0.25, {"% of a core": 1.0, "MB": 2.0, "microseconds": 100}.get(unit, 2)):
            note = f"  <-- WORSE than {p[1]} ({old:g})"
        else:
            note = f"  (was {old:g} in {p[1]})"
    trend.append(f"  {name:<52} {value:>10.2f} {unit}{note}")
if metrics:
    new_file = not os.path.exists(hist)
    with open(hist, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["date", "version", "metric", "value", "unit"])
        for name, value, unit in metrics:
            w.writerow([stamp, version, name, f"{value:.3f}", unit])

all_ok = all(ok for _, ok, *_ in results)
summary = [f"ClunkyClicker {version} test report  ({stamp}, {(time.time() - t_all) / 60:.1f} min)", ""]
summary += [f"  {'PASS' if ok else 'FAIL'}  {n:<10} {p:>3} passed  {f} failed  ({s:.0f} s)" for n, ok, p, f, s in results]
summary += ["", "OVERALL: " + ("ALL PASS" if all_ok else "SOME FAILED"), ""]
if trend:
    summary += ["Performance (compared with the previous run):"] + trend + [""]
report = os.path.join(reports, time.strftime("test-report-%Y%m%d-%H%M%S.txt"))
with open(report, "w", encoding="utf-8") as f:
    f.write("\n".join(summary) + "\n\nDetails\n-------\n" + "\n".join(log))
print("\n".join(summary))
print(f"Report: {report}")

if was_running and os.path.exists(exe):
    subprocess.Popen([exe, "--tray"])
    print("Started ClunkyClicker again (in the tray).")
sys.exit(0 if all_ok else 1)
