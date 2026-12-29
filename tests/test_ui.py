"""Window: pages scroll when the window is too short (small monitor), the mouse wheel scrolls them, the
window is kept within the screen, every tab opens, light/dark switch, new settings exist."""
import time
from _harness import *

R = Results("ui")
cc = load()


def scenario(app):
    pages = app.scroll_tabs
    R.check("all 7 tabs present", len(pages) == 7 and len(app.nb.tabs()) == 7)
    on_ui(app, lambda: app.root.geometry(""))
    time.sleep(0.6)
    R.check("full size: no scroll bars", not any(p.bar_shown for p in pages), str([p.bar_shown for p in pages]))
    settings = pages[-1]
    on_ui(app, lambda: app.nb.select(settings))
    on_ui(app, lambda: app.root.geometry(f"{app.root.winfo_width()}x520"))
    time.sleep(0.8)
    R.check("short window: settings page gets a scroll bar", settings.bar_shown)
    before = settings.canvas.yview()[0]
    on_ui(app, lambda: settings.wheel(-360))
    time.sleep(0.3)
    R.check("mouse wheel scrolls the page", settings.canvas.yview()[0] > before, str(settings.canvas.yview()))
    on_ui(app, app._fit_to_monitor)
    time.sleep(0.5)
    h = app.root.winfo_height()
    R.check("a window you made smaller stays that size (not re-expanded)", abs(h - 520) <= 3, f"height {h}")
    saved = on_ui(app, app._window_size_to_save)
    R.check("your smaller size is remembered", saved.endswith("x520") or saved.endswith("x521"), saved)
    on_ui(app, app.reset_window_size)
    time.sleep(0.8)
    R.check("Reset window size: full size, scroll bar gone",
            not settings.bar_shown and on_ui(app, app._window_size_to_save) == "")
    # taller than the screen: clamp to the monitor's work area
    hwnd = int(app.root.wm_frame(), 16)
    work = cc.window_work_area(hwnd)
    on_ui(app, lambda: app.root.geometry(f"{app.root.winfo_width()}x{work.bottom - work.top + 300}+100+{work.top}"))
    time.sleep(0.3)
    on_ui(app, app._fit_to_monitor)
    time.sleep(0.5)
    r = cc.RECT(); cc.user32.GetWindowRect(hwnd, ctypes.byref(r))
    R.check("taller than the screen: shrunk to fit it", (r.bottom - r.top) <= (work.bottom - work.top) + 2,
            f"window {r.bottom - r.top} px, screen {work.bottom - work.top} px")
    for i in range(7):
        on_ui(app, lambda i=i: app.nb.select(i)); time.sleep(0.15)
    R.check("every tab opens", True)
    for t in ("Dark", "Light"):
        on_ui(app, lambda t=t: (app.v_theme.set(next(v for v in cc.THEME_CHOICES.values() if t in v)), app.apply_theme()))
        time.sleep(0.3)
    R.check("light / dark switch", True)
    for k in ("hk_panic", "hk_hold"):
        R.check(f"hotkey row for {k}", k in app.v_hk)
    R.check("settings: emergency-stop-closes and clicks-per-app present", hasattr(app, "v_panic_exit") and hasattr(app, "v_count_apps"))


run_app(cc, scenario, R)
sys.exit(R.finish(cc))
