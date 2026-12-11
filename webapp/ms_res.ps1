# -*- coding: ascii -*-
# ms_res.ps1 - build a new managed-resources blob for a PR200 replicator exe.
# Takes resources from the donor exe (native 24V master), replaces one entry
# (FramesStream) with the value from the base exe (our patched frames).
# Writes ONLY the new blob bytes to OutBlob.
param(
  [Parameter(Mandatory=$true)][string]$BaseExe,
  [Parameter(Mandatory=$true)][string]$DonorExe,
  [string]$KeepEntry = "FramesStream",
  [Parameter(Mandatory=$true)][string]$OutBlob
)
$ErrorActionPreference = "Stop"

function LoadEntries([string]$path) {
  $bytes = [IO.File]::ReadAllBytes($path)
  $asm = [Reflection.Assembly]::Load($bytes)
  $stream = $asm.GetManifestResourceStream('Windows.ReplicationUtility.external.resources')
  if (-not $stream) { throw "no managed resource stream in $path" }
  $reader = New-Object System.Resources.ResourceReader($stream)
  $dict = @{}
  $en = $reader.GetEnumerator()
  while ($en.MoveNext()) { $dict[[string]$en.Key] = $en.Value }
  $reader.Close()
  return $dict
}

$base = LoadEntries $BaseExe
$donor = LoadEntries $DonorExe

$ms = New-Object IO.MemoryStream
$writer = New-Object System.Resources.ResourceWriter($ms)
foreach ($k in $donor.Keys) {
  if ($k -eq $KeepEntry) {
    if (-not $base.ContainsKey($k)) { throw "keep entry $k missing in base" }
    $writer.AddResource($k, $base[$k])
  } else {
    $writer.AddResource($k, $donor[$k])
  }
}
# entries present only in base (defensive; normally none)
foreach ($k in $base.Keys) {
  if (-not $donor.ContainsKey($k)) { $writer.AddResource($k, $base[$k]) }
}
$writer.Generate()
$writer.Close()
[IO.File]::WriteAllBytes($OutBlob, $ms.ToArray())
Write-Output ("BLOB " + $ms.Length)
