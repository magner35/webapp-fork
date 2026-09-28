# Query actual tape width from printer via b-PAC (forces driver communication)
# then re-read cached value. ASCII-safe.

$PrinterName = 'Brother PT-P710BT'
$TapeWidths = 3.5, 6, 9, 12, 18, 24, 36

function Convert-InchToMm([double]$inch) {
    $mm = $inch * 25.4
    $best = $TapeWidths | Sort-Object { [Math]::Abs($_ - $mm) } | Select-Object -First 1
    if ([Math]::Abs($best - $mm) -lt 0.6) { return $best } else { return [Math]::Round($mm, 1) }
}

# read cached value BEFORE
$before = ""
try {
    $ds0 = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers\$PrinterName\DsDriver" -ErrorAction Stop
    if ($ds0.printMediaReady) { $before = $ds0.printMediaReady[0].Trim('"') }
} catch {}

# force driver communication via b-PAC: open printer, start/end print (no actual print), close
try {
    $doc = New-Object -ComObject bpac.Document
    # open a minimal template to connect to the printer
    $tpl = "C:\Users\user\.zcode\labels\tape-probe.lbx"
    if (-not (Test-Path $tpl)) {
        $src = Get-ChildItem (Join-Path ((if ($env:ZK_HOME) { $env:ZK_HOME } else { "C:\Users\user\.zcode" })) "labels") -Filter "*.lbx" | Select-Object -First 1
        if ($src) { Copy-Item $src.FullName $tpl -Force -ErrorAction SilentlyContinue }
    }
    if (Test-Path $tpl) {
        $null = $doc.Open($tpl)
        $null = $doc.SetPrinter($PrinterName, 0)
        # GetMediaName may return actual tape width after printer communication
        $mediaName = ""
        try { $mediaName = $doc.GetMediaName() } catch {}
        $doc.Close()
        if ($mediaName) {
            Write-Output "MEDIA $mediaName"
            exit 0
        }
    }
} catch {}

# re-read cached value AFTER b-PAC communication
$after = ""
try {
    $ds1 = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers\$PrinterName\DsDriver" -ErrorAction Stop
    if ($ds1.printMediaReady) { $after = $ds1.printMediaReady[0].Trim('"') }
} catch {}

if ($after -and $after -ne $before) {
    # cache updated by b-PAC communication
    $mm = Convert-InchToMm ([double]$after)
    Write-Output "OK $mm"
} elseif ($after -eq $before -and $before) {
    # cache didn't change, return cached value
    $mm = Convert-InchToMm ([double]$after)
    Write-Output "CACHED $mm"
} else {
    Write-Output "UNKNOWN"
}
