# -*- coding: ascii -*-
# Dumps the FirmwareStream byte[] from a replicator exe to a file.
param(
  [Parameter(Mandatory=$true)][string]$ExePath,
  [Parameter(Mandatory=$true)][string]$OutPath
)
$ErrorActionPreference = "Stop"
$bytes = [IO.File]::ReadAllBytes($ExePath)
$asm = [Reflection.Assembly]::Load($bytes)
$stream = $asm.GetManifestResourceStream('Windows.ReplicationUtility.external.resources')
if (-not $stream) { throw "no managed resource stream" }
$reader = New-Object System.Resources.ResourceReader($stream)
$en = $reader.GetEnumerator()
while ($en.MoveNext()) {
  if ($en.Key -eq 'FirmwareStream') {
    [IO.File]::WriteAllBytes($OutPath, [byte[]]$en.Value)
    $reader.Close()
    Write-Output ('FW ' + $en.Value.Length)
    exit 0
  }
}
$reader.Close()
throw 'FirmwareStream not found'
