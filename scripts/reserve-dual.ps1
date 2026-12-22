# One Windows-side reservation for the measured 83QR. Default is read-only.
[CmdletBinding()]
param([switch] $Reserve)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-SglLayout {
    param($Disk, [object[]]$Parts, $Windows)
    if ($Disk.Number -ne 0 -or $Disk.PartitionStyle -ne 'GPT' -or
        $Disk.Size -ne 1024209543168L -or $Disk.LogicalSectorSize -ne 512 -or
        $Disk.IsOffline -or $Disk.IsReadOnly -or !$Disk.IsBoot -or !$Disk.IsSystem -or
        $Windows.DiskNumber -ne 0 -or $Windows.PartitionNumber -ne 3 -or
        $Windows.DriveLetter -ne 'C' -or !$Windows.IsBoot -or !$Disk.Guid) {
        throw 'Unexpected system disk, Windows partition or geometry. Stop.'
    }
    $expected = @(
        @(1048576L,471859200L,'c12a7328-f81f-11d2-ba4b-00a0c93ec93b'),
        @(472907776L,16777216L,'e3c9e316-0b5c-4db8-817d-f92df00215ae'),
        @(489684992L,864335953920L,'ebd0a0a2-b9e5-4433-87c0-68b6b72699c7'),
        @(1022112038912L,2097152000L,'de94bba4-06d1-4d40-a16a-bfd50179d6ac'),
        @(864825638912L,137438953472L,'b5228af3-2ce4-48f6-9bf0-ed53d14883c1')
    )
    if ($Parts.Count -notin 4,5 -or $Parts.Count -ne $Disk.NumberOfPartitions) {
        throw 'Unexpected partition count. Stop and inspect the layout.'
    }
    $ordered = @($Parts | Sort-Object PartitionNumber)
    for ($i = 0; $i -lt $ordered.Count; $i++) {
        $p = $ordered[$i]
        if ($p.DiskNumber -ne 0 -or $p.PartitionNumber -ne ($i + 1) -or
            $p.Offset -ne $expected[$i][0] -or $p.Size -ne $expected[$i][1] -or
            ([string]$p.GptType).Trim('{}') -ne $expected[$i][2] -or !$p.Guid) {
            throw "GPT entry $($i+1) differs from the expected layout. Stop and inspect."
        }
    }
    if ($ordered[2].Guid -ne $Windows.Guid -or $ordered[2].Offset + $ordered[2].Size -ne 864825638912L -or
        864825638912L + 128GB -gt $ordered[3].Offset) {
        throw 'The Linux space is not in the expected gap.'
    }
    if ($ordered.Count -eq 5 -and [int]$ordered[4].DriveLetter -ne 0) {
        throw 'Unexpected drive letter on the SGL partition. Stop.'
    }
    # Keep identifiers in memory only. Use them to detect any device or partition changes.
    [pscustomobject]@{
        Existing = ($ordered.Count -eq 5)
        Identity = (@($Disk.Guid) + @($ordered[0..3] | ForEach-Object { $_.Guid })) -join '/'
    }
}

function Get-SglLayout {
    $model = Get-ItemPropertyValue -LiteralPath 'HKLM:\HARDWARE\DESCRIPTION\System\BIOS' -Name SystemProductName
    if ($model -ne '83QR') { throw 'This reservation is only for the verified Yoga 83QR.' }
    $windows = Get-Partition -DriveLetter C -ErrorAction Stop
    $disk = Get-Disk -Number 0 -ErrorAction Stop
    $parts = @(Get-Partition -DiskNumber 0 -ErrorAction Stop)
    Test-SglLayout -Disk $disk -Parts $parts -Windows $windows
}

function New-SglReservation {
    # Fixed DiskPart input. Size is in MiB, offset in KiB. No fallback or retry.
    $plan = @(
        'select disk 0'
        'create partition primary size=131072 offset=844556288 id=b5228af3-2ce4-48f6-9bf0-ed53d14883c1'
        'exit'
        ''
    ) -join [Environment]::NewLine
    $temp = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'sgl-' + [guid]::NewGuid().ToString('N') + '.txt')
    $bytes = [Text.Encoding]::ASCII.GetBytes($plan)
    $stream = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
        $guard = [IO.File]::OpenRead($temp)
        try {
            if ([IO.File]::ReadAllText($temp) -cne $plan) { throw 'Unexpected DiskPart input.' }
            & "$env:SystemRoot\System32\diskpart.exe" /s $temp
            if ($LASTEXITCODE -ne 0) { throw 'DiskPart reported an error. Inspect the layout before retrying.' }
        } finally { $guard.Dispose() }
    } finally {
        Remove-Item -LiteralPath $temp -ErrorAction SilentlyContinue
    }
}

function Invoke-SglReservationPlan {
    param([bool]$Apply)
    $first = Get-SglLayout
    if ($first.Existing) {
        Write-Output 'The SGL partition already exists with the expected geometry. No change made.'
        return
    }
    Write-Output 'Verified the 146.48 GiB gap on disk 0 between C: and Recovery.'
    if (!$Apply) {
        Write-Output 'Read-only preview. 128 GiB fits at byte 864825638912. No changes made.'
        return
    }
    $again = Get-SglLayout
    if ($again.Existing -or $again.Identity -ne $first.Identity) { throw 'The layout changed. Stopping.' }
    Write-Output 'Adding a single unformatted 128 GiB SGL partition.'
    New-SglReservation
    $after = Get-SglLayout
    if (!$after.Existing -or $after.Identity -ne $first.Identity) {
        throw 'Reservation could not be verified. Do not format or retry.'
    }
    Write-Output 'PASS SGL reservation verified. Original GPT entries 1-4 match. SGL p5 is 128 GiB.'
    Write-Output 'No format or boot changes requested. Leave p5 unformatted.'
}

if ($Reserve) {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Use PowerShell opened with Run as administrator.'
    }
}
Invoke-SglReservationPlan -Apply $Reserve.IsPresent
