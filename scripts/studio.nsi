Unicode True
!include "MUI2.nsh"
Name "快剪轻量版"
OutFile "${OUTPUT}"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\VideoCutLite"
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
 CreateShortcut "$SMPROGRAMS\快剪轻量版.lnk" "$INSTDIR\runtime\pythonw.exe" '-I "$INSTDIR\launch_web.pyw"'
 CreateShortcut "$DESKTOP\快剪轻量版.lnk" "$INSTDIR\runtime\pythonw.exe" '-I "$INSTDIR\launch_web.pyw"'
 WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VideoCutLite" "DisplayName" "快剪轻量版"
 WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VideoCutLite" "DisplayVersion" "2026.12.16.1"
 WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VideoCutLite" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section "Uninstall"
 StrCmp "$INSTDIR" "$LOCALAPPDATA\Programs\VideoCutLite" +2
 Abort
 Delete "$SMPROGRAMS\快剪轻量版.lnk"
 Delete "$DESKTOP\快剪轻量版.lnk"
 DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VideoCutLite"
 !include "${FILELIST}"
 Delete "$INSTDIR\Uninstall.exe"
 RMDir "$INSTDIR"
SectionEnd
