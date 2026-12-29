Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!include "nsDialogs.nsh"
!include "FileFunc.nsh"
!include "WinMessages.nsh"
Var FinishText
!ifndef APP_VERSION
!error "APP_VERSION is required"
!endif
!ifndef PAYLOAD
!error "PAYLOAD is required"
!endif
!ifndef OUTPUT
!error "OUTPUT is required"
!endif
Name "Remmie Host ${APP_VERSION}"
OutFile "${OUTPUT}"
InstallDir "$PROGRAMFILES64\RemmieHost"
RequestExecutionLevel admin
ManifestDPIAware true
SetCompressor /SOLID lzma
SetCompressorDictSize 32
!ifdef SIGNING_THUMBPRINT
!uninstfinalize '"${SIGNING_POWERSHELL}" -NoProfile -ExecutionPolicy Bypass -File "${SIGN_SCRIPT}" -Path "%1" -Thumbprint "${SIGNING_THUMBPRINT}"' = 0
!endif
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey /LANG=1033 "ProductName" "Remmie Host"
VIAddVersionKey /LANG=1033 "FileDescription" "Remmie Host Setup"
VIAddVersionKey /LANG=1033 "FileVersion" "${APP_VERSION}.0"
VIAddVersionKey /LANG=1033 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=1033 "LegalCopyright" "Remmie private project"
Icon "..\native\Remmie.ico"
UninstallIcon "..\native\Remmie.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Install Remmie Host"
!define MUI_WELCOMEPAGE_TEXT "This setup installs the Windows host, its private Python runtime and desktop services.$\r$\n$\r$\nFresh installs begin with sharing OFF. Set your password locally before the first Start sharing. DNS is optional for LAN access.$\r$\n$\r$\nAn upgrade closes Remmie and briefly interrupts existing connections, preserves settings and restores the previous sharing state.$\r$\n$\r$\nNo router mapping is created by Setup."
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWelcomeForUpdate
!insertmacro MUI_PAGE_WELCOME
Page custom OptionsPage OptionsLeave
!define MUI_PAGE_CUSTOMFUNCTION_SHOW UpdateProgressShown
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Remmie Host ${APP_VERSION} is installed"
!define MUI_FINISHPAGE_TEXT "$FinishText"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_WELCOME
UninstPage custom un.OptionsPage un.OptionsLeave
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "English"
Var DesktopBox
Var DesktopValue
Var BootBox
Var BootValue
Var RemoveStateBox
Var RemoveStateValue
Var Command
Var Result
Var UpdateMode
Var ReopenHost

Function .onInit
 ${IfNot} ${RunningX64}
  MessageBox MB_ICONSTOP "Remmie Host requires 64-bit Windows."
  Quit
 ${EndIf}
 ${IfNot} ${AtLeastWin10}
  MessageBox MB_ICONSTOP "Remmie Host requires Windows 10 or later."
  Quit
 ${EndIf}
 SetRegView 64
 SetShellVarContext all
 StrCpy $INSTDIR "$PROGRAMFILES64\RemmieHost"
 StrCpy $DesktopValue ${BST_CHECKED}
 StrCpy $BootValue "Keep"
 StrCpy $UpdateMode 0
 StrCpy $ReopenHost 0
 StrCpy $FinishText "Open Remmie Host from the Start menu or desktop.$\r$\n$\r$\nFresh installations ask for a password before sharing can start. Automatic Setup offers starting settings. LAN access does not require DNS."
 ; The 1.0.0 helper passes only /S. Recognize its administrator-owned staging
 ; location so this very first upgrade gets a visible progress page as well.
 ${GetParent} "$EXEDIR" $0
 ${If} $0 == "$PROGRAMFILES64\RemmieHostUpdates"
 ${AndIf} ${FileExists} "$PROGRAMFILES64\RemmieHost\installed.marker"
  ClearErrors
  FileOpen $1 "$0\owner.marker" r
  ${IfNot} ${Errors}
   FileRead $1 $2 64
   FileClose $1
   ${If} $2 == "RemmieHostUpdater-v1"
    StrCpy $UpdateMode 1
    SetSilent normal
    StrCpy $DesktopValue ${BST_UNCHECKED}
    ${If} ${FileExists} "$DESKTOP\Remmie Host.lnk"
     StrCpy $DesktopValue ${BST_CHECKED}
    ${EndIf}
   ${EndIf}
  ${EndIf}
 ${EndIf}
 ${If} ${FileExists} "$INSTDIR\installed.marker"
 ${AndIfNot} ${Silent}
  StrCpy $ReopenHost 1
 ${EndIf}
FunctionEnd
Function SkipWelcomeForUpdate
 ${If} $UpdateMode == 1
  Abort
 ${EndIf}
FunctionEnd
Function UpdateProgressShown
 ${If} $UpdateMode == 1
  !insertmacro MUI_HEADER_TEXT "Updating Remmie Host" "Your settings will be preserved. The app will reopen when installation succeeds."
 ${EndIf}
FunctionEnd
Function OptionsPage
 ${If} $UpdateMode == 1
  Abort
 ${EndIf}
 nsDialogs::Create 1018
 Pop $0
 ${NSD_CreateLabel} 0 0 100% 32u "Installed location: $INSTDIR$\r$\nWindows administrator approval is required for the desktop services and address-scoped firewall rules."
 Pop $0
 ${NSD_CreateCheckbox} 0 43u 100% 12u "Create a desktop shortcut"
 Pop $DesktopBox
 ${NSD_Check} $DesktopBox
 ${NSD_CreateCheckbox} 0 66u 100% 12u "Start the controller with Windows (sharing still requires Start)"
 Pop $BootBox
 ReadRegDWORD $0 HKLM "SYSTEM\CurrentControlSet\Services\RemmieDesktopBroker" "Start"
 ${If} $0 == 3
  ${NSD_Uncheck} $BootBox
 ${Else}
  ${NSD_Check} $BootBox
 ${EndIf}
 ${NSD_CreateLabel} 0 94u 100% 58u "Setup installs a LocalSystem desktop broker and a separate non-admin sign-in transport. It permits installed Caddy/local relay on TCP 443 and installed Python on UDP 1024-65535, limited to this PC's active IPv4 address.$\r$\n$\r$\nNo saved server or password configuration is bundled."
 Pop $0
 nsDialogs::Show
FunctionEnd
Function OptionsLeave
 ${NSD_GetState} $DesktopBox $DesktopValue
 ${NSD_GetState} $BootBox $0
 ${If} $0 == ${BST_CHECKED}
  StrCpy $BootValue "Enabled"
 ${Else}
  StrCpy $BootValue "Disabled"
 ${EndIf}
FunctionEnd
Section "Remmie Host"
 SetDetailsPrint textonly
 DetailPrint "Extracting the bundled runtime..."
 InitPluginsDir
 SetOutPath "$PLUGINSDIR\payload"
 File /r "${PAYLOAD}\*.*"
 WriteUninstaller "$PLUGINSDIR\payload\Uninstall.exe"
 StrCpy $Command '"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\payload\installer\Manage-Install.ps1" -Action Install -Bundle "$PLUGINSDIR\payload" -Boot $BootValue -ResultFile "$APPDATA\RemmieHost\setup-result.local.json"'
 ${If} $DesktopValue == ${BST_CHECKED}
  StrCpy $Command '$Command -DesktopShortcut'
 ${EndIf}
 SetDetailsPrint both
 DetailPrint "Verifying and installing Remmie Host..."
 ; Extraction has measurable progress; the transactional Windows work does not
 ; have a truthful percentage. Keep an animated busy bar and live stage details.
 ${IfNot} ${Silent}
  ${NSD_AddStyle} $mui.InstFilesPage.ProgressBar 0x8
  SendMessage $mui.InstFilesPage.ProgressBar ${PBM_SETMARQUEE} 1 40
  SetDetailsView show
 ${EndIf}
 nsExec::ExecToLog /TIMEOUT=300000 $Command
 Pop $Result
 ${IfNot} ${Silent}
  SendMessage $mui.InstFilesPage.ProgressBar ${PBM_SETMARQUEE} 0 0
  ${NSD_RemoveStyle} $mui.InstFilesPage.ProgressBar 0x8
 ${EndIf}
 ${If} $Result != 0
  MessageBox MB_ICONSTOP "Setup could not complete. See Details for the error and any recovery result before retrying." /SD IDOK
  SetErrorLevel 1
  Abort
 ${EndIf}
 ${If} $ReopenHost == 1
  DetailPrint "Installation succeeded. Reopening Remmie Host..."
  StrCpy $Command '"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\installer\Reopen-UpdatedHost.ps1"'
  nsExec::ExecToLog /TIMEOUT=60000 $Command
  Pop $Result
  ${If} $Result == 0
   StrCpy $FinishText "Update complete. Remmie Host has reopened.$\r$\n$\r$\nYour saved settings and previous sharing choice were preserved. You can close this Setup window."
  ${Else}
   StrCpy $FinishText "The update is installed, but Remmie Host could not reopen automatically.$\r$\n$\r$\nOpen Remmie Host from the Start menu or desktop. The installation details above and the local update-reopen receipt contain more information."
  ${EndIf}
 ${EndIf}
SectionEnd
Function un.onInit
 SetRegView 64
 SetShellVarContext all
 StrCpy $INSTDIR "$PROGRAMFILES64\RemmieHost"
 StrCpy $RemoveStateValue ${BST_UNCHECKED}
 ${GetParameters} $0
 ${GetOptions} $0 "/REMOVESTATE=" $1
 ${If} $1 == 1
  StrCpy $RemoveStateValue ${BST_CHECKED}
 ${EndIf}
FunctionEnd
Function un.OptionsPage
 nsDialogs::Create 1018
 Pop $0
 ${NSD_CreateLabel} 0 0 100% 50u "This stops sharing and removes Remmie Host, its services, firewall rules, shortcuts and installer-owned previous versions.$\r$\n$\r$\nYour settings and certificates are kept unless you select the option below."
 Pop $0
 ${NSD_CreateCheckbox} 0 65u 100% 26u "Also delete local settings, passwords, certificates and logs"
 Pop $RemoveStateBox
 ${NSD_SetState} $RemoveStateBox $RemoveStateValue
 ${NSD_CreateLabel} 0 105u 100% 30u "Uploaded files outside Remmie's state directory are not removed."
 Pop $0
 nsDialogs::Show
FunctionEnd
Function un.OptionsLeave
 ${NSD_GetState} $RemoveStateBox $RemoveStateValue
FunctionEnd
Section "Uninstall"
 StrCpy $Command '"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\installer\Manage-Install.ps1" -Action Uninstall'
 ${If} $RemoveStateValue == ${BST_CHECKED}
  StrCpy $Command '$Command -RemoveLocalSettings'
 ${EndIf}
 nsExec::ExecToLog /TIMEOUT=240000 $Command
 Pop $Result
 ${If} $Result != 0
  MessageBox MB_ICONSTOP "Removal did not complete. See Details; local settings have not been intentionally discarded unless you selected that option." /SD IDOK
  SetErrorLevel 1
  Abort
 ${EndIf}
SectionEnd
