Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
q = Chr(34)
baseDir = fso.GetParentFolderName(WScript.ScriptFullName)
pywPath = baseDir & "\.venv\Scripts\pythonw.exe"
depsFlag = baseDir & "\.venv\.deps_ready_v6"

If Not fso.FileExists(pywPath) Or Not fso.FileExists(depsFlag) Then
    MsgBox "Run Rift_Desktop.bat once first to install dependencies.", 48, "Rift v6"
    WScript.Quit
End If

sh.CurrentDirectory = baseDir
sh.Run q & pywPath & q & " " & q & baseDir & "\rift_desktop.py" & q, 0, False
