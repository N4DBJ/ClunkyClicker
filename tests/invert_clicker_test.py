import importlib.util, os, sys, tempfile, time, threading, subprocess, ctypes, traceback
from ctypes import wintypes as wt
SRC = sys.argv[1]
spec = importlib.util.spec_from_file_location("cc", SRC); cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
tmp = tempfile.mkdtemp(prefix="cc_inv_")
cc.DIAG.dir = tmp; cc.DIAG.path = os.path.join(tmp, "diag.log")
Orig = cc.ClickStats; cc.ClickStats = lambda p: Orig(os.path.join(tmp, "s.json"))
cc.probe_logitech_receivers = lambda log=None: {}
cc.LLMHF_INJECTED = 0          # treat our test "mouse" moves as a physical mouse
cc.save_settings = lambda s: None
u = ctypes.windll.user32
# click target window: counts left clicks in its title
tgt = subprocess.Popen([sys.executable.replace("python.exe", "pythonw.exe"), "-c", r'''
import ctypes, time
from ctypes import wintypes as wt
u=ctypes.windll.user32; k=ctypes.windll.kernel32
L=ctypes.c_ssize_t; P=ctypes.WINFUNCTYPE(L,wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM)
u.DefWindowProcW.argtypes=[wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM]; u.DefWindowProcW.restype=L
n=[0]
def proc(h,m,w,l):
    if m==0x201:
        n[0]+=1
        if n[0]%50==0: u.SetWindowTextW(h,"click target %d"%n[0])
        return 0
    if m==2: u.PostQuitMessage(0); return 0
    return u.DefWindowProcW(h,m,w,l)
cb=P(proc)
class WC(ctypes.Structure): _fields_=[("s",wt.UINT),("p",P),("a",ctypes.c_int),("b",ctypes.c_int),("i",wt.HINSTANCE),("ic",wt.HICON),("c",wt.HANDLE),("bg",wt.HBRUSH),("m",wt.LPCWSTR),("n",wt.LPCWSTR)]
wc=WC(0,cb,0,0,k.GetModuleHandleW(None),None,None,ctypes.c_void_p(6),None,"ClickTarget"); u.RegisterClassW(ctypes.byref(wc))
u.CreateWindowExW.restype=wt.HWND
h=u.CreateWindowExW(0x8,"ClickTarget","click target 0",0x10CF0000,300,300,400,300,None,None,wc.i,None)
m=wt.MSG()
while u.GetMessageW(ctypes.byref(m),None,0,0)>0: u.TranslateMessage(ctypes.byref(m)); u.DispatchMessageW(ctypes.byref(m))
'''])
time.sleep(2.5)
h = u.FindWindowW(None, "click target 0"); r = (ctypes.c_long * 4)(); u.GetWindowRect(h, r)
cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
cc.load_settings = lambda: dict(cc.DEFAULTS, beep=False, diag_on=True, pos_mode="fixed", fixed_x=cx, fixed_y=cy,
                                interval=5, click_type="Double", hk_clicker="F20", hk_invert="F21", failsafe=False)
def key(vk):
    ki = cc.INPUT(); ki.type = 1; ki.ki = cc.KEYBDINPUT(vk, 0, 0, 0, 0)
    ku = cc.INPUT(); ku.type = 1; ku.ki = cc.KEYBDINPUT(vk, 0, 2, 0, 0)
    arr = (cc.INPUT * 2)(ki, ku); u.SendInput(2, arr, ctypes.sizeof(cc.INPUT))
F20, F21 = 0x83, 0x84
moving = threading.Event()
def mover():   # a "physical" 500 Hz mouse wiggling while inversion is on
    d = 3
    while True:
        moving.wait()
        mi = cc.INPUT(); mi.type = 0; mi.mi = cc.MOUSEINPUT(d, d, 0, 1, 0, 0)  # MOUSEEVENTF_MOVE, dwExtraInfo 0
        u.SendInput(1, ctypes.byref(mi), ctypes.sizeof(cc.INPUT)); d = -d
        time.sleep(0.002)
threading.Thread(target=mover, daemon=True).start()
app = cc.App(); root = app.root; root.geometry("+1200+100")
results = []
def clicks_per_s():
    a = cc.SEND_STATS["calls"]; time.sleep(1.0); return cc.SEND_STATS["calls"] - a
def dump(tag):
    fr = sys._current_frames()
    for t in threading.enumerate():
        if t.name in ("hooks", "clicker") and t.ident in fr:
            print(f"   [{tag}] {t.name} at:", "".join(traceback.format_stack(fr[t.ident])[-3:]).replace("\n", " | "))
def scenario():
    try:
        for it in range(1, 7):
            with_clicker = it % 2 == 1
            ok = True; notes = []
            if with_clicker:
                key(F20); time.sleep(0.6)
                if not app.worker.running: ok = False; notes.append("F20 didn't start clicker")
            key(F21); time.sleep(0.5); notes.append(f"invert={'on' if app.inverting else 'OFF?'}")
            moving.set(); time.sleep(2.5); moving.clear()
            key(F21); time.sleep(0.5)
            if app.inverting: ok = False; notes.append("F21 didn't turn inversion off")
            if not with_clicker:
                key(F20); time.sleep(0.6)
                if not app.worker.running: ok = False; notes.append("F20 didn't start clicker after invert")
            rate = clicks_per_s(); notes.append(f"{rate} clicks/s sent")
            if rate < 100: ok = False
            key(F20); time.sleep(1.5)
            if app.worker.running: ok = False; notes.append("F20 didn't stop clicker"); dump(f"iter {it}")
            hook_age = time.monotonic() - app.hooks.pong
            notes.append(f"hook answered {hook_age:.1f}s ago")
            if hook_age > 3: ok = False; dump(f"iter {it}")
            results.append((it, "clicker on during invert" if with_clicker else "invert first, then clicker", ok, notes))
            print(f"iteration {it} ({results[-1][1]}): {'PASS' if ok else 'FAIL'}  " + "; ".join(notes), flush=True)
            time.sleep(0.6)
    except Exception:
        traceback.print_exc()
    finally:
        moving.clear(); app.events.put(("exit", None))
root.after(2000, lambda: threading.Thread(target=scenario, daemon=True).start())
app.run()
tgt.kill()
print("ALL PASS" if results and all(r[2] for r in results) else "SOME FAILED")
print("--- log (TOGGLE/STALL/FREEZE/ERROR):")
for line in open(cc.DIAG.path, encoding="utf-8"):
    if any(t in line for t in ("[STALL]", "[FREEZE]", "[ERROR]")) or "inversion" in line: print(line.rstrip()[:200])
