# Optional, local-only inventory. No elevation, network, BIOS or disk changes.
# Without -CopyFirmware this only displays the model and four file counts.
[CmdletBinding()]
param([switch]$CopyFirmware)
$ErrorActionPreference = 'Stop'
$pc = Get-CimInstance Win32_ComputerSystem
$bios = Get-CimInstance Win32_BIOS
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
[pscustomobject]@{Model=$pc.Model; SKU=$pc.SystemSKUNumber; Processor=$cpu.Name; BIOS=$bios.SMBIOSBIOSVersion; BIOSDate=$bios.ReleaseDate} | Format-List
if ($pc.Model -notmatch '^83QR' -and $pc.SystemSKUNumber -notmatch '83QR') { throw 'Not confirmed as Lenovo 83QR; stop here.' }
$names = @('qcadsp8480.mbn','adsp_dtbs.elf','qccdsp8480.mbn','cdsp_dtbs.elf')
$store = Join-Path $env:SystemRoot 'System32\DriverStore\FileRepository'
$files = @(Get-ChildItem -LiteralPath $store -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $names -contains $_.Name })
$chosen = @{}
foreach ($n in $names) {
    $hits = @($files | Where-Object { $_.Name -eq $n })
    Write-Output ("{0}: {1} accessible copy/copies" -f $n,$hits.Count)
    if ($CopyFirmware -and $hits.Count -gt 0) {
        $hashes = @($hits | Get-FileHash -Algorithm SHA256 | Select-Object -ExpandProperty Hash -Unique)
        if ($hashes.Count -eq 1) { $chosen[$n] = $hits[0].FullName }
    }
}
if (!$CopyFirmware) { return }
if ($chosen.Count -ne 4) { throw 'Missing or conflicting versions. No files copied. Do not substitute firmware from another board.' }
$out = Join-Path $PSScriptRoot '83QR'
if (Test-Path -LiteralPath $out) {throw '83QR output already exists. Move it aside before collecting.'}
New-Item -ItemType Directory -Path $out | Out-Null
foreach ($name in $names) {Copy-Item -LiteralPath $chosen[$name] -Destination (Join-Path $out $name)}
Write-Output 'Local private copy created alongside this script. Do not upload or redistribute.'
