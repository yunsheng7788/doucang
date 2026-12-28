# v1.4.10 CK掩码全盖住
import re
src=open('frontend/src/components/settings/settings-account.tsx').read()
assert 'cookie.split(";")' in src and '********' in src
assert 'sessionid(?:_ss)?=' not in src  # 旧版只盖两键已移除
# 模拟掩码逻辑
cookie="sessionid=abc123; UIFID=xyz; passport_csrf_token=tok; msToken=mt"
masked="; ".join(p[:p.index("=")+1]+"********" if "=" in p else p.strip() for p in cookie.split(";"))
assert "abc123" not in masked and "=tok" not in masked and masked.count("********")==4, masked
assert 'setShow(!show)' in src  # 眼睛切换
print("tests_v1410 OK")
srv=open('server.py').read(); dsk=open('desktop.py').read(); sc=open('selfcheck_v132.py').read()
assert 'def prewarm_webview_search' in srv and 'prewarm=api.prewarm_search_window' in dsk
assert 'def prewarm_search_window' in dsk and '启动预热同源搜索窗' in dsk
assert 'prewarm_webview_search' in sc and 'webview_diag_text' in sc  # 预热+超时诊断进报告
print("prewarm tests OK")
assert 'prefer_webview=True' in srv and '_via_webview' in srv
assert '/aweme/v1/web/music/detail/' in srv  # v1.4.11 BGM 同源取新鲜地址
print("webview works/bgm tests OK")
