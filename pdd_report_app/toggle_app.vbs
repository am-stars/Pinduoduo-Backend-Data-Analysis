' PDD Report Toggle - Desktop Launcher
' Double-click to start/stop the app. Shows popup feedback.
Option Explicit

Dim WshShell, FSO, appDir, dataDir, strPort, strHost, strURL
Dim netstatCmd, netstatExec, netstatOut, running, pid, line, lines, parts
Dim startCmd, envVal

Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")

appDir = FSO.GetParentFolderName(WScript.ScriptFullName)
dataDir = appDir & "\data"
strHost = "127.0.0.1"
strPort = "8766"
strURL = "http://" & strHost & ":" & strPort

' Ensure data dir exists
If Not FSO.FolderExists(dataDir) Then
    FSO.CreateFolder dataDir
End If

' --- Check if port is already listening ---
netstatCmd = "%comspec% /c netstat -ano | findstr " & strHost & ":" & strPort
Set netstatExec = WshShell.Exec(netstatCmd)
netstatOut = netstatExec.StdOut.ReadAll()
running = (Len(Trim(netstatOut)) > 0)

If running Then
    ' === STOP: kill the process listening on this port ===
    pid = ""
    lines = Split(netstatOut, vbCrLf)
    For Each line In lines
        line = Trim(line)
        If Len(line) > 0 Then
            parts = Split(line)
            pid = parts(UBound(parts))
            Exit For
        End If
    Next

    If Len(pid) > 0 And IsNumeric(pid) Then
        WshShell.Run "%comspec% /c taskkill /F /PID " & pid, 0, True
        WScript.Sleep 600
    End If

    ' Clean up PID file
    On Error Resume Next
    FSO.DeleteFile dataDir & "\app.pid", True
    On Error Goto 0

    ' Verify port is free
    Set netstatExec = WshShell.Exec(netstatCmd)
    netstatOut = netstatExec.StdOut.ReadAll()
    If Len(Trim(netstatOut)) = 0 Then
        MsgBox "App Stopped", 64, "PDD Report"
    Else
        MsgBox "App may still be running." & vbCrLf & "Check: " & strURL, 48, "PDD Report"
    End If

Else
    ' === START: use WshShell.Run (NOT Exec) so process survives VBS exit ===
    envVal = FSO.GetParentFolderName(appDir)

    ' Use start /B to detach python from cmd.exe, so cmd can exit
    startCmd = "%comspec% /c cd /d """ & appDir & """ && set PDD_REPORT_ROOT=" & _
               envVal & " && start ""PDD-Report"" /B python -m uvicorn app.main:app --host " & _
               strHost & " --port " & strPort

    ' Run (window style 6=minimized, False=don't wait). Process runs independently.
    WshShell.Run startCmd, 6, False

    ' Wait for server to start, then open browser
    WScript.Sleep 4000
    WshShell.Run strURL

    MsgBox "App Started" & vbCrLf & vbCrLf & strURL, 64, "PDD Report"
End If
