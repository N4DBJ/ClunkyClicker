import re, sys
root = r"D:\!ClaudeCode\ClunkyClicker"
cur = open(root + r"\README.html", encoding="utf-8").read()
tpl = open(root + r"\docs\readme_template.html", encoding="utf-8").read()
srcs = re.findall(r'<img src="(data:[^"]+)"', cur)
holes = re.findall(r'\{\{(\w+)\}\}', tpl)
print(len(srcs), "images in README.html;", len(holes), "placeholders:", holes)
assert len(srcs) == len(holes)
it = iter(srcs)
out = re.sub(r'\{\{\w+\}\}', lambda m: next(it), tpl)
open(root + r"\README.html", "w", encoding="utf-8").write(out)
print("written", len(out), "| footer 1.5.3:", "ClunkyClicker 1.5.3</footer>" in out, "| diag section:", 'id="diag"' in out)
