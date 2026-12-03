# Event Universe - download and install in one step.
#
#   Open PowerShell and run:
#     irm https://raw.githubusercontent.com/mr-juul/Event-Universe/main/install.ps1 | iex
#
# Downloads the newest version from GitHub to "%USERPROFILE%\Event Universe" (or $env:EVENT_UNIVERSE_HOME) and starts
# INSTALLER.cmd. Running it again updates the code; the database and everything else in var\ is kept.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$target = if ($env:EVENT_UNIVERSE_HOME) { $env:EVENT_UNIVERSE_HOME } else { Join-Path $env:USERPROFILE 'Event Universe' }
$zipUrl = 'https://github.com/mr-juul/Event-Universe/archive/refs/heads/main.zip'
$work = Join-Path $env:TEMP ('event-universe-' + (Get-Random))
$zip = Join-Path $work 'main.zip'

Write-Host ''
Write-Host ' Event Universe - download' -ForegroundColor Cyan
Write-Host " Installeres i: $target"
New-Item -ItemType Directory -Force -Path $work | Out-Null
try {
    Write-Host ' Henter nyeste version fra GitHub ...'
    Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $work -Force
    $source = Get-ChildItem -Path $work -Directory | Select-Object -First 1
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Copy-Item -Path (Join-Path $source.FullName '*') -Destination $target -Recurse -Force
    Get-ChildItem -Path $target -Recurse -File | Unblock-File -ErrorAction SilentlyContinue
} finally {
    Remove-Item -Path $work -Recurse -Force -ErrorAction SilentlyContinue
}
Write-Host ' OK - filerne er hentet. Starter installationen ...' -ForegroundColor Green
Start-Process -FilePath (Join-Path $target 'INSTALLER.cmd') -WorkingDirectory $target
