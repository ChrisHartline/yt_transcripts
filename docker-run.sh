#!/usr/bin/env bash
# Build and run YT_Transcripts container.
# Requires: YT_API_KEY in environment or .env loaded.

set -e
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "Building image yt_transcripts..."
docker build -t yt_transcripts .

mkdir -p data/output data/cache data/chromadb config
[[ -f sources.config ]] && cp sources.config config/sources.config
[[ ! -f config/sources.config ]] && { echo "Place sources.config in config/ or project root."; exit 1; }

echo "Running container YT_Transcripts (run once)..."
docker run --rm \
  --name YT_Transcripts \
  -e YT_API_KEY="${YT_API_KEY}" \
  -v "${SCRIPT_DIR}/config:/app/config:ro" \
  -v "${SCRIPT_DIR}/data/output:/app/data/output" \
  -v "${SCRIPT_DIR}/data/cache:/app/data/cache" \
  -v "${SCRIPT_DIR}/data/chromadb:/app/data/chromadb" \
  yt_transcripts

echo "Done. Check data/output and data/chromadb."
