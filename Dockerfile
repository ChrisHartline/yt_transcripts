# syntax=docker/dockerfile:1
# Use Python 3.11 slim image as base
# First build can take 15–30+ min: sentence-transformers + PyTorch are large.
# Use: DOCKER_BUILDKIT=1 docker build ... so pip cache is reused on later builds.
FROM python:3.11-slim

LABEL maintainer="youtube-transcript-processor"
LABEL description="YouTube channel transcript processor with ChromaDB"
LABEL name="yt_transcripts"

WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .

# Install CPU-only PyTorch first (smaller/faster than CUDA). Then other deps won't pull CUDA wheels.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

# Use BuildKit cache mount so pip downloads are reused on next build (much faster)
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir -r requirements.txt

# Copy package source
COPY src/ ./src/
COPY setup.py .

# Install our package (fast; no heavy deps)
RUN pip install --no-cache-dir -e .

# Create directories for data persistence
RUN mkdir -p /app/data/output /app/data/cache /app/data/chromadb /app/config

# Set default environment variables
ENV CONFIG_PATH=/app/config/sources.config
ENV OUTPUT_DIR=/app/data/output
ENV CACHE_DIR=/app/data/cache
ENV CHROMA_DIR=/app/data/chromadb

# Default command: run once
CMD ["yt-processor", "--run-once"]
