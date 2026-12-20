Option Explicit

Dim shell, files, folder, root, desktop, shortcut, command, icon
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
folder = files.GetParentFolderName(WScript.ScriptFullName)
root = files.GetParentFolderName(folder)
command = files.BuildPath(root, "runtime\pythonw.exe")
icon = files.BuildPath(folder, "FamilyTree.ico")
If Not files.FileExists(icon) Then icon = files.BuildPath(root, "ClearRef.ico")

If Not files.FileExists(command) Then
    MsgBox "Put the FamilyTree folder inside the ClearRef folder first.", 16, "Family Tree"
    WScript.Quit 1
End If

desktop = shell.SpecialFolders("Desktop")
Set shortcut = shell.CreateShortcut(files.BuildPath(desktop, "Family Tree.lnk"))
shortcut.TargetPath = command
shortcut.Arguments = Chr(34) & files.BuildPath(folder, "server.py") & Chr(34)
shortcut.WorkingDirectory = folder
shortcut.IconLocation = icon & ",0"
shortcut.Description = "Family Tree"
shortcut.WindowStyle = 1
shortcut.Save
MsgBox "Family Tree shortcut created on your desktop.", 64, "Family Tree"
