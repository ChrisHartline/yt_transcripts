"""
Command-line interface for YouTube Transcript Processor
"""
import argparse
import logging
import sys

from .processor import YouTubeChannelProcessor

logger = logging.getLogger(__name__)


def main():
    """Main entry point for CLI"""
    parser = argparse.ArgumentParser(
        description="YouTube Channel Transcript Processor",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run once immediately
  yt-processor --run-once

  # Run with custom config file
  yt-processor --config /path/to/config.json --run-once

  # Run scheduled (default)
  yt-processor

Environment Variables:
  YT_API_KEY          YouTube Data API v3 key (required)
  CONFIG_PATH         Path to configuration file (default: /app/config/sources.config)
  OUTPUT_DIR          Output directory for JSONL files (default: /app/data/output)
  CACHE_DIR           Cache directory (default: /app/data/cache)
  CHROMA_DIR          ChromaDB storage directory (default: /app/data/chromadb)
  EMBED_MODEL         Embedding model name (default: all-MiniLM-L6-v2)
  SHARED_COLLECTIONS  Use shared collections (default: false)
  RAW_COLLECTION      Raw chunks collection name (default: raw_chunks)
  CANON_COLLECTION    Canon facts collection name (default: canon_facts)
        """
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Path to configuration file (default: from CONFIG_PATH env or /app/config/sources.config)"
    )
    parser.add_argument(
        "--run-once",
        action="store_true",
        help="Run once immediately instead of scheduling"
    )
    parser.add_argument(
        "--api-key",
        help="YouTube API key (or set YT_API_KEY env var)"
    )
    
    args = parser.parse_args()
    
    try:
        processor = YouTubeChannelProcessor(
            config_path=args.config,
            yt_api_key=args.api_key
        )
        
        if args.run_once:
            processor.run_scheduled()
        else:
            processor.start_scheduler()
    
    except KeyboardInterrupt:
        logger.info("Shutting down...")
        sys.exit(0)
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
