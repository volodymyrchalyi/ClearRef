Option Explicit

Dim shell, files, folder, desktop, shortcut, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
command = files.BuildPath(folder, "runtime\pythonw.exe")

If Not files.FileExists(command) Or _
   Not files.FileExists(files.BuildPath(folder, "ClearRef.ico")) Or _
   Not files.FileExists(files.BuildPath(folder, "app\bootstrap.py")) Then
    MsgBox "Extract the complete archive before creating the shortcut.", 16, "ClearRef"
    WScript.Quit 1
End If

desktop = shell.SpecialFolders("Desktop")
Set shortcut = shell.CreateShortcut(files.BuildPath(desktop, "ClearRef.lnk"))
shortcut.TargetPath = command
shortcut.Arguments = Chr(34) & files.BuildPath(folder, "app\bootstrap.py") & Chr(34)
shortcut.WorkingDirectory = folder
shortcut.IconLocation = files.BuildPath(folder, "ClearRef.ico") & ",0"
shortcut.Description = "ClearRef"
shortcut.WindowStyle = 1
shortcut.Save
MsgBox "ClearRef shortcut created on your desktop.", 64, "ClearRef"
