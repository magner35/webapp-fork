# printer-status.ps1 - статус принтера Brother P-touch: USB/питание, готовность, кассета
# USB и питание: live (PnP-устройство Brother VID_04F9 исчезает при выключении).
# Кассета: printMediaReady из данных драйвера (обновляется при обмене с принтером, напр. при печати).
param(
    [int]$Interval = 30,   # период опроса в режиме -Watch (сек)
    [switch]$Watch         # непрерывный мониторинг
)

$PrinterName = 'Brother PT-P710BT'
# стандартные ширины ленты P-touch, мм
$TapeWidths = 3.5, 6, 9, 12, 18, 24, 36

function Convert-InchToMm([double]$inch) {
    $mm = $inch * 25.4
    $best = $TapeWidths | Sort-Object { [Math]::Abs($_ - $mm) } | Select-Object -First 1
    if ([Math]::Abs($best - $mm) -lt 0.6) { return $best } else { return [Math]::Round($mm, 1) }
}

function Get-PTStatus {
    $lines = @()
    $lines += ("Принтер:    {0}" -f $PrinterName)

    # 1. USB-устройство Brother: наличие = подключён + питание есть
    $dev = Get-PnpDevice -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -match 'VID_04F9' -and $_.Class -eq 'USB' }
    if ($dev) {
        $ok = if ($dev.Present) { $dev.Present } else { ($dev.Status -eq 'OK') }
        if ($ok) {
            $lines += ("USB:        подключён, питание есть ({0})" -f (($dev | Select-Object -First 1).FriendlyName))
        } else {
            $lines += ("USB:        устройство в ошибке: {0}" -f (($dev | Select-Object -First 1).Status))
        }
    } else {
        $lines += "USB:        НЕ ПОДКЛЮЧЁН или питание выключено"
    }

    # 2. Готовность очереди печати
    $prn = Get-CimInstance Win32_Printer -Filter "Name='$PrinterName'" -ErrorAction SilentlyContinue
    if ($prn) {
        $st = switch ($prn.PrinterStatus) {
            3 {'готов (Idle)'}; 4 {'печатает'}; 5 {'прогрев'}; 7 {'офлайн'}
            default {"код $($_)"}
        }
        $err = switch ($prn.DetectedErrorState) {
            0 {'нет'}; 1 {'другое'}; 2 {'мало ленты'}; 3 {'нет ленты'}; 4 {'крышка открыта'}; 5 {'нет ленты'}; 6 {'ошибка'}
            default {"код $($_)"}
        }
        $lines += ("Очередь:    {0}, ошибки: {1}" -f $st, $err)
        if ($prn.WorkOffline) { $lines += "           WorkOffline = ИСТИНА (сняте галочку 'Работать автономно')" }
    } else {
        $lines += "Очередь:    принтер не найден в Windows"
    }

    # 3. Кассета из данных драйвера
    try {
        $ds = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Print\Printers\Brother PT-P710BT\DsDriver' -ErrorAction Stop
        if ($ds.printMediaReady) {
            $mm = Convert-InchToMm ([double]$ds.printMediaReady[0].Trim('"'))
            $lines += ("Кассета:    {0} мм (по данным драйвера)" -f $mm)
        } else { $lines += "Кассета:    неизвестно" }
    } catch { $lines += "Кассета:    неизвестно" }

    return $lines
}

if ($Watch) {
    Write-Output ("Мониторинг каждые {0} сек, Ctrl+C для остановки..." -f $Interval)
    while ($true) {
        Write-Output ('--- ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
        Get-PTStatus
        Start-Sleep -Seconds $Interval
    }
} else {
    Get-PTStatus
}
