import os,sys,tempfile,types
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import updater_v133 as up
fails=[]
def ck(n,c):
    print(('PASS' if c else 'FAIL'),n)
    if not c: fails.append(n)
# preflight ok/fail/crash
ck('preflight ok', up.preflight_new_exe('x.exe',runner=lambda a:types.SimpleNamespace(returncode=0))[0])
ck('preflight nonzero', not up.preflight_new_exe('x.exe',runner=lambda a:types.SimpleNamespace(returncode=2))[0])
def boom(a): raise OSError('nope')
ck('preflight crash', not up.preflight_new_exe('x.exe',runner=boom)[0])
# helper env cleaned
os.environ['_PYI_TEST']='1'; os.environ['_MEIPASS']='/tmp/x'
argv,env=up.build_powershell_helper('/tmp/DouCang.exe','/tmp/DouCang.new.exe')
ck('helper env cleaned','_PYI_TEST' not in env and '_MEIPASS' not in env)
ck('helper logs result','update-result.json' in argv[-1])
# defer_launch uses helper, does not rename exe
with tempfile.TemporaryDirectory() as d:
    exe=os.path.join(d,'DouCang.exe'); tmp=os.path.join(d,'DouCang.new.exe')
    open(exe,'wb').write(b'old'); open(tmp,'wb').write(b'new')
    launched=[]
    r=up.apply_update(exe,tmp,defer_launch=True,helper_launcher=lambda a,cwd=None,env=None:launched.append(a))
    ck('defer mode',r['mode']=='powershell' and launched)
    ck('defer exe untouched',open(exe,'rb').read()==b'old')
    up.record_update_attempt(d,'1.4.11','preflight_failed','boom')
    a=up.read_update_attempt(d)
    ck('attempt recorded',a.get('version')=='1.4.11' and a.get('status')=='preflight_failed')
# version sync
import server
ck('server version',bool(server.APP_VERSION))
cfg=open('frontend/src/lib/app-config.ts').read()
ck('frontend version',server.APP_VERSION in cfg)

# selfcheck parallel: 17 slow items finish far below serial sum
import time, selfcheck_v132 as sc
sc._build_checks=lambda:[(f"k{i}",f"项{i}",(lambda:(time.sleep(0.5),"ok")[1])) for i in range(12)]
t0=time.time(); r=sc.run_checks(); dt=time.time()-t0
ck('selfcheck parallel', dt<3 and all(x['ok'] for x in r))
# per-item timeout marking
sc._ITEM_TIMEOUTS={'slow':1}
sc._build_checks=lambda:[('slow','慢项',lambda:(time.sleep(3),"ok")[1]),('fast','快项',lambda:'ok')]
t0=time.time(); r=sc.run_checks(); dt=time.time()-t0
ck('selfcheck item timeout', dt<2.5 and not r[0]['ok'] and '超时' in r[0]['error'] and r[1]['ok'])
print('FAILURES',fails); sys.exit(1 if fails else 0)
