Unicode True
!include "MUI2.nsh"
!ifndef APPNAME
  !define APPNAME "拾言剪辑（轻量版）"
!endif
!ifndef APPID
  !define APPID "ShiyanCutLite"
!endif
!ifndef APPVERSION
  !define APPVERSION "2026.12.20"
!endif
Name "${APPNAME}"
OutFile "${OUTPUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\${APPID}"
SetCompressor /SOLID zlib
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Section
 SetOutPath "$INSTDIR"
 File /r /x "__pycache__" /x ".videocut-work" "${SOURCE}\*.*"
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
