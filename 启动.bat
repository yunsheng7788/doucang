@echo off
chcp 65001 >nul
cd /d %~dp0
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY goto nopython
echo 正在启动 better-douyin，浏览器马上打开 http://127.0.0.1:8788
echo 这个窗口不要关，关了软件就停了。停止请按 Ctrl+C。
start "" /min powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 30;$i++){try{Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8788 -TimeoutSec 1 | Out-Null; Start-Process http://127.0.0.1:8788; break}catch{Start-Sleep -Milliseconds 500}}"
%PY% server.py 8788
pause
exit /b 0
:nopython
echo 没找到 Python。请先到 python.org 安装 Python 3.10+，安装时勾选 Add python.exe to PATH，再重新双击启动。
pause
exit /b 1
