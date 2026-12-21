import importlib.util, ctypes, time
spec = importlib.util.spec_from_file_location("cc", r"D:\!ClaudeCode\ClunkyClicker\clunkyclicker.pyw")
cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
cc.LLMHF_INJECTED = 0  # treat these test moves as a physical mouse
u = ctypes.windll.user32
h = cc.InputHooks(lambda vk: None); h.start(); h.ready.wait(2)
def move(dx, dy):
    mi = cc.INPUT(); mi.type = 0; mi.mi = cc.MOUSEINPUT(dx, dy, 0, 1, 0, 0)
    u.SendInput(1, ctypes.byref(mi), ctypes.sizeof(cc.INPUT))
def trial(label, inv_x, inv_y, dx, dy):
    h.invert_x, h.invert_y = inv_x, inv_y
    cc.set_cursor(800, 600); time.sleep(0.2)
    x0, y0 = cc.get_cursor()
    for _ in range(5):
        move(dx, dy); time.sleep(0.02)
    time.sleep(0.3)
    x1, y1 = cc.get_cursor()
    print(f"{label}: sent ({dx * 5:+}, {dy * 5:+}) -> cursor moved ({x1 - x0:+}, {y1 - y0:+})")
h.set_inversion(False); time.sleep(0.3)
trial("inversion OFF          ", False, True, 4, 4)
h.set_inversion(True); time.sleep(0.3)
trial("invert vertical        ", False, True, 4, 4)
trial("invert both            ", True, True, 4, 4)
h.set_inversion(False); time.sleep(0.3)
trial("inversion OFF again    ", False, True, 4, 4)
print("hook thread answering:", h.is_alive(), "| mover thread alive:", h.mover.is_alive())
