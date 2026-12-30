param(
    [switch]$NoBrowser,
    [switch]$NoWait
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root ".venv\Scripts\python.exe"
$frontend = Join-Path $root "frontend"
$logDir = Join-Path $root "data\cache\logs"
$apiUrl = "http://127.0.0.1:8000"
$uiUrl = "http://127.0.0.1:5173"
$startedApi = $false
$startedUi = $false
$apiProc = $null
$uiProc = $null

function Test-Http([string]$Url) {
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
        return $response.StatusCode -ge 200 -and $response.StatusCode -lt 500
    } catch {
        return $false
    }
}

function Get-ListenPids([int]$Port) {
    $pids = @()
    try {
        $pids = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique)
    } catch {
        $pids = @()
    }
    return @($pids | Where-Object { $_ -and $_ -ne 0 })
}

function Stop-PortListeners([int]$Port) {
    foreach ($procId in Get-ListenPids $Port) {
        & taskkill.exe /T /F /PID $procId 2>$null | Out-Null
    }
}

function Wait-Http([string]$Url, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Http $Url) {
            return
        }
        Start-Sleep -Milliseconds 400
    }
    throw "Timed out waiting for $Url"
}

function Stop-StartedServers {
    if ($startedUi -and $uiProc -and -not $uiProc.HasExited) {
        & taskkill.exe /T /F /PID $uiProc.Id 2>$null | Out-Null
    }
    if ($startedApi -and $apiProc -and -not $apiProc.HasExited) {
        & taskkill.exe /T /F /PID $apiProc.Id 2>$null | Out-Null
    }
}

try {
    Set-Location $root
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null

    if (-not (Get-Command python -ErrorAction SilentlyContinue) -and -not (Test-Path $python)) {
        throw "Python is required. Install Python 3 and rerun this script."
    }
    if (-not (Test-Path $python)) {
        Write-Host "Creating Python virtual environment..."
        python -m venv (Join-Path $root ".venv")
        & $python -m pip install -r (Join-Path $root "backend\requirements.txt")
    }
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        throw "Node.js npm is required. Install Node.js and rerun this script."
    }
    if (-not (Test-Path (Join-Path $frontend "node_modules"))) {
        Write-Host "Installing frontend packages..."
        Push-Location $frontend
        try {
            npm install
        } finally {
            Pop-Location
        }
    }

    if (Test-Http "$apiUrl/api/health") {
        Write-Host "API already running at $apiUrl"
    } else {
        if (Get-ListenPids 8000) {
            Write-Host "Port 8000 is occupied. Restarting the local API..."
            Stop-PortListeners 8000
            Start-Sleep -Seconds 1
        }
        Write-Host "Starting API on $apiUrl"
        $env:PYTHONPATH = Join-Path $root "backend"
        $apiProc = Start-Process -FilePath $python -ArgumentList @(
            "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"
        ) -WorkingDirectory $root -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDir "api.out.log") `
            -RedirectStandardError (Join-Path $logDir "api.err.log")
        $startedApi = $true
        Wait-Http "$apiUrl/api/health" 40
    }

    if (Test-Http $uiUrl) {
        Write-Host "Frontend already running at $uiUrl"
    } else {
        if (Get-ListenPids 5173) {
            Write-Host "Port 5173 is occupied. Restarting the local frontend..."
            Stop-PortListeners 5173
            Start-Sleep -Seconds 1
        }
        Write-Host "Starting frontend on $uiUrl"
        $uiProc = Start-Process -FilePath "npm.cmd" -ArgumentList @(
            "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173"
        ) -WorkingDirectory $frontend -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDir "frontend.out.log") `
            -RedirectStandardError (Join-Path $logDir "frontend.err.log")
        $startedUi = $true
        Wait-Http $uiUrl 40
    }

    Write-Host ""
    Write-Host "Measured Home is ready."
    Write-Host "Open $uiUrl"
    Write-Host "API $apiUrl"
    Write-Host "Logs $logDir"

    if (-not $NoBrowser) {
        Start-Process $uiUrl
    }

    if (-not $NoWait) {
        Write-Host ""
        Write-Host "Press Enter to stop the servers started by this script."
        [void][System.Console]::ReadLine()
        Stop-StartedServers
    }
} catch {
    Stop-StartedServers
    Write-Error $_
    exit 1
}
