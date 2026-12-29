# ClunkyClicker tests

Automated tests that check every feature still works, and works together, after a change.

```
python tests\run_all.py
```

Don't touch the mouse or keyboard while it runs (about 8-10 minutes). A running ClunkyClicker is closed first and
started again at the end. Run one test with `python tests\run_all.py clunkyclicker.pyw hold`.

| Test | Checks |
|---|---|
| ui | pages scroll on short screens, mouse wheel, window kept within the screen, tabs, light/dark |
| core | autoclicker hotkey and clicks arriving, rapid-toggle guard, own-window guard, macro, stop when the clicked app closes, clicks per app, settings file safety |
| hold | Hold keys: lock, press again, several keys, hotkey alone, fixed list, mouse button, switching windows, with autoclicker + inversion, closing |
| invert | inversion direction; toggling it with the autoclicker at 5 ms and 1 ms never freezes hotkeys or clicking |
| panic | emergency stop ends everything (also while the window is frozen); "also closes ClunkyClicker" |
| ratetest | Find max rate on a stand-in app that can't keep up |
| perf | CPU (idle, tray, 15/5/1 ms), memory / handle / GDI / USER / thread growth, input latency of the hooks, disk use, every queue, cache and log stays bounded, huge counts |

Results: `tests\reports\test-report-<time>.txt`. Performance numbers are added to `tests\reports\perf-history.csv`
and each run shows them next to the previous run, flagging anything noticeably worse.

The tests press only spare keys (F19-F24), W, Shift and Mouse 4, click only their own test windows, and use
temporary settings and stats, so your real settings and click counts are not touched.
