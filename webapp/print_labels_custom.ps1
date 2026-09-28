if ($env:ZK_HOME) { $lblDir = Join-Path $env:ZK_HOME "labels" } else { $lblDir = "C:\Users\user\.zcode\labels" }
param(
  [Parameter(Mandatory=$true)][string]$Serial,
  [string]$Templates = "ske01",
  [switch]$DryRun
)
# Prints labels with an arbitrary serial number (no SQL lookup, no PIP filter).
# Chain print: bpoAutoCut + bpoChainPrint, final cut = double power press.

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$labelsDir = $lblDir

$SKE = -join ([char]0x0421,[char]0x041a,[char]0x042d)
$DIE = -join ([char]0x0414,[char]0x0418,[char]0x042d)
$tplMap = @{
  "ske01" = @{ file = Join-Path $labelsDir ($SKE + "-01.lbx");  field = "Text5Num"; title = $SKE + "-01" }
  "die"   = @{ file = Join-Path $labelsDir ($DIE + "-" + [char]0x041c + "18.lbx"); field = "Text7"; title = $DIE + "-M18" }
}

$serial = $Serial.Trim()
if ($serial -ne "" -and $serial -match '^\d+$' -and $serial.Length -lt 6) { $serial = $serial.PadLeft(6, "0") }
if ($serial -eq "") { Write-Output "ERROR: serial is required"; exit 1 }
Write-Output "CUSTOM SERIAL: $serial"

$tplKeys = @($Templates -split '[|,;]\s*' | Where-Object { $_ -ne "" -and $tplMap.ContainsKey($_) })
foreach ($key in $tplKeys) {
  $tpl = $tplMap[$key]
  if (-not (Test-Path -LiteralPath $tpl.file)) { Write-Output "WARN: template not found: $($tpl.file)"; continue }
  Write-Output "TEMPLATE: $($tpl.title) -> field $($tpl.field)"
  if ($DryRun) { continue }

  $doc = New-Object -ComObject bpac.Document
  try {
    if (-not $doc.Open($tpl.file)) { Write-Output "ERROR: cannot open template"; exit 1 }
    [void]$doc.StartPrint("", 0x401)
    $obj = $doc.GetObject($tpl.field)
    if (-not $obj) { Write-Output "ERROR: object not found"; [void]$doc.EndPrint(); [void]$doc.Close(); exit 1 }
    $obj.Text = $serial
    [void]$doc.PrintOut(1, 0)
    Write-Output "  printed: $serial"
    [void]$doc.EndPrint()
    [void]$doc.Close()
    Write-Output "OK: $($tpl.title) done"
  }
  catch {
    Write-Output ("ERROR: " + $_.Exception.Message)
    try { [void]$doc.Close() } catch {}
    exit 1
  }
  finally {
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
  }
}
if ($DryRun) { Write-Output "DryRun: nothing printed" } else { Write-Output "DONE. Final cut: double-press power." }
