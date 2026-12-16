; The SolidSeas submenu of File Explorer's right-click menu, included by SolidSeas.iss.
;
; Written by scripts\write-context-menu.py from src\solidseas_app\viewer\contextmenu.py,
; which decides the entries of each file type from what the viewer's commands accept. Do
; not edit it by hand: tests\test_installer.py checks that it is what the code writes.
;
; Every key is under HKA: HKCU\Software\Classes for an install for the current user, the
; machine's Software\Classes for one for all users. For each group of file types with the
; same entries, a key of entries, {#MenuKey}.<group>\shell\<entry>, holds each entry's
; text and its command; each file type's
; SystemFileAssociations\<.ext>\shell\{#MenuVerb} is the submenu, which names that key in
; ExtendedSubCommandsKey. No ProgID, default verb, OpenWithProgids entry or association is
; touched, so a double-click opens the file as it did before.
;
; With the contextmenu task (on unless left out, /MERGETASKS="!contextmenu"), the keys are
; written and the uninstaller removes them (uninsdeletekey), and the two keys above each
; submenu when nothing else is left in them (uninsdeletekeyifempty). Without it, the keys an
; earlier install wrote are removed.

[Registry]
; The keys of entries, one for each group of file types.
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly"; ValueType: none; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\10open"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Open"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\10open"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\10open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --open ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\20print"; ValueType: string; ValueName: "MUIVerb"; ValueData: "3D Print"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\20print"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\20print\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --print ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\30step"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Export STEP..."; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\30step"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\30step\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --export-to-step ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\40stl"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Export STL..."; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\40stl"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\40stl\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --export-to-stl ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\50drawing"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Make Drawing"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\50drawing"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\50drawing\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --make-drawing ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\60bom"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Copy BOM"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\60bom"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly\shell\60bom\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --copy-bom ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part"; ValueType: none; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\10open"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Open"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\10open"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\10open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --open ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\20print"; ValueType: string; ValueName: "MUIVerb"; ValueData: "3D Print"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\20print"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\20print\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --print ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\30step"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Export STEP..."; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\30step"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\30step\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --export-to-step ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\40stl"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Export STL..."; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\40stl"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\40stl\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --export-to-stl ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\50drawing"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Make Drawing"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\50drawing"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part\shell\50drawing\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --make-drawing ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model"; ValueType: none; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\10open"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Open"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\10open"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\10open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --open ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\20print"; ValueType: string; ValueName: "MUIVerb"; ValueData: "3D Print"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\20print"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\20print\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --print ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\40stl"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Export STL..."; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\40stl"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\40stl\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --export-to-stl ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\50drawing"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Make Drawing"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\50drawing"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model\shell\50drawing\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --make-drawing ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape"; ValueType: none; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\10open"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Open"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\10open"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\10open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --open ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\20print"; ValueType: string; ValueName: "MUIVerb"; ValueData: "3D Print"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\20print"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\20print\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --print ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\40stl"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Export STL..."; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\40stl"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape\shell\40stl\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --export-to-stl ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Document"; ValueType: none; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Document\shell\10open"; ValueType: string; ValueName: "MUIVerb"; ValueData: "Open"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Document\shell\10open"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Document\shell\10open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" --open ""%1"""; Flags: uninsdeletekey; Tasks: contextmenu
; The submenu of each file type.
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Assembly"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Part"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Model"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Model"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Model"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Model"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Model"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Shape"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Shape"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Document"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
#ifndef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Document"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
#endif
#ifndef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Document"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
#endif
#ifndef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep\shell"; ValueType: none; Flags: uninsdeletekeyifempty; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep\shell\{#MenuVerb}"; ValueType: string; ValueName: "MUIVerb"; ValueData: "{#MenuName}"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep\shell\{#MenuVerb}"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#AppExe},0"; Flags: uninsdeletekey; Tasks: contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep\shell\{#MenuVerb}"; ValueType: string; ValueName: "ExtendedSubCommandsKey"; ValueData: "{#MenuKey}.Document"; Flags: uninsdeletekey; Tasks: contextmenu
#ifdef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep\shell\{#MenuVerb}"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Single"; Flags: uninsdeletekey; Tasks: contextmenu
#endif
#endif
; Without the task, the keys an earlier install wrote are removed.
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Assembly"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Part"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Model"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Shape"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\{#MenuKey}.Document"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldasm\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sldprt\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stl\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.3mf\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.obj\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ply\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.off\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.gltf\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.glb\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.amf\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_t\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.x_b\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_txt\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.xmt_bin\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.step\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.stp\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.p21\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_prt\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_smp\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.ad_asm\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.sab\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.slddrw\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
#ifndef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.igs\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
#endif
#ifndef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.iges\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
#endif
#ifndef Lite
Root: HKA; Subkey: "Software\Classes\SystemFileAssociations\.brep\shell\{#MenuVerb}"; ValueType: none; Flags: deletekey; Tasks: not contextmenu
#endif
