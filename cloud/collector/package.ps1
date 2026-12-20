$ErrorActionPreference = 'Stop'

$sourceDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$outputDirectory = Join-Path $sourceDirectory 'dist'
$archivePath = Join-Path $outputDirectory 'librealarm-collector.zip'

New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
Compress-Archive -Path `
    (Join-Path $sourceDirectory 'main.py'), `
    (Join-Path $sourceDirectory 'requirements.txt') `
    -DestinationPath $archivePath -Force

Write-Output "Created $archivePath"
