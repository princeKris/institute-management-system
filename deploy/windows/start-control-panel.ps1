[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$pythonw = Join-Path $projectRoot ".venv\Scripts\pythonw.exe"
$controlPanel = Join-Path $projectRoot "tools\institute_control_panel.py"

if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw "Virtual-environment pythonw.exe was not found at $pythonw"
}
if (-not (Test-Path -LiteralPath $controlPanel -PathType Leaf)) {
    throw "The Institute Server Control Panel was not found at $controlPanel"
}

$panelArgument = '"' + $controlPanel + '"'
Start-Process -FilePath $pythonw -ArgumentList $panelArgument -WorkingDirectory $projectRoot
