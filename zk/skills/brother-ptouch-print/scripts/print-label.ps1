# print-label.ps1 - печать .lbx шаблонов Brother P-touch через b-PAC, без P-touch Editor
# Требует Brother b-PAC3 SDK (COM bpac.Document), 64-битный PowerShell.
# Файл должен быть в UTF-8 с BOM (кириллица в путях и текстах).
param(
    [Parameter(Mandatory = $true)][string]$Template,   # путь к .lbx
    [string]$Printer = '',                             # пусто = принтер из шаблона
    [int]$Copies = 1,
    [string[]]$Set = @(),                              # 'ИмяОбъекта=новый текст' (можно несколько)
    [switch]$ListObjects                               # показать листы/объекты, не печатая
)

$ErrorActionPreference = 'Stop'

if (-not (Test-Path -LiteralPath $Template)) { throw "Шаблон не найден: $Template" }
$Template = (Resolve-Path -LiteralPath $Template).Path

function Read-LbxXml([string]$Path) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($Path)
    try {
        $entry = $zip.GetEntry('label.xml')
        if (-not $entry) { throw "В архиве шаблона нет label.xml: $Path" }
        $sr = New-Object System.IO.StreamReader($entry.Open(), [System.Text.Encoding]::UTF8)
        try { return [xml]$sr.ReadToEnd() } finally { $sr.Dispose() }
    } finally { $zip.Dispose() }
}

if ($ListObjects) {
    $xml = Read-LbxXml $Template
    $ns = New-Object System.Xml.XmlNamespaceManager($xml.NameTable)
    $ns.AddNamespace('pt', 'http://schemas.brother.info/ptouch/2007/lbx/main')
    $ns.AddNamespace('style', 'http://schemas.brother.info/ptouch/2007/lbx/style')
    $body = $xml.DocumentElement.SelectSingleNode('pt:body', $ns)
    $current = $body.GetAttribute('currentSheet')
    foreach ($sheet in $body.SelectNodes('style:sheet', $ns)) {
        $name = $sheet.GetAttribute('name')
        $mark = if ($name -eq $current) { '  [АКТИВНЫЙ - будет печататься]' } else { '' }
        Write-Output ("Лист '{0}'{1}" -f $name, $mark)
        foreach ($obj in $sheet.SelectNodes('pt:objects/*', $ns)) {
            $oname = '<без имени>'
            $exp = $obj.SelectSingleNode('pt:objectStyle/pt:expanded', $ns)
            if ($exp) { $oname = $exp.GetAttribute('objectName') }
            $data = $obj.SelectSingleNode('pt:data', $ns)
            $text = if ($data) { ($data.InnerText -replace "`r?`n", ' | ') } else { '' }
            Write-Output ("  {0,-12} {1,-8} = {2}" -f $oname, $obj.LocalName, $text)
        }
    }
    return
}

$doc = New-Object -ComObject bpac.Document
try {
    if (-not $doc.Open($Template)) { throw "Не удалось открыть шаблон: $Template" }

    foreach ($pair in $Set) {
        $idx = $pair.IndexOf('=')
        if ($idx -lt 1) { throw "Неверный формат -Set (нужно 'Объект=Текст'): $pair" }
        $obj = $doc.GetObject($pair.Substring(0, $idx))
        if (-not $obj) { throw "Объект не найден в шаблоне: $($pair.Substring(0, $idx))" }
        $obj.Text = $pair.Substring($idx + 1)
    }

    if (-not $doc.StartPrint($Printer, 0)) { throw "StartPrint вернул False (принтер включен?)" }
    if (-not $doc.PrintOut($Copies, 0)) { throw "PrintOut вернул False" }
    if (-not $doc.EndPrint()) { throw "EndPrint вернул False" }
    $pn = if ($Printer) { $Printer } else { $doc.GetPrinterName() }
    Write-Output ("OK: напечатано копий - {0}, принтер - {1}" -f $Copies, $pn)
}
finally {
    try { $doc.Close() } catch {}
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc)
}
