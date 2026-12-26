; 抖藏 DouCang 安装包（NSIS）
; 布局：安装目录根下 DouCang.exe + uninstall.exe 并排，
; 配置文件运行时统一生成在 data\ 子文件夹，下载视频在 downloads\。
; 构建：makensis /DEXE_PATH=dist-exe\DouCang.exe /DOUT_FILE=DouCang-Setup.exe installer.nsi
Unicode True
!include "MUI2.nsh"
!include "LogicLib.nsh"

!ifndef EXE_PATH
  !define EXE_PATH "dist-exe\DouCang.exe"
!endif
!ifndef OUT_FILE
  !define OUT_FILE "DouCang-Setup.exe"
!endif
!define APP_NAME "抖藏 DouCang"
!define APP_VERSION "1.4.10"
!define PUBLISHER "yunsheng7788"
!define UNINST_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\DouCang"

Name "${APP_NAME}"
OutFile "${OUT_FILE}"
; 默认装到当前用户目录免管理员权限，安装时可改到任意目录（如 D:\DouCang）
InstallDir "$LOCALAPPDATA\Programs\DouCang"
InstallDirRegKey HKCU "${UNINST_KEY}" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
BrandingText "抖藏 DouCang · 非商用许可 · 仅供个人下载交流学习"

VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "DouCang"
VIAddVersionKey "FileDescription" "抖藏 DouCang 安装程序"
VIAddVersionKey "FileVersion" "${APP_VERSION}"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "LegalCopyright" "非商用许可 · 仅供个人下载交流学习"

!define MUI_ICON "assets\icon.ico"
!define MUI_UNICON "assets\icon.ico"
!define MUI_ABORTWARNING

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\DouCang.exe"
!define MUI_FINISHPAGE_RUN_TEXT "立即运行抖藏 DouCang"
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH

!insertmacro MUI_LANGUAGE "SimpChinese"

Section "抖藏 DouCang 主程序（必选）" SecMain
  SectionIn RO
  SetOutPath "$INSTDIR"
  ; 覆盖安装/升级只换主程序，data 配置与 downloads 下载不动；
  ; 顺手清掉内置更新残留，根目录保持只有两个 exe
  Delete "$INSTDIR\DouCang.old.exe"
  Delete "$INSTDIR\DouCang.new.exe"
  Delete "$INSTDIR\DouCang.new.exe.part"
  Delete "$INSTDIR\doucang-updater.bat"
  File "/oname=DouCang.exe" "${EXE_PATH}"
  ; 配置与下载目录预建好，根目录保持只有两个 exe
  CreateDirectory "$INSTDIR\data"
  CreateDirectory "$INSTDIR\downloads"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  ; 控制面板卸载项
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINST_KEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINST_KEY}" "DisplayIcon" "$INSTDIR\DouCang.exe"
  WriteRegStr HKCU "${UNINST_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINST_KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINST_KEY}" "NoRepair" 1
SectionEnd

Section "桌面快捷方式" SecDesktop
  CreateShortcut "$DESKTOP\抖藏 DouCang.lnk" "$INSTDIR\DouCang.exe" "" "$INSTDIR\DouCang.exe" 0
SectionEnd

Section "开始菜单快捷方式" SecStartMenu
  CreateDirectory "$SMPROGRAMS\抖藏 DouCang"
  CreateShortcut "$SMPROGRAMS\抖藏 DouCang\抖藏 DouCang.lnk" "$INSTDIR\DouCang.exe" "" "$INSTDIR\DouCang.exe" 0
  CreateShortcut "$SMPROGRAMS\抖藏 DouCang\卸载抖藏 DouCang.lnk" "$INSTDIR\uninstall.exe" "" "$INSTDIR\uninstall.exe" 0
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMain} "主程序 DouCang.exe 与卸载程序 uninstall.exe，配置在 data 文件夹"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "在桌面创建抖藏 DouCang 快捷方式"
  !insertmacro MUI_DESCRIPTION_TEXT ${SecStartMenu} "在开始菜单创建抖藏 DouCang 与卸载快捷方式"
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Section "Uninstall"
  ; 先删程序与快捷方式
  Delete "$INSTDIR\DouCang.exe"
  Delete "$INSTDIR\DouCang.old.exe"
  Delete "$INSTDIR\DouCang.new.exe"
  Delete "$INSTDIR\DouCang.new.exe.part"
  Delete "$INSTDIR\doucang-updater.bat"
  Delete "$DESKTOP\抖藏 DouCang.lnk"
  RMDir /r "$SMPROGRAMS\抖藏 DouCang"
  DeleteRegKey HKCU "${UNINST_KEY}"

  ; 询问是否保留配置（默认保留：选「是」保留，选「否」才删）
  MessageBox MB_YESNO|MB_ICONQUESTION \
    "是否保留 data 文件夹里的配置与登录状态？$\r$\n$\r$\n选「是」：保留，下次安装不用重新登录$\r$\n选「否」：连配置一起删除" \
    /SD IDYES IDYES keep_data
    RMDir /r "$INSTDIR\data"
  keep_data:

  ; 询问是否保留下载的视频（默认保留）
  MessageBox MB_YESNO|MB_ICONQUESTION \
    "是否保留 downloads 文件夹里下载的视频？$\r$\n$\r$\n选「是」：保留视频文件$\r$\n选「否」：连下载的视频一起删除（不可恢复）" \
    /SD IDYES IDYES keep_downloads
    RMDir /r "$INSTDIR\downloads"
  keep_downloads:

  Delete "$INSTDIR\uninstall.exe"
  ; 目录里若还留着保留的 data/downloads，RMDir 不带 /r 不会误删
  RMDir "$INSTDIR"
SectionEnd
