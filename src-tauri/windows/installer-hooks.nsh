; What Neyvia adds to Tauri's Windows uninstaller (bundle.windows.nsis.installerHooks in tauri.conf.json).
; The work is done by the program itself, in src-tauri/src/service_stop.rs.

; What the program could not or did not delete: 1 some data, 2 the person's own work (3 is both).
Var NeyviaStays

; Before the first file is removed. Neyvia's service goes on when the window closes, so it is stopped here.
!macro NSIS_HOOK_PREUNINSTALL
  ${If} $UpdateMode <> 1
    ; The window goes first, because an open one would start the service again. The person can still cancel here.
    !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${PRODUCTNAME}"

    StrCpy $NeyviaStays 0
    ClearErrors
    ${If} $DeleteAppDataCheckboxState = 1
      ExecWait '"$INSTDIR\${MAINBINARYNAME}.exe" --neyvia-uninstall --delete-data' $NeyviaStays
      ${If} ${Errors}
        StrCpy $NeyviaStays 1
      ${EndIf}
    ${Else}
      ExecWait '"$INSTDIR\${MAINBINARYNAME}.exe" --neyvia-uninstall' $NeyviaStays
      DetailPrint "Your chats and settings stay on this PC, in $INSTDIR\backend, $LOCALAPPDATA\Neyvia and $PROFILE\.neyvia."
    ${EndIf}
    ClearErrors
  ${EndIf}
!macroend

; After everything is removed: say what is still there when the person asked to delete the data.
!macro NSIS_HOOK_POSTUNINSTALL
  ${If} $UpdateMode <> 1
  ${AndIf} $DeleteAppDataCheckboxState = 1
    RMDir "$LOCALAPPDATA\Neyvia\workspace"
    RMDir "$LOCALAPPDATA\Neyvia"
    ${If} $PassiveMode <> 1
      IntOp $0 $NeyviaStays & 1
      ${If} $0 <> 0
        MessageBox MB_OK|MB_ICONEXCLAMATION "Some of Neyvia's data could not be deleted, because a program may still be using it. Restart the PC, then look in these folders and delete what you no longer need:$\r$\n$\r$\n$INSTDIR\backend$\r$\n$LOCALAPPDATA\Neyvia$\r$\n$PROFILE\.neyvia" /SD IDOK
      ${EndIf}
      IntOp $0 $NeyviaStays & 2
      ${If} $0 <> 0
        MessageBox MB_OK|MB_ICONINFORMATION "What you made with Neyvia was not deleted. It is in these folders, under apps, projects or .neyvia\chats:$\r$\n$\r$\n$INSTDIR\backend$\r$\n$LOCALAPPDATA\Neyvia" /SD IDOK
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend
