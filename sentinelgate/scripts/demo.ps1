# SentinelGate demo for screen recording (Windows PowerShell / pwsh).
#   .\scripts\demo.ps1                 # all scenes
#   .\scripts\demo.ps1 bronze          # one scene: bronze | injection | exfil | outcomes | tamper
# Requires uv. Starts the sandbox tool server and SentinelGate, runs the scenes, stops both.
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Scenes = @("all"))
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
uv sync --quiet
foreach ($scene in $Scenes) {
    uv run --quiet python scripts/demo.py $scene
    if ($LASTEXITCODE -ne 0) { Write-Host "scene $scene exited with $LASTEXITCODE" -ForegroundColor Red }
    if ($Scenes.Count -gt 1) { Read-Host "Press Enter for the next scene" | Out-Null }
}
