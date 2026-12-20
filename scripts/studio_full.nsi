Unicode True
!include "MUI2.nsh"
!ifndef APPNAME
  !define APPNAME "拾言剪辑（完整版）"
!endif
!ifndef APPID
  !define APPID "ShiyanCutFull"
!endif
!ifndef APPVERSION
  !define APPVERSION "2026.12.20"
!endif
Name "${APPNAME}"
OutFile "${OUTPUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\${APPID}"
SetCompress off
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Section
 InitPluginsDir
 SetOutPath "$PLUGINSDIR"
 File "${SEVENZ_EXE}"
 File "${SEVENZ_DLL}"
 File "/oname=payload.7z" "${PAYLOAD}"
 CreateDirectory "$INSTDIR"
 DetailPrint "正在解压完整版运行环境与识别模型，请稍候..."
 nsExec::ExecToLog '"$PLUGINSDIR\7z.exe" x "$PLUGINSDIR\payload.7z" -o"$INSTDIR" -y'
 Pop $0
 StrCmp $0 "0" +3
   MessageBox MB_ICONSTOP "解压完整版资源包失败（错误码 $0），请检查磁盘剩余空间后重试。"
   Abort
 SetOutPath "$INSTDIR"
 WriteUninstaller "$INSTDIR\Uninstall.exe"
 CreateShortcut "$SMPROGRAMS\${APPNAME}.lnk" "$INSTDIR\runtime\pythonw.exe" '-I "$INSTDIR\launch_web.pyw"'
 CreateShortcut "$DESKTOP\${APPNAME}.lnk" "$INSTDIR\runtime\pythonw.exe" '-I "$INSTDIR\launch_web.pyw"'
 WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "DisplayName" "${APPNAME}"
 WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "DisplayVersion" "${APPVERSION}"
 WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
 StrCmp "$INSTDIR" "$LOCALAPPDATA\Programs\${APPID}" +2
 Abort
 Delete "$SMPROGRAMS\${APPNAME}.lnk"
 Delete "$DESKTOP\${APPNAME}.lnk"
 DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\${APPID}"
 !include "${FILELIST}"
 Delete "$INSTDIR\Uninstall.exe"
 RMDir "$INSTDIR"
SectionEnd
