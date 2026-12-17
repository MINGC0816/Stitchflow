<#
Patch docker-compose.yml so the ssh service publishes Stitchflow's port.

Why this must run on the Docker host
------------------------------------
Stitchflow listens on 0.0.0.0:8788 inside clipflow-ssh-dev-ssh-1, but the
container publishes no port for it, so 192.168.0.133:8788 is closed on the LAN.
The container cannot fix this: it has no docker CLI and no docker socket.
Publishing a port is a host-side Docker action.

Two edits
---------
  1. image: -> clipflow-ssh-dev:password-lan
     That committed image already carries ffmpeg / fonts-noto-cjk / sox, so
     recreating the container does not lose CJK subtitle fonts.
  2. ports: gains 192.168.0.133:8788:8788   (LAN NIC only, not 0.0.0.0)

Dry-run by default; pass -Apply to write (a timestamped backup is made first).
#>
[CmdletBinding()]
param(
    [string]$ComposePath = 'C:\Users\Admin\Downloads\clipflow-ssh-password\docker-compose.yml',
    [string]$Project     = 'clipflow-ssh-dev',
    [string]$Service     = 'ssh',
    [string]$Image       = 'clipflow-ssh-dev:password-lan',
    [string]$PortSpec    = '192.168.0.133:8788:8788',
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'

function Indent { param([int]$n) ' ' * $n }

if (-not (Test-Path -LiteralPath $ComposePath)) { throw "compose file not found: $ComposePath" }
$lines = @(Get-Content -LiteralPath $ComposePath)
$svcRe = '^(\s+)' + [regex]::Escape($Service) + '\s*:\s*(#.*)?$'

Write-Host "file    : $ComposePath"
Write-Host "project : $Project  (always pass -p $Project, the folder name differs and you would get a second stack)"

# ---- locate the service block ---------------------------------------------
$svcIdx = -1; $svcIndent = 0
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match $svcRe) { $svcIdx = $i; $svcIndent = $Matches[1].Length; break }
}
if ($svcIdx -lt 0) { throw "service '$Service' not found in $ComposePath" }

$endIdx = $lines.Count
for ($i = $svcIdx + 1; $i -lt $lines.Count; $i++) {
    $t = $lines[$i]
    if ($t -match '^\s*$') { continue }
    if ($t.TrimStart().StartsWith('#')) { continue }
    if (($t.Length - $t.TrimStart().Length) -le $svcIndent) { $endIdx = $i; break }
}
Write-Host ("service : lines {0}..{1} of {2}" -f ($svcIdx + 1), $endIdx, $lines.Count)

# ---- scan the block -------------------------------------------------------
$imgIdx = -1; $imgIndent = 0; $imgVal = ''
$portsIdx = -1; $portsIndent = 0
$emptyIdx = -1
$hasBuild = $false
$already = $false

for ($i = $svcIdx + 1; $i -lt $endIdx; $i++) {
    $t = $lines[$i]
    if ($t -match '^(\s*)([A-Za-z0-9_.-]+)\s*:\s*(.*)$') {
        $ind = $Matches[1].Length; $key = $Matches[2]; $val = $Matches[3].Trim()
        if ($key -eq 'build') { $hasBuild = $true }
        if ($key -eq 'image' -and $imgIdx -lt 0) {
            $imgIdx = $i; $imgIndent = $ind; $imgVal = $val.Trim('"').Trim("'")
        }
        if ($key -eq 'ports' -and $portsIdx -lt 0 -and $emptyIdx -lt 0) {
            if ($val -eq '[]') { $emptyIdx = $i; $portsIndent = $ind }
            elseif ($val -eq '' -or $val.StartsWith('#')) { $portsIdx = $i; $portsIndent = $ind }
        }
    }
    if ($t -match [regex]::Escape($PortSpec)) { $already = $true }
}

# last list item under ports:
$lastItem = -1; $itemIndent = 0
if ($portsIdx -ge 0) {
    $lastItem = $portsIdx; $itemIndent = $portsIndent + 2
    for ($i = $portsIdx + 1; $i -lt $endIdx; $i++) {
        $t = $lines[$i]
        if ($t -match '^\s*$') { continue }
        if ($t -match '^(\s*)-\s') {
            if ($Matches[1].Length -gt $portsIndent) { $lastItem = $i; $itemIndent = $Matches[1].Length }
            else { break }
        } else { break }
    }
}

Write-Host ("found   : image={0}  ports={1}  build={2}  has8788={3}" -f `
    $(if ($imgIdx -ge 0) { $imgVal } else { '<none>' }), `
    $(if ($emptyIdx -ge 0) { "empty@$($emptyIdx + 1)" } elseif ($portsIdx -ge 0) { "list@$($portsIdx + 1)" } else { '<none>' }), `
    $hasBuild, $already)

# ---- build the edit plan (plain hashtables: no PSCustomObject binding) -----
$skip = @{}
$pre  = @{}
$post = @{}
$changes = New-Object System.Collections.ArrayList
function AddLine { param($map, [int]$at, [string[]]$texts)
    $cur = @()
    if ($map.ContainsKey($at)) { $cur = @($map[$at]) }
    $map[$at] = @($cur + $texts)
}

# image
if ($imgIdx -ge 0) {
    if ($imgVal -ne $Image) {
        $skip[$imgIdx] = $true
        AddLine $pre $imgIdx @((Indent $imgIndent) + 'image: ' + $Image)
        [void]$changes.Add("~ line $($imgIdx + 1): image $imgVal  ->  $Image")
    }
} else {
    AddLine $post $svcIdx @((Indent ($svcIndent + 2)) + 'image: ' + $Image)
    [void]$changes.Add("+ after line $($svcIdx + 1): image: $Image")
}

# ports
  $portLines = [string[]]@( (Indent ($svcIndent + 4)) + '- "' + $PortSpec + '"' )
if ($already) {
    [void]$changes.Add("= port $PortSpec already present, left untouched")
} elseif ($emptyIdx -ge 0) {
    $skip[$emptyIdx] = $true
    AddLine $pre $emptyIdx ([string[]](@((Indent $portsIndent) + 'ports:') + $portLines))
    [void]$changes.Add("~ line $($emptyIdx + 1): ports []  ->  list with $PortSpec")
} elseif ($portsIdx -ge 0) {
    AddLine $post $lastItem @((Indent $itemIndent) + '- "' + $PortSpec + '"')
    [void]$changes.Add("+ after line $($lastItem + 1): - `"$PortSpec`"")
} else {
    $anchor = if ($imgIdx -ge 0) { $imgIdx } else { $svcIdx }
    AddLine $post $anchor ([string[]](@((Indent ($svcIndent + 2)) + 'ports:') + $portLines))
    [void]$changes.Add("+ after line $($anchor + 1): ports: / - `"$PortSpec`"")
}

# ---- materialise ----------------------------------------------------------
$out = New-Object System.Collections.Generic.List[string]
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($pre.ContainsKey($i))  { foreach ($x in @($pre[$i]))  { [void]$out.Add($x) } }
    if (-not $skip.ContainsKey($i)) { [void]$out.Add($lines[$i]) }
    if ($post.ContainsKey($i)) { foreach ($x in @($post[$i])) { [void]$out.Add($x) } }
}

Write-Host ''
Write-Host 'planned changes'
Write-Host '---------------'
foreach ($c in $changes) { Write-Host "  $c" }

# show the resulting block
$n2 = @($out)
$s2 = -1; $i2 = 0
for ($i = 0; $i -lt $n2.Count; $i++) {
    if ($n2[$i] -match $svcRe) { $s2 = $i; $i2 = $Matches[1].Length; break }
}
$e2 = $n2.Count
for ($i = $s2 + 1; $i -lt $n2.Count; $i++) {
    $t = $n2[$i]
    if ($t -match '^\s*$') { continue }
    if ($t.TrimStart().StartsWith('#')) { continue }
    if (($t.Length - $t.TrimStart().Length) -le $i2) { $e2 = $i; break }
}
Write-Host ''
Write-Host "resulting '$Service' block"
Write-Host '-------------------------'
for ($i = $s2; $i -lt $e2; $i++) { Write-Host ("  {0,3}| {1}" -f ($i + 1), $n2[$i]) }

if ($hasBuild) {
    Write-Host ''
    Write-Host 'WARNING: this service has a build: section, so Compose may rebuild the'
    Write-Host '         image instead of reusing the committed tag. If the recreate drops'
    Write-Host '         ffmpeg or the CJK fonts, comment out build: and rerun.'
}

if (-not $Apply) {
    Write-Host ''
    Write-Host 'DRY RUN - nothing written. Re-run with -Apply to write the file.'
    exit 0
}

# ---- write ----------------------------------------------------------------
$stamp  = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = "$ComposePath.bak.$stamp"
Copy-Item -LiteralPath $ComposePath -Destination $backup -Force
Write-Host ''
Write-Host "backup  : $backup"

[System.IO.File]::WriteAllLines($ComposePath, [string[]]$n2, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "written : $ComposePath  (UTF-8, no BOM)"

Write-Host ''
Write-Host 'next steps'
Write-Host '----------'
Write-Host ("  docker compose -p {0} -f `"{1}`" up -d --no-deps {2}" -f $Project, $ComposePath, $Service)
Write-Host ("  docker ps --filter name=clipflow-ssh-dev-{0}-1" -f $Service)
Write-Host ("  docker exec -it clipflow-ssh-dev-{0}-1 bash -lc `"cd ~/Stitchflow && ./start.sh`"" -f $Service)
Write-Host ''
Write-Host 'rollback'
Write-Host '--------'
Write-Host ("  Copy-Item `"{0}`" `"{1}`" -Force" -f $backup, $ComposePath)
Write-Host ("  docker compose -p {0} -f `"{1}`" up -d --no-deps {2}" -f $Project, $ComposePath, $Service)
