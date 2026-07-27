# Run yt_transcripts container with GPU. Use after: docker build -f Dockerfile.gpu -t yt_transcripts:gpu .
# Requires Docker + NVIDIA Container Toolkit (or WSL2 GPU on Windows).

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

if (Test-Path .env) {
  docker run --rm --name YT_Transcripts --gpus all --env-file .env `
    -v "${ScriptDir}\config:/app/config:ro" `
    -v "${ScriptDir}\data\output:/app/data/output" `
    -v "${ScriptDir}\data\cache:/app/data/cache" `
    -v "${ScriptDir}\data\chromadb:/app/data/chromadb" `
    yt_transcripts:gpu
} else {
  docker run --rm --name YT_Transcripts --gpus all -e "YT_API_KEY=$env:YT_API_KEY" `
    -v "${ScriptDir}\config:/app/config:ro" `
    -v "${ScriptDir}\data\output:/app/data/output" `
    -v "${ScriptDir}\data\cache:/app/data/cache" `
    -v "${ScriptDir}\data\chromadb:/app/data/chromadb" `
    yt_transcripts:gpu
}
