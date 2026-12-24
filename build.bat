@echo off
chcp 65001 >nul
cd /d %~dp0
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY goto nopython
if exist "dist\index.html" goto skipfrontend
echo [1/3] 未找到已构建界面，尝试用 Node.js 构建前端...
where npm >nul 2>nul || goto nonode
cd frontend
call npm ci --ignore-scripts || goto fail
call npm run build || goto fail
cd ..
goto install
:skipfrontend
echo [1/3] 界面已构建好，跳过前端构建，不需要 Node.js。
:install
echo [2/3] 安装打包工具（只需第一次）...
%PY% -m pip install --upgrade pyinstaller pywebview cryptography || goto fail
%PY% -m pip install pilk || echo pilk 安装失败，跳过（私信 SILK 语音将保存原始文件）
echo [3/3] 打包桌面版 exe...
%PY% -m PyInstaller --noconfirm --noconsole --onefile --name DouCang --icon assets\icon.ico --distpath dist-exe --add-data "dist;dist" --hidden-import signing.abogus --hidden-import signing.xbogus --hidden-import signing.websign --hidden-import signing.sm3 --hidden-import capture_proxy --hidden-import features_v120 --hidden-import dm_v130 --hidden-import selfcheck_v132 --hidden-import updater_v133 desktop.py || goto fail
if not exist "dist-exe\DouCang.exe" goto fail
echo.
echo 打包完成：dist-exe\DouCang.exe
echo 把 exe 放到任意文件夹双击运行，配置生成在 exe 同目录 data 文件夹，下载在 downloads 文件夹。
pause
exit /b 0
:nopython
echo 没找到 Python。请先到 python.org 安装 Python 3.10+，安装时勾选 Add python.exe to PATH，再重新双击 build.bat。
pause
exit /b 1
:nonode
echo 没找到 Node.js，且 dist 文件夹缺失。请重新解压完整压缩包，或安装 Node.js 18+ 后重试。
pause
exit /b 1
:fail
echo.
echo 打包失败，上面最后几行就是报错。把报错文字发给我，我对着修，不要发 Cookie。
pause
exit /b 1
