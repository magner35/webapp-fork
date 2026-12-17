' Hidden start of the webapp server: no window at all, output -> %TEMP%\webapp_fork.log
' Called from run.cmd (inherits its env vars: ZK_HOME, LO_HOME, SEVENZIP).
' Works standalone too: server folder = folder of this script.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
sh.CurrentDirectory = fso.GetParentFolderName(WScript.ScriptFullName)
cmd = "cmd /c python -m uvicorn server:app --host 127.0.0.1 --port 8088" & _
      " >> ""%TEMP%\webapp_fork.log"" 2>&1"
sh.Run cmd, 0, False
