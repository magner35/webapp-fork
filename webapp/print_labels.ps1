param(
  [Parameter(Mandatory=$true)][int]$TaskId,
  [string]$Templates = "ske01",
  [switch]$DryRun
)
# Chain-prints labels on the Brother P-touch: serial numbers from PIP positions of the task,
# one label per serial per selected template, single b-PAC session per template so the final
# cut happens only after the last label. ASCII-safe script.

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$labelsDir = if ($env:ZK_HOME) { Join-Path $env:ZK_HOME "labels" } else { "C:\Users\user\.zcode\labels" }

# template keys -> lbx file (Cyrillic names via char codes) + text object holding the number
$SKE = -join ([char]0x0421,[char]0x041a,[char]0x042d)
$DIE = -join ([char]0x0414,[char]0x0418,[char]0x042d)
$tplMap = @{
  "ske01" = @{ file = Join-Path $labelsDir ($SKE + "-01.lbx");  field = "Text5Num"; title = $SKE + "-01" }
  "die"   = @{ file = Join-Path $labelsDir ($DIE + "-" + [char]0x041c + "18.lbx"); field = "Text7"; title = $DIE + "-M18" }
}

# --- serials from PIP positions ---
# SQL creds come from the environment (set by server.py); no secrets in the repo
$sqlPwd = $env:SQL_PASSWORD
if (-not $sqlPwd) { Write-Output "ERROR: SQL_PASSWORD env var is not set (run via server.py)"; exit 1 }
$connStr = "Server=192.168.100.212;Database=spwr_factory;User ID=sa;Password=$sqlPwd;TrustServerCertificate=True;Connection Timeout=15"
$conn = New-Object System.Data.SqlClient.SqlConnection $connStr
$conn.Open()
$cmd = $conn.CreateCommand()
$cmd.CommandText = "SELECT ConfigID FROM qdfConfigEquipment WHERE ID = @id"
[void]$cmd.Parameters.Add("@id", [System.Data.SqlDbType]::Int)
$cmd.Parameters["@id"].Value = $TaskId
$cfg = [string]$cmd.ExecuteScalar()
if ($cfg -eq "") { $conn.Close(); Write-Output "ERROR: no task with ID $TaskId"; exit 1 }

$cmd2 = $conn.CreateCommand()
$cmd2.CommandText = "SELECT ProduktNameCalc, SerialNamberCalc, PIPSerN FROM qdfProduktConfigTable WHERE ProduktConfigID = @cfg ORDER BY ID"
[void]$cmd2.Parameters.Add("@cfg", [System.Data.SqlDbType]::Int)
$cmd2.Parameters["@cfg"].Value = [int]$cfg
$rdr = $cmd2.ExecuteReader()
$kt = New-Object System.Data.DataTable
$kt.Load($rdr)
$conn.Close()

$patPIP = '\u041f\u0435\u0440\u0432\u0438\u0447\u043d\u044b\u0439 \u0438\u0437\u043c\u0435\u0440\u0438\u0442\u0435\u043b\u044c\u043d\u044b\u0439 \u043f\u0440\u0435\u043e\u0431\u0440\u0430\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u044c'
$serials = @()
foreach ($r in $kt.Rows) {
  $n = ([string]$r[0]).Trim()
  if ($n -notmatch $patPIP) { continue }
  $ser = ([string]$r[1]).Trim()
  if ($ser -eq "") { $ser = ([string]$r[2]).Trim() }
  if ($ser -ne "" -and $ser -match '^\d+$' -and $ser.Length -lt 6) { $ser = $ser.PadLeft(6, "0") }
  if ($ser -ne "") { $serials += $ser }
}
$serials = @(($serials | Where-Object { $_ -match '^\d+$' } | Sort-Object)) + @(($serials | Where-Object { $_ -notmatch '^\d+$' } | Sort-Object))

if ($serials.Count -eq 0) { Write-Output "ERROR: zadanie $cfg has no PIP serial numbers - nothing to print"; exit 1 }
Write-Output "TASK: ID $TaskId -> zadanie $cfg"
Write-Output ("SERIALS (" + $serials.Count + "): " + ($serials -join ", "))

$tplKeys = @($Templates -split '[|,;]\s*' | Where-Object { $_ -ne "" -and $tplMap.ContainsKey($_) })
foreach ($key in $tplKeys) {
  $tpl = $tplMap[$key]
  if (-not (Test-Path -LiteralPath $tpl.file)) { Write-Output "WARN: template not found: $($tpl.file)"; continue }
  Write-Output "TEMPLATE: $($tpl.title) -> field $($tpl.field), $($serials.Count) label(s)"
  if ($DryRun) { continue }

  $doc = New-Object -ComObject bpac.Document
  try {
    if (-not $doc.Open($tpl.file)) { Write-Output "ERROR: cannot open template $($tpl.file)"; exit 1 }
    # bpoAutoCut(0x1) + bpoChainPrint(0x400): auto cut between labels, but no trailing
    # blank feed after the last one - the final cut is done manually (double power press)
    [void]$doc.StartPrint("", 0x401)
    foreach ($ser in $serials) {
      $obj = $doc.GetObject($tpl.field)
      if (-not $obj) { Write-Output "ERROR: object $($tpl.field) not found"; [void]$doc.EndPrint(); $doc.Close(); exit 1 }
      $obj.Text = $ser
      [void]$doc.PrintOut(1, 0)
      Write-Output "  printed: $ser"
    }
    [void]$doc.EndPrint()
    [void]$doc.Close()
    Write-Output "OK: $($tpl.title) done ($($serials.Count) labels, chain)"
  }
  catch {
    Write-Output ("ERROR: " + $_.Exception.Message)
    try { $doc.Close() } catch {}
    exit 1
  }
  finally {
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
  }
}
if ($DryRun) { Write-Output "DryRun: nothing printed" } else { Write-Output "DONE. Final cut: double-press the power button on the printer." }
