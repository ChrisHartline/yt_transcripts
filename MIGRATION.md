# Migration Guide

This project has been restructured into a reusable Python package. This guide helps you migrate from the old script-based approach to the new package structure.

## What Changed

### Old Structure
- Single script: `youtube_channel_processor.py`
- Direct execution: `python youtube_channel_processor.py`
- Hardcoded paths: `./output`, `./cache`

### New Structure
- Package: `youtube-transcript-processor`
- CLI command: `yt-processor`
- Configurable paths via environment variables
- Docker-ready
- Cloud Run deployable

## Migration Steps

### 1. Install the Package

```bash
pip install -e .
```

This installs the package and creates the `yt-processor` command.

### 2. Update Your Workflow

**Old way:**
```bash
python youtube_channel_processor.py --run-once
```

**New way:**
```bash
yt-processor --run-once
```

### 3. Environment Variables (Optional)

The package now supports configurable paths via environment variables:

```bash
# Local development (defaults to current directory)
export YT_API_KEY="your_key"
yt-processor --run-once

# Docker/Cloud Run (uses /app/data paths)
export CONFIG_PATH="/app/config/sources.config"
export OUTPUT_DIR="/app/data/output"
export CACHE_DIR="/app/data/cache"
export CHROMA_DIR="/app/data/chromadb"
```

### 4. Configuration File

Your existing `sources.config` file will continue to work. The package looks for it in:
- Current directory (`sources.config`) for local development
- `/app/config/sources.config` in Docker containers
- Path specified by `CONFIG_PATH` environment variable

### 5. Data Migration

If you have existing data in `output/`, `cache/`, or `chromadb/` directories:

**Option A: Keep using local paths (default)**
- No changes needed - the package defaults to local paths when not in a container

**Option B: Move to container paths**
- Copy data to mounted volumes when using Docker
- Update environment variables to point to new locations

## Backward Compatibility

The old `youtube_channel_processor.py` script is still present in the repository but is no longer the primary entry point. You can:

1. **Keep using it temporarily** - It should still work, but won't have the new features
2. **Remove it** - Once you've migrated to the package
3. **Use it as reference** - The code has been moved to `src/youtube_transcript_processor/`

## Programmatic Usage

If you were importing from the old script:

**Old:**
```python
# This won't work anymore
from youtube_channel_processor import YouTubeChannelProcessor
```

**New:**
```python
from youtube_transcript_processor import YouTubeChannelProcessor

processor = YouTubeChannelProcessor(
    config_path="sources.config",
    yt_api_key="your_key"
)
```

## Docker Migration

If you want to containerize your existing setup:

1. Build the image:
```bash
docker build -t youtube-transcript-processor .
```

2. Mount your existing data:
```bash
docker run --rm \
  -e YT_API_KEY="your_key" \
  -v $(pwd)/sources.config:/app/config/sources.config \
  -v $(pwd)/output:/app/data/output \
  -v $(pwd)/cache:/app/data/cache \
  -v $(pwd)/output/chromadb:/app/data/chromadb \
  youtube-transcript-processor
```

## Troubleshooting

**"Command not found: yt-processor"**
- Make sure you ran `pip install -e .`
- Check that your virtual environment is activated

**"Module not found: youtube_transcript_processor"**
- Install the package: `pip install -e .`
- Make sure you're in the project root directory

**Config file not found**
- Check that `sources.config` exists in the current directory
- Or set `CONFIG_PATH` environment variable
- Or use `--config` flag: `yt-processor --config /path/to/config.json`

**Old data not accessible**
- The package uses the same default paths locally (`./output`, `./cache`)
- Your existing data should be accessible without changes
- If using Docker, mount your existing directories as volumes
