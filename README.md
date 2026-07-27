# YouTube Transcript Processor

A reusable Python package for processing YouTube channel transcripts, extracting embeddings, and storing them in ChromaDB. Can be installed as a package, run in Docker containers, or deployed to GCP Cloud Run.

## Features

- **Channel-based retrieval**: Get videos from any YouTube channel by name or ID
- **Scheduled processing**: Automatically runs at a specified time each day
- **Daily video cap**: Limits the number of videos processed per day with date-based tracking
- **JSONL output**: Generates flat JSONL files for easy processing
- **Dual ChromaDB collections**: Stores raw chunks and extracted canon facts separately
- **Smart retry logic**: Prioritizes new videos, retries failed/blocked videos
- **IP block detection**: Detects and handles IP blocking from YouTube
- **Upsert support**: Prevents duplicate chunks in ChromaDB
- **Canon fact extraction**: Keyword-based heuristic extraction of important facts
- **Containerized**: Ready for Docker and GCP Cloud Run deployment
- **Configurable**: Supports multiple channels from a single runtime

## Requirements

- Python 3.8+
- YouTube Data API v3 key
- Internet connection

## Installation

### As a Python Package

1. Install the package:
```bash
pip install -e .
```

Or install from source:
```bash
git clone <repository-url>
cd youtube-transcript-processor
pip install -e .
```

2. Get a YouTube Data API key:
   - Go to [Google Cloud Console](https://console.cloud.google.com/)
   - Create a new project or select existing one
   - Enable YouTube Data API v3
   - Create credentials (API key)

3. Set your API key:
```bash
# Windows (PowerShell)
$env:YT_API_KEY="your_youtube_api_key_here"

# Linux/Mac
export YT_API_KEY="your_youtube_api_key_here"
```

4. Use the command-line tool:
```bash
yt-processor --run-once
```

### Using Docker

1. Build the Docker image:
```bash
docker build -t youtube-transcript-processor .
```

2. Create a configuration file (see Configuration section below):
```bash
mkdir -p config
cp examples/sources.config.example config/sources.config
# Edit config/sources.config with your channels
```

3. Create directories for data persistence:
```bash
mkdir -p data/output data/cache data/chromadb
```

4. Run the container:
```bash
docker run --rm \
  -e YT_API_KEY="your_youtube_api_key_here" \
  -v $(pwd)/config:/app/config \
  -v $(pwd)/data/output:/app/data/output \
  -v $(pwd)/data/cache:/app/data/cache \
  -v $(pwd)/data/chromadb:/app/data/chromadb \
  youtube-transcript-processor
```

For scheduled execution (runs continuously):
```bash
docker run -d --name yt-processor \
  -e YT_API_KEY="your_youtube_api_key_here" \
  -v $(pwd)/config:/app/config \
  -v $(pwd)/data/output:/app/data/output \
  -v $(pwd)/data/cache:/app/data/cache \
  -v $(pwd)/data/chromadb:/app/data/chromadb \
  youtube-transcript-processor yt-processor
```

### Deploy to GCP Cloud Run

1. Build and push the container to Google Container Registry:
```bash
# Set your project ID
export PROJECT_ID=your-gcp-project-id
export REGION=us-central1

# Build and tag
docker build -t gcr.io/$PROJECT_ID/youtube-transcript-processor .

# Push to GCR
docker push gcr.io/$PROJECT_ID/youtube-transcript-processor
```

2. Deploy to Cloud Run:
```bash
gcloud run deploy youtube-transcript-processor \
  --image gcr.io/$PROJECT_ID/youtube-transcript-processor \
  --platform managed \
  --region $REGION \
  --set-env-vars YT_API_KEY="your_youtube_api_key_here" \
  --set-env-vars CONFIG_PATH=/app/config/sources.config \
  --memory 2Gi \
  --timeout 3600 \
  --max-instances 1
```

3. For scheduled execution, use Cloud Scheduler:
```bash
# Create a Cloud Scheduler job that triggers the Cloud Run service
gcloud scheduler jobs create http youtube-transcript-processor-daily \
  --location=$REGION \
  --schedule="0 8 * * *" \
  --uri="https://$REGION-$PROJECT_ID.cloudfunctions.net/youtube-transcript-processor" \
  --http-method=POST \
  --oidc-service-account-email=your-service-account@$PROJECT_ID.iam.gserviceaccount.com
```

**Note**: For Cloud Run, you'll need to:
- Store your config file in Cloud Storage and mount it, or
- Use environment variables for configuration, or
- Create a custom image with the config baked in

## Configuration

Create a configuration file (see `examples/sources.config.example`):

```json
{
  "run_time_local": "08:20",
  "daily_video_cap": 5,
  "sleep_s": 0.6,
  "max_results_per_channel_scan": 15,
  "sources": [
    {
      "name": "channel1",
      "channel_name": "Channel Display Name",
      "channel_id": null
    },
    {
      "name": "channel2",
      "channel_name": "Another Channel",
      "channel_id": "UCxxxxxxxxxxxxxxxxxxxxxxxxxx"
    }
  ]
}
```

### Configuration Options

- `run_time_local`: Time of day to execute (24-hour format, e.g., "10:00", "14:30")
- `daily_video_cap`: Maximum number of videos to process per day
- `sleep_s`: Sleep time between API calls (seconds)
- `max_results_per_channel_scan`: Maximum videos to retrieve from channel per scan
- `sources`: Array of channel configurations
  - `name`: Internal name for file naming
  - `channel_name`: Display name or username to search for
  - `channel_id`: Optional - specify directly or leave null to resolve from name

### Environment Variables

**Required:**
- `YT_API_KEY`: YouTube Data API v3 key

**Optional:**
- `CONFIG_PATH`: Path to configuration file (default: `/app/config/sources.config` in Docker, `sources.config` locally)
- `OUTPUT_DIR`: Output directory for JSONL files (default: `/app/data/output` in Docker, `./output` locally)
- `CACHE_DIR`: Cache directory (default: `/app/data/cache` in Docker, `./cache` locally)
- `CHROMA_DIR`: ChromaDB storage directory (default: `/app/data/chromadb` in Docker, `./output/chromadb` locally)
- `EMBED_MODEL`: Embedding model name (default: `all-MiniLM-L6-v2`)
- `SHARED_COLLECTIONS`: Use shared collections across all channels (default: `false`)
- `RAW_COLLECTION`: Raw chunks collection name when using shared collections (default: `raw_chunks`)
- `CANON_COLLECTION`: Canon facts collection name when using shared collections (default: `canon_facts`)

## Usage

### Command-Line Interface

After installation, use the `yt-processor` command:

```bash
# Run once immediately
yt-processor --run-once

# Run with custom config file
yt-processor --config /path/to/config.json --run-once

# Run scheduled (default - runs continuously)
yt-processor

# Show help
yt-processor --help
```

### Programmatic Usage

```python
from youtube_transcript_processor import YouTubeChannelProcessor

# Initialize processor
processor = YouTubeChannelProcessor(
    config_path="sources.config",
    yt_api_key="your_api_key"
)

# Process a single channel
jsonl_path, stats = processor.process_channel(
    channel_name="Channel Name",
    daily_cap=5,
    max_results=500
)

# Run all configured channels
processor.run_scheduled()
```

## Output

### JSONL Files

Flat JSONL files are created in the output directory with format:
- `{channel_name}_transcripts.jsonl`: All processed transcripts

Each line contains:
```json
{
  "video_id": "abc123",
  "title": "Video Title",
  "published_at": "2025-01-01T12:00:00Z",
  "channel_id": "UC...",
  "channel_title": "Channel Name",
  "url": "https://www.youtube.com/watch?v=abc123",
  "description": "Video description...",
  "fetched_at": "2025-01-01T12:00:00Z",
  "status": "ok",
  "text": "Full transcript text...",
  "segments": [...],
  "error": null,
  "attempts": 1
}
```

### ChromaDB Storage

Embeddings are automatically stored in ChromaDB with **per-channel collections** by default:

**Per-Channel Collections (Default):**
Each channel gets its own collections:
- `{channel_name}_raw`: Raw transcript chunks for semantic search
- `{channel_name}_canon`: Extracted canon facts for lore/world-building

**Shared Collections (Optional):**
To use shared collections across all channels, set `SHARED_COLLECTIONS=true`:
- `raw_chunks`: All channels combined
- `canon_facts`: All channels combined

**Collection Contents:**
- **Raw chunks**: Transcript chunks (1200 chars, 150 char overlap) with metadata
- **Canon facts**: Extracted facts using keyword heuristics (40-260 chars) with links back to source chunks

Both collection types use upsert operations to prevent duplicates.

### Cache Files

Cache files (`{channel_name}_cache.json`) track processed videos to:
- Avoid reprocessing successful videos
- Track daily processing counts (by date)
- Track retry attempts and status (ok, none, blocked, error)
- Resume processing after interruptions
- Enable smart retry logic (prioritizes fresh videos, then retries failed ones)

## MCP Server (query & ingest tools for agents)

Alongside the batch ingestion job, this repo exposes an MCP server
(`src/youtube_transcript_processor/mcp_server.py`) so other agents (e.g. other
Claude Code sessions on this machine) can search and extend this data directly.
It's a local stdio server, registered via `.mcp.json` at the repo root — any
Claude Code session opened in this directory picks it up automatically.

**Read-only tools** (safe to call freely):
- `list_channels` — the trusted channels configured in `sources.config`
- `search_transcripts` / `search_canon_facts` — semantic search over ingested data
- `get_video_transcript` — full transcript for an already-ingested video
- `list_recent_videos` — recently ingested videos for one channel
- `check_video_available` — checks a video URL/ID actually exists and is public
  (catches deleted/private videos and bad IDs *before* attempting to transcribe them)
- `check_channel_for_new_videos` — metadata-only scan of a channel's recent
  uploads vs. what's already ingested

**Write tool:**
- `ingest_channel_videos` — actually fetches transcripts, chunks, extracts
  canon facts, and embeds into ChromaDB. Deliberately separate from the check
  tool above so new videos are reviewed before the heavier fetch runs.

Scope: channel tools currently only work on channels already listed in
`sources.config` (the trusted-channel list) — this is intentional for now.
Arbitrary/ad-hoc channel or single-video-by-URL ingestion isn't implemented yet.

## Adding New Channels

To add new channels to your configuration:

1. Edit your `sources.config` file (or the config file you're using)
2. Add a new entry to the `sources` array:
```json
{
  "name": "new_channel",
  "channel_name": "New Channel Name",
  "channel_id": null
}
```
3. Restart the processor (or wait for the next scheduled run)

The processor will automatically:
- Resolve the channel ID from the channel name
- Create per-channel collections in ChromaDB
- Generate separate JSONL files and cache files

## Channel Name Resolution

The tool can resolve channel IDs from:
- Channel display names (e.g., "Sci-Fi Lore Vault")
- Usernames (e.g., "@username")
- Custom URLs (e.g., "youtube.com/@username")
- Direct channel IDs (if provided in config)

## Limitations

- Daily cap resets at midnight UTC
- Requires transcripts to be available on YouTube
- Rate limited by YouTube API quotas
- ChromaDB requires sentence-transformers model download on first run
- Container images can be large due to ML dependencies (~2GB+)

## Troubleshooting

**"Could not resolve channel ID"**
- Verify the channel name is correct
- Try using the channel ID directly in config
- Check that the channel exists and is public

**"YouTube API key required"**
- Ensure YT_API_KEY environment variable is set
- Or pass --api-key argument

**"Daily cap already reached"**
- Normal behavior - processor skips if cap is reached today
- Daily cap resets at midnight UTC
- Processor tracks by date in cache (fetched_at or last_attempt_at)

**"IP Blocked" errors**
- Detected automatically and marked as "blocked" status
- Videos will be retried on next run (after fresh videos)
- Consider using VPN or waiting before retry

**Rate limiting errors**
- Increase `sleep_s` in config
- Check YouTube API quota limits
- Process fewer videos per day

**Docker volume permissions**
- Ensure Docker has permission to write to mounted volumes
- On Linux, you may need to adjust file permissions: `chmod -R 777 data/`

**Cloud Run timeout**
- Increase timeout: `--timeout 3600`
- Process fewer videos per run
- Use Cloud Scheduler for scheduled execution instead of long-running containers

## Development

### Setup Development Environment

```bash
# Clone repository
git clone <repository-url>
cd youtube-transcript-processor

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install in development mode
pip install -e .

# Install development dependencies (if any)
pip install -r requirements-dev.txt  # If exists
```

### Running Tests

```bash
# Add tests when available
pytest
```

## License

MIT
