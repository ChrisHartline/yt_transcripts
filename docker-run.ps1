# Build and run YT_Transcripts container (PowerShell).
# Requires: $env:YT_API_KEY set, or load from .env first.

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

Write-Host "Building image yt_transcripts..."
docker build -t yt_transcripts .

New-Item -ItemType Directory -Force -Path data\output, data\cache, data\chromadb, config | Out-Null
if (Test-Path sources.config) { Copy-Item sources.config config\sources.config }
if (-not (Test-Path config\sources.config)) {
    Write-Error "Place sources.config in config\ or project root."
    exit 1
}

Write-Host "Running container YT_Transcripts (run once)..."
if (Test-Path .env) {
  docker run --rm --name YT_Transcripts --env-file .env `
    -v "${ScriptDir}\config:/app/config:ro" `
    -v "${ScriptDir}\data\output:/app/data/output" `
    -v "${ScriptDir}\data\cache:/app/data/cache" `
    -v "${ScriptDir}\data\chromadb:/app/data/chromadb" `
    yt_transcripts
} else {
  Write-Warning "No .env file. Using YT_API_KEY from environment."
  docker run --rm --name YT_Transcripts -e "YT_API_KEY=$env:YT_API_KEY" `
    -v "${ScriptDir}\config:/app/config:ro" `
    -v "${ScriptDir}\data\output:/app/data/output" `
    -v "${ScriptDir}\data\cache:/app/data/cache" `
    -v "${ScriptDir}\data\chromadb:/app/data/chromadb" `
    yt_transcripts
}

Write-Host "Done. Check data\output and data\chromadb."
