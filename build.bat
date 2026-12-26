@echo off
chcp 65001 >nul
cd /d %~dp0
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY goto nopython
if exist "dist\index.html" goto skipfrontend
echo [1/4] 未找到已构建界面，尝试用 Node.js 构建前端...
where npm >nul 2>nul || goto nonode
cd frontend
call npm ci --ignore-scripts || goto fail
call npm run build || goto fail
cd ..
goto install
:skipfrontend
echo [1/4] 界面已构建好，跳过前端构建，不需要 Node.js。
:install
echo [2/4] 安装打包工具（只需第一次）...
%PY% -m pip install --upgrade pyinstaller pywebview cryptography pystray pillow || goto fail
%PY% -m pip install pilk || echo pilk 安装失败，跳过（私信 SILK 语音将保存原始文件）
echo [3/4] 打包桌面版 exe...
rem 旧版社群/收款图片已无任何引用，打包前从 dist 剥离，不进 exe
if exist "dist\qq-group.jpg" del /q "dist\qq-group.jpg"
if exist "dist\wechat-pay.png" del /q "dist\wechat-pay.png"
rem onefile 单 exe：内置更新靠单文件替换、安装布局为 DouCang.exe+uninstall.exe
rem +data+downloads，onedir 会破坏这两点，故保留 onefile；退出临时目录
rem Warning 靠更新器清理子进程环境变量 + 启动清理过期 _MEI 目录缓解。
rem --collect-all webview + winforms/edgechromium 隐藏导入补齐 pywebview
rem 依赖（win-arm64 上 x64 exe 靠系统兼容层运行，依赖缺失会启动报错）；
rem 排除非 Windows 平台模块，避免打包期探测其它架构/平台。
%PY% -m PyInstaller --noconfirm --noconsole --onefile --name DouCang --icon assets\icon.ico --distpath dist-exe --add-data "dist;dist" --add-data "assets;assets" --collect-all webview --hidden-import webview.platforms.winforms --hidden-import webview.platforms.edgechromium --exclude-module webview.platforms.cocoa --exclude-module webview.platforms.gtk --exclude-module webview.platforms.qt --exclude-module webview.platforms.android --hidden-import signing.abogus --hidden-import signing.xbogus --hidden-import signing.websign --hidden-import signing.sm3 --hidden-import features_v120 --hidden-import dm_v130 --hidden-import selfcheck_v132 --hidden-import updater_v133 desktop.py || goto fail
if not exist "dist-exe\DouCang.exe" goto fail
echo [4/4] 无头冒烟检查（--selftest，不打开窗口）...
start /wait "" "dist-exe\DouCang.exe" --selftest
if errorlevel 1 echo 警告：冒烟检查未通过，exe 可能缺依赖，请把上面的报错文字发给我。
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
