param(
    [int]$Seconds = 30,
    [int]$IntervalSeconds = 2
)

$ErrorActionPreference = 'Stop'

$appProcs = @(Get-Process -Name 'app' -ErrorAction SilentlyContinue)
if ($appProcs.Count -eq 0) {
    Write-Output 'app not running'
    exit 2
}

$rootPidSet = @{}
foreach ($p in $appProcs) {
    $rootPidSet[[int]$p.Id] = $true
}

function Format-Endpoint {
    param(
        [string]$Address,
        [AllowNull()]$Port
    )
    if ([string]::IsNullOrWhiteSpace($Address)) {
        return '-'
    }
    $portText = if ($null -ne $Port -and "$Port" -ne '') { "$Port" } else { '0' }
    if ($Address -like '*:*') {
        return "[$Address]:$portText"
    }
    return "${Address}:${portText}"
}

function Get-ProcessTreeMap {
    param(
        [hashtable]$Roots
    )
    $all = @(Get-CimInstance Win32_Process -Property ProcessId, ParentProcessId, Name, CommandLine -ErrorAction SilentlyContinue)
    $byPid = @{}
    $childrenByParent = @{}

    foreach ($proc in $all) {
        $pidVal = [int]$proc.ProcessId
        $ppidVal = [int]$proc.ParentProcessId
        $byPid[$pidVal] = $proc
        if (-not $childrenByParent.ContainsKey($ppidVal)) {
            $childrenByParent[$ppidVal] = New-Object System.Collections.ArrayList
        }
        [void]$childrenByParent[$ppidVal].Add($pidVal)
    }

    $queue = New-Object System.Collections.ArrayList
    $visited = @{}
    foreach ($rootPid in $Roots.Keys) {
        if (-not $visited.ContainsKey($rootPid)) {
            $visited[$rootPid] = $true
            [void]$queue.Add($rootPid)
        }
    }

    $idx = 0
    while ($idx -lt $queue.Count) {
        $curr = [int]$queue[$idx]
        $idx++
        if ($childrenByParent.ContainsKey($curr)) {
            foreach ($childPid in $childrenByParent[$curr]) {
                if (-not $visited.ContainsKey($childPid)) {
                    $visited[$childPid] = $true
                    [void]$queue.Add($childPid)
                }
            }
        }
    }

    $tree = @{}
    foreach ($procPid in $visited.Keys) {
        $procObj = $byPid[$procPid]
        $procName = if ($null -ne $procObj -and $procObj.Name) { [string]$procObj.Name } else { 'unknown' }
        $cmdLine = if ($null -ne $procObj -and $procObj.CommandLine) { [string]$procObj.CommandLine } else { '' }

        $cls = 'other'
        if ($Roots.ContainsKey($procPid)) {
            $cls = 'shell'
        } elseif ($cmdLine -imatch 'backend\.main' -or $procName -imatch '^aura-backend(\.exe)?$') {
            $cls = 'backend'
        } elseif ($procName -imatch '^msedgewebview2(\.exe)?$') {
            $cls = 'webview2'
        }

        $tree[$procPid] = [PSCustomObject]@{
            Class       = $cls
            ProcessName = $procName
        }
    }

    return $tree
}

$seen = @{}
$records = New-Object System.Collections.ArrayList
$startTime = Get-Date
$deadline = $startTime.AddSeconds([Math]::Max(1, $Seconds))
$sleepStep = [Math]::Max(1, $IntervalSeconds)

while ($true) {
    $treeMap = Get-ProcessTreeMap -Roots $rootPidSet

    $tcpRows = @(Get-NetTCPConnection -ErrorAction SilentlyContinue)
    foreach ($row in $tcpRows) {
        $ownerPid = [int]$row.OwningProcess
        if (-not $treeMap.ContainsKey($ownerPid)) {
            continue
        }
        $info = $treeMap[$ownerPid]
        $localAddr = [string]$row.LocalAddress
        $remoteAddr = [string]$row.RemoteAddress
        $state = [string]$row.State
        $localEp = Format-Endpoint -Address $localAddr -Port $row.LocalPort
        $remoteEp = Format-Endpoint -Address $remoteAddr -Port $row.RemotePort
        $key = "TCP|$localEp|$remoteEp|$state|$ownerPid|$($info.Class)"

        if (-not $seen.ContainsKey($key)) {
            $seen[$key] = $true
            [void]$records.Add([PSCustomObject]@{
                Protocol      = 'TCP'
                Local         = $localEp
                Remote        = $remoteEp
                State         = $state
                PID           = $ownerPid
                Process       = $info.ProcessName
                Class         = $info.Class
                LocalAddress  = $localAddr
                RemoteAddress = $remoteAddr
            })
        }
    }

    $udpRows = @(Get-NetUDPEndpoint -ErrorAction SilentlyContinue)
    foreach ($row in $udpRows) {
        $ownerPid = [int]$row.OwningProcess
        if (-not $treeMap.ContainsKey($ownerPid)) {
            continue
        }
        $info = $treeMap[$ownerPid]
        $localAddr = [string]$row.LocalAddress
        $localEp = Format-Endpoint -Address $localAddr -Port $row.LocalPort
        $key = "UDP|$localEp|-|Bound|$ownerPid|$($info.Class)"

        if (-not $seen.ContainsKey($key)) {
            $seen[$key] = $true
            [void]$records.Add([PSCustomObject]@{
                Protocol      = 'UDP'
                Local         = $localEp
                Remote        = '-'
                State         = 'Bound'
                PID           = $ownerPid
                Process       = $info.ProcessName
                Class         = $info.Class
                LocalAddress  = $localAddr
                RemoteAddress = ''
            })
        }
    }

    $remaining = ($deadline - (Get-Date)).TotalSeconds
    if ($remaining -le 0) {
        break
    }
    $waitSec = [Math]::Min($sleepStep, [Math]::Max(1, [int][Math]::Ceiling($remaining)))
    Start-Sleep -Seconds $waitSec
}

$loopbackAddrs = @('127.0.0.1', '::1')
$ignoredRemoteAddrs = @('', '0.0.0.0', '::', '*')
$groups = @('shell', 'backend', 'webview2', 'other')
$shellOrBackendFlagged = $false

foreach ($grp in $groups) {
    Write-Output ''
    Write-Output "=== Group: $grp ==="
    $grpRows = @($records | Where-Object { $_.Class -eq $grp })

    if ($grpRows.Count -eq 0) {
        Write-Output '(none)'
    } else {
        $tableText = ($grpRows | Select-Object Protocol, Local, Remote, State, PID, Process | Format-Table -AutoSize | Out-String).TrimEnd()
        Write-Output $tableText
    }

    foreach ($r in $grpRows) {
        if ($r.Protocol -eq 'TCP') {
            $rem = $r.RemoteAddress
            if ($rem -notin $ignoredRemoteAddrs -and $rem -notin $loopbackAddrs) {
                Write-Output ("NON-LOOPBACK REMOTE: {0} {1} -> {2} (State={3}, PID={4}, Process={5})" -f $r.Protocol, $r.Local, $r.Remote, $r.State, $r.PID, $r.Process)
                if ($grp -in @('shell', 'backend')) {
                    $shellOrBackendFlagged = $true
                }
            }
        }

        if ($r.Protocol -eq 'UDP' -or $r.State -eq 'Listen') {
            if ($r.LocalAddress -notin $loopbackAddrs) {
                Write-Output ("NON-LOOPBACK LISTENER: {0} {1} (State={2}, PID={3}, Process={4})" -f $r.Protocol, $r.Local, $r.State, $r.PID, $r.Process)
                if ($grp -in @('shell', 'backend')) {
                    $shellOrBackendFlagged = $true
                }
            }
        }
    }

    if ($grp -eq 'webview2') {
        Write-Output "webview2 is Microsoft's runtime; it is reported separately and is not part of AURA's own code."
    }
}

if ($shellOrBackendFlagged) {
    exit 1
}
exit 0
