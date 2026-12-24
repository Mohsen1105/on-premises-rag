# Turns the whole RAG on or off on the Windows server: the API (a scheduled task) and Neo4j (a Windows service).
#
#   .\rag.ps1 status   what is running, and how much memory it uses
#   .\rag.ps1 off      stop both and free their memory; they stay off after a reboot
#   .\rag.ps1 on       start both; they start on their own after a reboot again
#
# Deletes nothing. DDR keeps working while the RAG is off; only its AI Assistant stops answering.
# "on" and "off" need PowerShell opened as administrator. Works in Windows PowerShell 5.1.

param(
    [Parameter(Position = 0)]
    [ValidateSet('status', 'on', 'off')]
    [string]$Action = 'status',
    [string]$TaskName = 'DDR RAG API',
    [string]$ServiceName = 'neo4j',
    [int]$ApiPort = 8002,
    [int]$BoltPort = 7687,
    [int]$WaitSeconds = 180
)

$ErrorActionPreference = 'Stop'

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# The API's own processes, and nothing else that happens to run Python.
function Get-ApiProcess {
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.Name -in 'uvicorn.exe', 'python.exe' -and $_.CommandLine -like '*graph_rag.api:app*'
    })
}

function Get-Neo4jProcess {
    $service = Get-CimInstance Win32_Service | Where-Object { $_.Name -eq $ServiceName }
    if (-not $service -or -not $service.ProcessId) { return @() }
    @(Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -eq $service.ProcessId -or $_.ParentProcessId -eq $service.ProcessId
    })
}

function Get-MemoryText($processes) {
    $bytes = 0
    foreach ($process in @($processes)) { if ($process) { $bytes += $process.WorkingSetSize } }
    if ($bytes -eq 0) { return '0 GB' }
    return ('{0:0.0} GB' -f ($bytes / 1GB))
}

function Test-Port([int]$port) {
    $client = New-Object Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $port); return $true } catch { return $false } finally { $client.Close() }
}

function Test-Api {
    try {
        return (Invoke-RestMethod -Uri "http://127.0.0.1:$ApiPort/health" -TimeoutSec 5).status -eq 'healthy'
    } catch { return $false }
}

function Wait-Until([scriptblock]$condition, [int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while (-not (& $condition)) {
        if ((Get-Date) -ge $end) { return $false }
        Start-Sleep -Seconds 1
    }
    return $true
}

function Show-Status {
    $service = Get-Service -Name $ServiceName
    $task = Get-ScheduledTask -TaskName $TaskName
    $api = if (Test-Api) { 'answering' } elseif (@(Get-ApiProcess).Count) { 'running, but not answering' } else { 'stopped' }
    $automatic = $service.StartType -eq 'Automatic' -and $task.State -ne 'Disabled'
    $free = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
    Write-Host ''
    Write-Host "Neo4j        : $($service.Status), $(Get-MemoryText (Get-Neo4jProcess))"
    Write-Host "API          : $api, $(Get-MemoryText (Get-ApiProcess))"
    Write-Host "After reboot : $(if ($automatic) { 'starts on its own' } else { 'stays off' })"
    Write-Host "Free memory  : $('{0:0.0} GB' -f $free) on this server"
}

$service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $service) { throw "The Windows service '$ServiceName' was not found. Is Neo4j installed as a service?" }
if (-not $task) { throw "The scheduled task '$TaskName' was not found. Has the RAG API's startup task been created?" }

if ($Action -ne 'status' -and -not (Test-Administrator)) {
    throw "Open PowerShell as administrator to turn the RAG $Action."
}

if ($Action -eq 'off') {
    # First keep both off after a reboot, so a failure below cannot leave them half on.
    Disable-ScheduledTask -TaskName $TaskName | Out-Null
    Set-Service -Name $ServiceName -StartupType Manual

    Write-Host 'Stopping the API...'
    Stop-ScheduledTask -TaskName $TaskName
    if (-not (Wait-Until { @(Get-ApiProcess).Count -eq 0 } 10)) {
        Get-ApiProcess | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        if (-not (Wait-Until { @(Get-ApiProcess).Count -eq 0 } 10)) { throw 'The API did not stop.' }
    }

    Write-Host 'Stopping Neo4j...'
    if ($service.Status -ne 'Stopped') { Stop-Service -Name $ServiceName }
    if (-not (Wait-Until { (Get-Service -Name $ServiceName).Status -eq 'Stopped' } $WaitSeconds)) {
        throw 'Neo4j did not stop in time.'
    }
    Write-Host 'The RAG is off and stays off after a reboot. Turn it on with: .\rag.ps1 on'
}

if ($Action -eq 'on') {
    Write-Host 'Starting Neo4j...'
    Set-Service -Name $ServiceName -StartupType Automatic
    if ($service.Status -ne 'Running') { Start-Service -Name $ServiceName }
    if (-not (Wait-Until { Test-Port $BoltPort } $WaitSeconds)) {
        throw "Neo4j did not open port $BoltPort in $WaitSeconds seconds. See the logs folder of Neo4j."
    }

    Write-Host 'Starting the API...'
    Enable-ScheduledTask -TaskName $TaskName | Out-Null
    if (@(Get-ApiProcess).Count -eq 0) { Start-ScheduledTask -TaskName $TaskName }
    if (-not (Wait-Until { Test-Api } $WaitSeconds)) {
        throw "The API did not answer on port $ApiPort in $WaitSeconds seconds."
    }
    Write-Host 'The RAG is on and starts on its own after a reboot.'
}

Show-Status
