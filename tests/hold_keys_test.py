import importlib.util, os, sys, tempfile, time, threading, ctypes, traceback
SRC = sys.argv[1]
spec = importlib.util.spec_from_file_location("cc", SRC); cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
tmp = tempfile.mkdtemp(prefix="cc_hold_")
cc.DIAG.dir = tmp; cc.DIAG.path = os.path.join(tmp, "diag.log")
Orig = cc.ClickStats; cc.ClickStats = lambda p: Orig(os.path.join(tmp, "s.json"))
cc.probe_logitech_receivers = lambda log=None: {}
cc.save_settings = lambda s: None
cc.load_settings = lambda: dict(cc.DEFAULTS, beep=False, diag_on=True, hk_clicker="F20", hk_invert="F21",
                                hk_hold="F22", interval=5, failsafe=False, pos_mode="current")
u = ctypes.windll.user32
W, LSHIFT, F22, X1 = 0x57, 0xA0, 0x85, 5
def key(vk, down):   # a "physical" key (not tagged as ClunkyClicker's own)
    i = cc.INPUT(); i.type = 1; i.ki = cc.KEYBDINPUT(vk, u.MapVirtualKeyW(vk, 0), 0 if down else 2, 0, 0)
    u.SendInput(1, ctypes.byref(i), ctypes.sizeof(cc.INPUT))
def tap(vk): key(vk, True); time.sleep(0.05); key(vk, False)
def xbtn(down):      # a "physical" Mouse 4 (X1) press / release
    i = cc.INPUT(); i.type = 0; i.mi = cc.MOUSEINPUT(0, 0, 1, 0x80 if down else 0x100, 0, 0)
    u.SendInput(1, ctypes.byref(i), ctypes.sizeof(cc.INPUT))
def is_down(vk): return bool(u.GetAsyncKeyState(vk) & 0x8000)
app = cc.App(); root = app.root; root.geometry("+1200+100")
import tkinter as tk
tw = tk.Toplevel(root); tw.title("hold test target"); tw.geometry("360x220+300+300")
txt = tk.Text(tw); txt.pack(fill="both", expand=True)
results = []
def check(name, cond, info=""):
    results.append((name, bool(cond))); print(f"{'PASS' if cond else 'FAIL'}  {name}  {info}", flush=True)
P = 0.35
def scenario():
    try:
        time.sleep(1.0)
        root.after(0, lambda: (tw.lift(), tw.focus_force(), txt.focus_set())); time.sleep(0.5)
        cx = tw.winfo_rootx() + 150; cy = tw.winfo_rooty() + 100; cc.set_cursor(cx, cy)
        # 1. hold W, press F22, let go of W -> stays held
        key(W, True); time.sleep(0.1); tap(F22); time.sleep(0.1); key(W, False); time.sleep(P)
        check("1 hold W + hotkey, let go: W stays held", is_down(W) and app.held_names == ["W"], f"held={app.held_names}")
        # 2. press W again -> released
        tap(W); time.sleep(P)
        check("2 press W again: released", not is_down(W) and not app.held_names, f"held={app.held_names}")
        # 3. W + Left Shift, then hotkey alone releases both
        key(W, True); key(LSHIFT, True); time.sleep(0.1); tap(F22); time.sleep(0.1); key(W, False); key(LSHIFT, False); time.sleep(P)
        both = is_down(W) and is_down(LSHIFT)
        check("3a W + Shift held", both, f"held={app.held_names}")
        tap(F22); time.sleep(P)
        check("3b hotkey alone lets go of both", not is_down(W) and not is_down(LSHIFT) and not app.held_names)
        # 4. fixed keys: W with nothing held
        app.v_hold_fixed.set("W"); root.after(0, app._apply_hold_fixed); time.sleep(0.3)
        tap(F22); time.sleep(P)
        check("4a fixed key: hotkey alone holds W", is_down(W) and app.held_names == ["W"], f"held={app.held_names}")
        tap(F22); time.sleep(P)
        check("4b hotkey again lets go", not is_down(W) and not app.held_names)
        tap(F22); time.sleep(P); tap(W); time.sleep(P)
        check("4c fixed hold ended by pressing W", not is_down(W) and not app.held_names)
        app.v_hold_fixed.set(""); root.after(0, app._apply_hold_fixed); time.sleep(0.3)
        # 5. mouse button (Mouse 4)
        xbtn(True); time.sleep(0.1); tap(F22); time.sleep(0.15); xbtn(False); time.sleep(P)
        check("5a Mouse 4 held", is_down(X1) and app.held_names == ["MOUSE4"] and app.hooks.ms_hook, f"held={app.held_names}")
        xbtn(True); time.sleep(0.05); xbtn(False); time.sleep(P)
        check("5b press Mouse 4 again: released, mouse hook removed", not is_down(X1) and not app.held_names and not app.hooks.ms_hook)
        # 6. switching windows lets go
        key(W, True); time.sleep(0.1); tap(F22); time.sleep(0.1); key(W, False); time.sleep(P)
        real_pid = cc.window_pid
        cc.window_pid = lambda h: 0  # the window in front counts as another program's, not ClunkyClicker's
        app._hold_fg = 0x12345       # and a different window was in front when it was locked
        time.sleep(0.6)
        cc.window_pid = real_pid
        check("6 another window in front: lets go", not is_down(W) and not app.held_names, f"held={app.held_names}")
        # 7. with the autoclicker running and inversion on
        # (start the clicker directly: the normal start refuses to click ClunkyClicker's own windows)
        app.worker.start("clicker", cc.run_clicker, dict(app.clicker_cfg(), fixed=True, x=cx, y=cy)); time.sleep(0.5)
        root.after(0, app.toggle_invert); time.sleep(0.3)
        key(W, True); time.sleep(0.1); tap(F22); time.sleep(0.1); key(W, False); time.sleep(1.5)
        ok7 = is_down(W) and app.worker.running and time.monotonic() - app.hooks.pong < 3
        tap(W); time.sleep(P)
        root.after(0, app.toggle_invert); app.worker.stop(); time.sleep(0.6)
        check("7 hold works with autoclicker + inversion running", ok7 and not is_down(W) and not app.worker.running)
        # 8. exiting lets go
        key(W, True); time.sleep(0.1); tap(F22); time.sleep(0.1); key(W, False); time.sleep(P)
        held_before = is_down(W)
        app.events.put(("exit", None)); time.sleep(1.5)
        check("8 closing ClunkyClicker lets go", held_before and not is_down(W))
    except Exception:
        traceback.print_exc()
        app.events.put(("exit", None))
th = threading.Thread(target=scenario, daemon=True); th.start()
app.run()
th.join(5)
for vk in (W, LSHIFT):  # never leave anything stuck, whatever happened
    if is_down(vk): key(vk, False)
if is_down(X1): xbtn(False)
print("ALL PASS" if results and all(ok for _, ok in results) else "SOME FAILED", f"({sum(ok for _, ok in results)}/{len(results)})")
print("--- log:")
for line in open(cc.DIAG.path, encoding="utf-8"):
    if any(t in line for t in ("[TOGGLE] hold", "[STALL]", "[FREEZE]", "[ERROR]")): print(line.rstrip()[:180])
