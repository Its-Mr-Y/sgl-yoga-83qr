# Copy the v1.8 installer off its USB stick into an ISO file. Only ever reads the stick.
# Run from an administrator PowerShell on Windows.
param([string]$OutDir = "$env:USERPROFILE\sgl-v18", [string]$TestSource)
$ErrorActionPreference = 'Stop'
$Expected = 'abea3a09806cac7f788dbd39bd4fc6e5f307e2a99f6aeef6f3a851c284cd7746'

function Read-Full($Stream, [byte[]]$Buffer, [int]$Count) {
    $done = 0
    while ($done -lt $Count) {
        $n = $Stream.Read($Buffer, $done, $Count - $done)
        if ($n -le 0) { break }
        $done += $n
    }
    $done
}

function Copy-Iso($Stream, [string]$Target) {
    $mib = 1MB
    $buffer = New-Object byte[] $mib
    if ((Read-Full $Stream $buffer $mib) -ne $mib) { throw 'Could not read the stick.' }
    if ([Text.Encoding]::ASCII.GetString($buffer, 32769, 5) -ne 'CD001') { throw 'This is not an SGL installer stick.' }
    Write-Host ('Label: ' + [Text.Encoding]::ASCII.GetString($buffer, 32808, 32).Trim())
    $size = [long][BitConverter]::ToUInt32($buffer, 32848) * 2048
    if ($size -lt $mib -or $size -gt 4GB) { throw "Unexpected ISO size $size" }
    $out = New-Object IO.FileStream($Target, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try {
        $out.Write($buffer, 0, $mib)
        $left = $size - $mib
        while ($left -gt 0) {
            # Raw disks need whole-sector reads, so always read 1 MiB and trim the last write.
            $got = Read-Full $Stream $buffer $mib
            $keep = [int][Math]::Min($left, [long]$got)
            if ($keep -le 0) { throw 'The stick ended early.' }
            $out.Write($buffer, 0, $keep)
            $left -= $keep
            Write-Progress -Activity 'Copying' -PercentComplete (100 * ($size - $left) / $size)
        }
    } finally { $out.Dispose() }
    Write-Host "Copied $size bytes"
}

$target = Join-Path $OutDir 'SGL-83QR-v1.8-from-stick.iso'
if (Test-Path $target) { throw "$target already exists. Move it first." }
New-Item -ItemType Directory -Force $OutDir | Out-Null
if ($TestSource) {
    $stream = [IO.File]::OpenRead($TestSource)
} else {
    $usb = @(Get-Disk | Where-Object BusType -eq 'USB')
    if ($usb.Count -ne 1) { throw "Found $($usb.Count) USB drives. Leave only the v1.8 stick plugged in." }
    Write-Host "Reading disk $($usb[0].Number): $($usb[0].FriendlyName)"
    Add-Type -Namespace Sgl -Name Native -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
public static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateFile(string name, uint access,
    uint share, System.IntPtr security, uint creation, uint flags, System.IntPtr template);
'@
    # GENERIC_READ only (0x80000000), shared read/write, open existing.
    $handle = [Sgl.Native]::CreateFile("\\.\PhysicalDrive$($usb[0].Number)", [uint32]2147483648, 3, [IntPtr]::Zero, 3, 0, [IntPtr]::Zero)
    if ($handle.IsInvalid) { throw 'Windows refused access. Use an administrator PowerShell.' }
    $stream = New-Object IO.FileStream($handle, [IO.FileAccess]::Read, 4096)
}
try { Copy-Iso $stream $target } finally { $stream.Dispose() }
$hash = (Get-FileHash $target -Algorithm SHA256).Hash.ToLower()
Write-Host "SHA-256 $hash"
if ($hash -eq $Expected) { Write-Host 'PASS: exact v1.8 ISO' }
else { Write-Host 'Copy finished, but it is not byte-identical to v1.8. Keep it; the builder checks each file inside.' }
Write-Host $target
