import os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import updater_v133 as u
ok=0; tot=0
def check(name, cond):
    global ok, tot; tot+=1; ok+=bool(cond); print(("PASS " if cond else "FAIL ")+name)
argv, env = u.build_powershell_helper(r"C:\x\DouCang.exe", r"C:\x\DouCang.new.exe")
script = argv[-1]
check("helper等全部进程路径", "Get-Process" in script and "$_.Path -eq $exe" in script)
check("helper写error", "error=$err" in script)
check("helper总拉起", "Start-Process" in script)
check("helper脚本纯ASCII", all(ord(c)<128 for c in script))
class R: returncode=0; stdout="PASS version | version=1.4.10"
check("预检版本一致", u.preflight_new_exe("x.exe", runner=lambda a: R(), target_version="v1.4.10")[0])
check("预检版本不一致拦截", not u.preflight_new_exe("x.exe", runner=lambda a: R(), target_version="1.5.0")[0])
def hang(a): raise TimeoutError("超过 30 秒未退出")
check("预检超时报错", not u.preflight_new_exe("x.exe", runner=hang)[0])
with tempfile.TemporaryDirectory() as d:
    exe=os.path.join(d,"DouCang.exe"); new=os.path.join(d,"DouCang.new.exe")
    open(exe,"wb").write(b"MZ"); open(new,"wb").write(b"MZ")
    u.cleanup_leftovers(exe)
    check("新鲜.new保留重试", os.path.exists(new))
    old=time.time()-8*86400; os.utime(new,(old,old))
    u.cleanup_leftovers(exe)
    check("过期.new清理", not os.path.exists(new))
print(f"{ok}/{tot}"); sys.exit(0 if ok==tot else 1)
