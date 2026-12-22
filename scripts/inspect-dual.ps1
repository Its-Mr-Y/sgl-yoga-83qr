# Read-only Windows preflight for the Yoga. No device IDs or recovery keys are printed.
[CmdletBinding()]
param(
    [ValidateSet(64, 128, 200)]
    [int] $SizeGiB = 128
)

$ErrorActionPreference = 'Stop'
$requested = [long]$SizeGiB * 1GB
function Format-DualGiB([long] $Bytes) {
    return ('{0:N2} GiB' -f ($Bytes / 1GB))
}

Write-Output "SGL dual boot | read-only inspection | requested $SizeGiB GiB"
try {
    $windows = Get-Partition -DriveLetter C
    $disk = Get-Disk -Number $windows.DiskNumber
    $volume = Get-Volume -DriveLetter C
    $parts = @(Get-Partition -DiskNumber $disk.Number | Sort-Object Offset)
    if ($parts.Count -eq 0 -or $null -eq $volume.SizeRemaining) { throw 'Incomplete inspection' }
} catch {
    Write-Output 'Storage details unavailable. Run this inspection in an administrator PowerShell window on the Yoga.'
    return
}

Write-Output ("Disk {0}   {1}   {2}   logical sector {3} bytes" -f
    $disk.Number, $disk.PartitionStyle, (Format-DualGiB $disk.Size), $disk.LogicalSectorSize)
Write-Output ("C: {0}   size {1}   used {2}   free {3}" -f $volume.FileSystem,
    (Format-DualGiB $volume.Size), (Format-DualGiB ($volume.Size - $volume.SizeRemaining)),
    (Format-DualGiB $volume.SizeRemaining))
try {
    $bl = Get-BitLockerVolume -MountPoint 'C:' -ErrorAction Stop
    if ($null -eq $bl.ProtectionStatus) { throw 'Unknown protection' }
    Write-Output ("BitLocker C: protection {0}   encryption {1}" -f $bl.ProtectionStatus, $bl.VolumeStatus)
} catch {
    Write-Output 'BitLocker C: protection unknown. Verify it separately before any changes.'
}

if ([string]$disk.PartitionStyle -ne 'GPT') {
    Write-Output 'Expected GPT. Layout unsupported.'
    return
}
$efiType = 'c12a7328-f81f-11d2-ba4b-00a0c93ec93b'
$recoveryType = 'de94bba4-06d1-4d40-a16a-bfd50179d6ac'
$efiCount = 0
$recoveryCount = 0
$cursor = [long]1MB
$previous = 'disk start'
$gaps = @()
Write-Output 'Physical order | number | offset in bytes | size in bytes | GPT type'
foreach ($part in $parts) {
    $type = ([string]$part.GptType).Trim('{}')
    if ($type -eq $efiType) { $efiCount++ }
    if ($type -eq $recoveryType) { $recoveryCount++ }
    $current = "p$($part.PartitionNumber)"
    if ($part.PartitionNumber -eq $windows.PartitionNumber) { $current += ' (C:)' }
    $gaps += [pscustomobject]@{ After = $previous; Before = $current; Start = $cursor; End = $part.Offset }
    Write-Output ("{0}   {1}   {2}   {3}" -f $current, $part.Offset, $part.Size, $type)
    $cursor = [long]($part.Offset + $part.Size)
    $previous = $current
}
Write-Output "EFI partitions $efiCount   Recovery partitions $recoveryCount"
# Conservatively omit 1 MiB at each end of the disk and round gaps inward.
$gaps += [pscustomobject]@{ After = $previous; Before = 'disk end'; Start = $cursor; End = ($disk.Size - 1MB) }
$fits = 0
foreach ($gap in $gaps) {
    $start = [long]([math]::Ceiling($gap.Start / 1MB) * 1MB)
    $end = [long]([math]::Floor($gap.End / 1MB) * 1MB)
    $length = $end - $start
    if ($length -lt 1MB) { continue }
    $fit = $length -ge $requested
    if ($fit) { $fits++ }
    Write-Output ("Gap after {0} before {1}   offset {2}   size {3}   fits request {4}" -f
        $gap.After, $gap.Before, $start, (Format-DualGiB $length), $fit)
}
Write-Output "Existing aligned gaps large enough for $SizeGiB GiB   $fits"
if ($fits -gt 0) {
    Write-Output 'No shrink required. No changes made. Verify backups and recovery before any partition changes.'
    return
}

try {
    $range = Get-PartitionSupportedSize -DriveLetter C
    if ($null -eq $range.SizeMin -or $range.SizeMin -le 0 -or $range.SizeMin -gt $windows.Size -or
        $range.SizeMax -lt $windows.Size) { throw 'Invalid range' }
    $headroom = [long]($windows.Size - $range.SizeMin)
    Write-Output ("C: Windows supported size range {0} to {1}   shrink headroom {2}" -f
        (Format-DualGiB $range.SizeMin), (Format-DualGiB $range.SizeMax), (Format-DualGiB $headroom))
    if ($volume.FileSystem -ne 'NTFS' -or -not $windows.IsBoot -or $disk.IsReadOnly -or $disk.IsOffline) {
        Write-Output 'Unexpected Windows volume or disk state. Shrink feasibility unknown.'
    } elseif ($headroom -ge $requested -and $volume.SizeRemaining -gt $requested) {
        Write-Output ("A $SizeGiB GiB reduction is within current limits. Estimated remaining C: free space {0}." -f
            (Format-DualGiB ($volume.SizeRemaining - $requested)))
    } else {
        Write-Output "A $SizeGiB GiB reduction exceeds the current shrink limit or free-space budget."
    }
} catch {
    Write-Output 'C: minimum size and shrink feasibility unknown. Free space alone cannot establish the shrink limit.'
}
Write-Output 'No changes made. Verify backups and access to recovery media before any partition changes.'
