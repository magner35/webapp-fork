param(
  [Parameter(Mandatory=$true)][string]$Serial,
  [string]$Templates = "ske01",
  [switch]$DryRun
)
if ($env:ZK_HOME) { $lblDir = Join-Path $env:ZK_HOME "labels" } else { $lblDir = "C:\Users\user\.zcode\labels" }