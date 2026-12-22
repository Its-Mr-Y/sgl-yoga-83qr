# Offline PowerShell fixtures for scripts/reserve-dual.ps1. No live storage calls.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$file = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../scripts/reserve-dual.ps1')).Path
$errors = $null
$tokens = $null
$ast = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors | Out-String) }
# Load only the layout predicate and orchestration. Never load the live functions.
foreach ($name in 'Test-SglLayout','Invoke-SglReservationPlan') {
    $node = $ast.Find({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name}, $false)
    . ([scriptblock]::Create($node.Extent.Text))
}
$all = $ast.Extent.Text
if ($all -match '(?im)^\s*[''"]?(clean|delete|format|shrink|extend|assign|set id|convert|bcdedit|mountvol)\b') { throw 'Unexpected operation' }
if ([regex]::Matches($all, 'create partition primary').Count -ne 1 -or
    $all -notmatch 'create partition primary size=(\d+) offset=(\d+) id=b5228af3-2ce4-48f6-9bf0-ed53d14883c1''') { throw 'Plan changed' }
if ([long]$Matches[1] * 1MB -ne 128GB -or [long]$Matches[2] * 1KB -ne 864825638912L) { throw 'Wrong units' }
$disk = [pscustomobject]@{Number=0;PartitionStyle='GPT';Size=1024209543168L;LogicalSectorSize=512;IsOffline=$false;IsReadOnly=$false;IsBoot=$true;IsSystem=$true;Guid='mock';NumberOfPartitions=4}
$lines = @(
    '2048 921600 c12a7328-f81f-11d2-ba4b-00a0c93ec93b'
    '923648 32768 e3c9e316-0b5c-4db8-817d-f92df00215ae'
    '956416 1688156160 ebd0a0a2-b9e5-4433-87c0-68b6b72699c7'
    '1996312576 4096000 de94bba4-06d1-4d40-a16a-bfd50179d6ac'
    '1689112576 268435456 b5228af3-2ce4-48f6-9bf0-ed53d14883c1'
)
$index = 0
$parts = @(foreach ($line in $lines) {
    $index++
    $o,$s,$t = $line.Split(' ')
    [pscustomobject]@{DiskNumber=0;PartitionNumber=$index;Offset=([long]$o*512);Size=([long]$s*512);GptType="{$t}";Guid="mock$index";DriveLetter=[char]0;IsBoot=($index -eq 3)}
})
$parts[2].DriveLetter = [char]'C'
$before = Test-SglLayout $disk $parts[0..3] $parts[2]
$disk.NumberOfPartitions=5
$after = Test-SglLayout $disk $parts[0,1,2,4,3] $parts[2]
if ($before.Existing -or !$after.Existing -or $before.Identity -ne $after.Identity) { throw 'Bad fixture' }
function Assert-ReservationRejected {
    $failed = $false
    try { $null = Test-SglLayout $disk $parts $parts[2] } catch { $failed=$true }
    if (!$failed) { throw 'Unsafe layout accepted' }
}
foreach ($p in $parts) {
    foreach ($prop in 'Offset','Size','PartitionNumber','GptType','DiskNumber') {
        $old=$p.$prop
        $p.$prop = 999
        Assert-ReservationRejected
        $p.$prop=$old
    }
}
$disk.LogicalSectorSize=4096
Assert-ReservationRejected
$disk.LogicalSectorSize=512
$parts[4].DriveLetter='Z'
Assert-ReservationRejected
$parts[4].DriveLetter=[char]0
$script:writes=0
function New-SglReservation { $script:writes++ }
function Get-SglLayout {
    $script:reads++
    if ($script:reads -eq $changeAt) { return [pscustomobject]@{Identity='different';Existing=$false} }
    if ($script:writes -eq 1) { return $after }
    return $before
}
$script:reads=0
$changeAt=0
$null=Invoke-SglReservationPlan $false
if ($script:writes) { throw 'Preview requested a write' }
$script:reads=0
$changeAt=2
$stopped=$false
try { $null=Invoke-SglReservationPlan $true } catch { $stopped=$true }
if (!$stopped -or $script:writes) { throw 'Changed disk was not rejected' }
$script:reads=0
$changeAt=0
$null=Invoke-SglReservationPlan $true
$null=Invoke-SglReservationPlan $true
if ($script:writes -ne 1) { throw 'Mock was not called exactly once' }
Write-Output "PASS reservation geometry, type, repeat, safety checks and preview, PowerShell $($PSVersionTable.PSVersion)"
