import os,sys,tempfile
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import updater_v133 as u
class R: returncode=0; stdout="PASS version | version=1.4.7"
ok,d=u.preflight_new_exe("x.exe",runner=lambda a:R()); assert ok and "1.4.7" in d,d
with tempfile.TemporaryDirectory() as td:
 exe=os.path.join(td,"DouCang.exe"); open(exe,"w").close()
 old=os.path.join(td,"DouCang.old.20261226151954.exe"); open(old,"w").close()
 u.cleanup_leftovers_retry(exe,attempts=2,delay=0,sleep=lambda s:None)
 assert not os.path.exists(old) and os.path.exists(exe)
print("tests_v147 OK")
import selfcheck_v132
src=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"selfcheck_v132.py")).read()
assert "_search_lock" in src
print("search serial OK")
import server as srv
c=srv._aweme_bgm_candidates({"music":{"id":"123","play_url":{"uri":"abc","url_list":["https://x/y.mp3"]}}},True)
assert c[0].endswith("music_id=123") and "https://x/y.mp3" in c,c
assert "DouCangSingleInstance" in open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"desktop.py")).read()
print("bgm+single OK")
_d=open(os.path.join(os.path.dirname(os.path.abspath(__file__)),"desktop.py")).read()
assert "pystray" in _d and "tray_minimize" in _d and "os._exit(0)" in _d
print("tray+cleanup OK")
