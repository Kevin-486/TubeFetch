Option Explicit

' Starts TubeFetch without a console window. Everything is resolved relative
' to this script so the folder can be moved as a whole.
Dim fso, shell, base, pyw, app, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

base = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = base & "\runtime\python\pythonw.exe"
app = base & "\app.py"

If Not fso.FileExists(app) Then
    MsgBox "app.py was not found next to this launcher." & vbCrLf & _
           "Please keep the TubeFetch folder intact.", 16, "TubeFetch"
    WScript.Quit 1
End If

If Not fso.FileExists(pyw) Then
    MsgBox "The bundled Python runtime is missing:" & vbCrLf & pyw & vbCrLf & vbCrLf & _
           "Please extract or copy the complete TubeFetch folder.", 16, "TubeFetch"
    WScript.Quit 1
End If

shell.CurrentDirectory = base
cmd = """" & pyw & """ """ & app & """"
On Error Resume Next
shell.Run cmd, 1, False
If Err.Number <> 0 Then
    MsgBox "TubeFetch could not be started:" & vbCrLf & Err.Description, 16, "TubeFetch"
    WScript.Quit 1
End If
