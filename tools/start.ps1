$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

function Find-ProjectPython {
    $candidates = @(
        (Join-Path $projectRoot '.venv\Scripts\python.exe'),
        'py', 'python',
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe')
    )
    foreach ($candidate in $candidates) {
        $command = Get-Command $candidate -ErrorAction SilentlyContinue
        if (-not $command -or $command.Source -match 'WindowsApps\\python') { continue }
        $arguments = @('-c', 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)')
        if ($candidate -eq 'py') { $arguments = @('-3') + $arguments }
        try {
            & $command.Source @arguments 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) {
                if ($candidate -eq 'py') { return @($command.Source, '-3') }
                return @($command.Source)
            }
        } catch { continue }
    }
    return @()
}

try {
    $pythonCommand = @(Find-ProjectPython)
    if ($pythonCommand.Count -eq 0) {
        $winget = Get-Command winget -ErrorAction SilentlyContinue
        if (-not $winget) { throw 'Python 3.11+ is required. Install it from https://www.python.org/downloads/windows/ then run start.bat again.' }
        Write-Host 'Python is missing. Installing Python 3.13 through Windows Package Manager...'
        & $winget.Source install --id Python.Python.3.13 --exact --source winget --scope user --silent --accept-source-agreements --accept-package-agreements --disable-interactivity
        $pythonCommand = @(Find-ProjectPython)
        if ($pythonCommand.Count -eq 0) { throw 'Python installation did not complete. Install Python 3.11+ manually and run start.bat again.' }
    }
    $exe = $pythonCommand[0]
    $arguments = @()
    if ($pythonCommand.Count -gt 1) { $arguments = @($pythonCommand[1]) }
    $env:PYTHONUTF8 = '1'
    & $exe @arguments (Join-Path $projectRoot 'tools\launch.py')
    exit $LASTEXITCODE
} catch {
    Write-Host ('Startup failed: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host 'Please read README.md or docs/USAGE.md.'
    exit 1
}
