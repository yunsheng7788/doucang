import os, pathlib, sys
os.environ["DOUCANG_DESKTOP"]="1"
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import server, desktop
root=pathlib.Path(__file__).parent
tauri=(root/"frontend/src/lib/tauri.ts").read_text()
checks=[]
def ck(name,ok): checks.append(ok); print(("PASS " if ok else "FAIL ")+name)
ck("version 1.4.11", server.APP_VERSION=="1.4.11" and 'APP_VERSION = "1.4.11"' in (root/"frontend/src/lib/app-config.ts").read_text())
ck("backend update route", "/api/app/update/check" in (root/"server.py").read_text())
ck("waitForPyApi 6s poll+ready", "waitForPyApi" in tauri and "pywebviewready" in tauri and "6000" in tauri)
ck("desktop no silent browser fallback", "桌面版绝不静默跳浏览器" in tauri)
ck("checkUpdate backend first", tauri.index("/api/app/update/check") < tauri.index("api.github.com/repos"))
ck("desktop_ping", desktop.Api().desktop_ping()["success"])
ck("desktop flag env", 'DOUCANG_DESKTOP' in (root/"desktop.py").read_text())
# mock release newer
import io, json
class R:
  def __enter__(self): return self
  def __exit__(self,*a): pass
  def read(self): return json.dumps({"tag_name":"v9.9.9","html_url":"h","assets":[{"name":"DouCang.exe","browser_download_url":"https://github.com/x/y/releases/download/v9.9.9/DouCang.exe","size":123,"digest":"sha256:abc"}]}).encode()
r=server.check_latest_release(opener=lambda req,timeout=15: R())
ck("mock newer has_update+url+digest", r["success"] and r["has_update"] and r["download_url"].endswith("DouCang.exe") and r["asset_digest"]=="sha256:abc" and r["desktop"])
r2=server.check_latest_release(opener=lambda req,timeout=15: (_ for _ in ()).throw(OSError("down")))
ck("all sources fail透传", not r2["success"] and "检查更新失败" in r2["message"])
print(f"{sum(checks)}/{len(checks)}")
sys.exit(0 if all(checks) else 1)
