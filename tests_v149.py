# v1.4.10 紧急修复回归：v1.4.8 desktop selftest 输出改为
# `PASS version | version=1.4.8`（供 updater preflight 解析 version=），
# 但 release.yml 冒烟仍用旧正则 `version \| $ver`，匹配不上 throw，
# Actions 构建冒烟失败、无 Release。本测试锁死三处一致：
# selftest 输出格式 / workflow 冒烟正则 / 全仓版本号。
import contextlib, io, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
root = os.path.dirname(os.path.abspath(__file__))
ok = 0; tot = 0
def check(name, cond):
    global ok, tot; tot += 1; ok += bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

import desktop, server
check("version present", bool(server.APP_VERSION))
cfg = open(os.path.join(root, "frontend/src/lib/app-config.ts"), encoding="utf-8").read()
check("frontend version matches server", f'APP_VERSION = "{server.APP_VERSION}"' in cfg)
nsi = open(os.path.join(root, "installer.nsi"), encoding="utf-8").read()
check("installer version matches server", f'!define APP_VERSION "{server.APP_VERSION}"' in nsi)

# 1) selftest 实际输出格式（Linux 无 webview 时 rc=1 属正常，只看 version 行）
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    desktop.run_selftest()
out = buf.getvalue()
ver = server.APP_VERSION
check("selftest 输出 version=<当前版>", f"PASS version | version={ver}" in out, )

# 2) workflow 冒烟正则必须与 selftest 输出一致
yml = open(os.path.join(root, ".github/workflows/release.yml"), encoding="utf-8").read()
check("workflow 不再用旧正则 version \\| $ver", r"version \| $ver" not in yml)
check("workflow 用 version= + [regex]::Escape($ver)",
      '"version=" + [regex]::Escape($ver) + "(?![0-9.])"' in yml)

# 3) 本地模拟 PowerShell Select-String（.NET 正则，语义同 Python re.escape 后匹配）
pattern = "version=" + re.escape(ver) + r"(?![0-9.])"  # 等价于 workflow 的 $verPattern
check("模拟冒烟正则匹配 selftest 输出", re.search(pattern, out) is not None)
check("模拟冒烟正则不误配其它版本",
      re.search(pattern, "PASS version | version=1.4.8") is None
      and re.search(pattern, "PASS version | version=11.4.10") is None
      and re.search(pattern, "PASS version | version=1.4.100") is None
      and re.search(pattern, "PASS version | version=1x4x9") is None)
# 根因留档：旧正则对新输出必然匹配不上
check("旧正则对当前输出匹配不上（根因）",
      re.search(r"version \| " + ver, out) is None)

print(f"{ok}/{tot}"); sys.exit(0 if ok == tot else 1)
