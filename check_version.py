#!/usr/bin/env python3
"""v1.4.6 打包版本门禁：标签/server/前端源码/dist/installer 五处
版本必须一致，不一致构建失败，防产物版本号漏改致更新循环。"""
import glob, os, re, sys
root = os.path.dirname(os.path.abspath(__file__))
def grab(path, pat):
    try:
        m = re.search(pat, open(os.path.join(root, path), encoding="utf-8-sig").read())
        return m.group(1) if m else ""
    except OSError:
        return ""
versions = {
    "server.py": grab("server.py", r'APP_VERSION = "([0-9.]+)"'),
    "app-config.ts": grab("frontend/src/lib/app-config.ts", r'APP_VERSION = "([0-9.]+)"'),
    "installer.nsi": grab("installer.nsi", r'!define APP_VERSION "([0-9.]+)"'),
}
dist_js = "".join(open(f, encoding="utf-8", errors="ignore").read()
                  for f in glob.glob(os.path.join(root, "dist/assets/*.js")))
base = versions["server.py"]
versions["dist"] = base if base and base in dist_js else "MISSING"
tag = sys.argv[1].lstrip("v") if len(sys.argv) > 1 and sys.argv[1] else ""
if tag:
    versions["tag"] = tag
print("versions:", versions)
bad = {k: v for k, v in versions.items() if v != base or not base}
if bad:
    print("VERSION MISMATCH:", bad); sys.exit(1)
print("version gate OK:", base)
