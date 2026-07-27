# Deployment Guide

This guide covers deploying the YouTube Transcript Processor to various platforms.

## Local Development

### Install as Package

```bash
pip install -e .
yt-processor --run-once
```

### Run with Docker Locally

```bash
# Build image
docker build -t youtube-transcript-processor .

# Run once
docker run --rm \
  -e YT_API_KEY="your_key" \
  -v $(pwd)/config:/app/config \
  -v $(pwd)/data:/app/data \
  youtube-transcript-processor

# Run scheduled (background)
docker run -d --name yt-processor \
  -e YT_API_KEY="your_key" \
  -v $(pwd)/config:/app/config \
  -v $(pwd)/data:/app/data \
  youtube-transcript-processor yt-processor
```

## GCP Cloud Run Deployment

### Prerequisites

1. Google Cloud Project with billing enabled
2. Cloud Run API enabled
3. Container Registry API enabled
4. Docker installed locally

### Step 1: Set Environment Variables

```bash
export PROJECT_ID=your-gcp-project-id
export REGION=us-central1
export YT_API_KEY=your_youtube_api_key
```

### Step 2: Build and Push Image

```bash
# Authenticate Docker
gcloud auth configure-docker

# Build and push
docker build -t gcr.io/$PROJECT_ID/youtube-transcript-processor .
docker push gcr.io/$PROJECT_ID/youtube-transcript-processor
```

### Step 3: Deploy to Cloud Run

#### Option A: Using gcloud CLI

```bash
gcloud run deploy youtube-transcript-processor \
  --image gcr.io/$PROJECT_ID/youtube-transcript-processor \
  --platform managed \
  --region $REGION \
  --set-env-vars YT_API_KEY="$YT_API_KEY" \
  --set-env-vars CONFIG_PATH=/app/config/sources.config \
  --memory 2Gi \
  --timeout 3600 \
  --max-instances 1 \
  --no-allow-unauthenticated
```

#### Option B: Using Cloud Build

```bash
gcloud builds submit --config=cloudbuild.yaml
```

**Note**: You'll need to set the `YT_API_KEY` secret in Cloud Build or use Secret Manager.

### Step 4: Configure Storage for Data Persistence

Cloud Run is stateless. For persistent storage, you have several options:

#### Option A: Cloud Storage + Init Container (Recommended)

1. Create a Cloud Storage bucket:
```bash
gsutil mb gs://$PROJECT_ID-yt-processor-data
```

2. Mount the bucket as a volume (requires Cloud Run with volumes support):
```bash
gcloud run services update youtube-transcript-processor \
  --add-volume name=yt-data,type=cloud-storage,bucket=$PROJECT_ID-yt-processor-data \
  --add-volume-mount volume=yt-data,mount-path=/app/data
```

#### Option B: Use Cloud SQL or Firestore

Modify the code to use Cloud SQL or Firestore for ChromaDB storage instead of local files.

#### Option C: Periodic Sync to Cloud Storage

Create a cron job that syncs local data to Cloud Storage periodically.

### Step 5: Set Up Scheduled Execution

Use Cloud Scheduler to trigger the Cloud Run service:

```bash
# Get the service URL
SERVICE_URL=$(gcloud run services describe youtube-transcript-processor \
  --region $REGION --format 'value(status.url)')

# Create a service account for Cloud Scheduler
gcloud iam service-accounts create cloud-scheduler-sa \
  --display-name "Cloud Scheduler Service Account"

# Grant permission to invoke Cloud Run
gcloud run services add-iam-policy-binding youtube-transcript-processor \
  --region $REGION \
  --member "serviceAccount:cloud-scheduler-sa@$PROJECT_ID.iam.gserviceaccount.com" \
  --role "roles/run.invoker"

# Create Cloud Scheduler job (runs daily at 8:20 AM)
gcloud scheduler jobs create http youtube-transcript-processor-daily \
  --location $REGION \
  --schedule "20 8 * * *" \
  --uri "$SERVICE_URL" \
  --http-method POST \
  --oidc-service-account-email cloud-scheduler-sa@$PROJECT_ID.iam.gserviceaccount.com \
  --time-zone "America/Los_Angeles"
```

### Step 6: Configure Secrets (Recommended)

Store the YouTube API key in Secret Manager:

```bash
# Create secret
echo -n "$YT_API_KEY" | gcloud secrets create yt-api-key --data-file=-

# Grant Cloud Run access
gcloud secrets add-iam-policy-binding yt-api-key \
  --member "serviceAccount:PROJECT_NUMBER-compute@developer.gserviceaccount.com" \
  --role "roles/secretmanager.secretAccessor"

# Update Cloud Run to use secret
gcloud run services update youtube-transcript-processor \
  --region $REGION \
  --update-secrets YT_API_KEY=yt-api-key:latest
```

## Configuration Management

### Option 1: Bake Config into Image

Create a custom Dockerfile that includes your config:

```dockerfile
FROM python:3.11-slim
# ... existing Dockerfile ...
COPY config/sources.config /app/config/sources.config
```

### Option 2: Use Cloud Storage

Store config in Cloud Storage and download at startup, or mount as volume.

### Option 3: Use Environment Variables

Convert config to environment variables (requires code changes).

## Monitoring and Logging

View logs:
```bash
gcloud run services logs read youtube-transcript-processor --region $REGION
```

Set up alerts:
```bash
# Create alert policy for errors
gcloud alpha monitoring policies create \
  --notification-channels=CHANNEL_ID \
  --display-name="YT Processor Errors" \
  --condition-display-name="Error rate high" \
  --condition-threshold-value=1 \
  --condition-threshold-duration=300s
```

## Cost Optimization

- Use Cloud Run's pay-per-use model (only pay when running)
- Set `--max-instances 1` to prevent scaling
- Use Cloud Scheduler for scheduled execution instead of long-running containers
- Consider using Cloud Functions for simpler use cases
- Use Cloud Storage lifecycle policies to archive old data

## Troubleshooting

**Container fails to start:**
- Check logs: `gcloud run services logs read youtube-transcript-processor --region $REGION`
- Verify environment variables are set correctly
- Check that config file exists and is valid JSON

**Out of memory:**
- Increase memory: `--memory 4Gi`
- Process fewer videos per run

**Timeout errors:**
- Increase timeout: `--timeout 7200`
- Reduce `max_results_per_channel_scan` in config

**Permission errors:**
- Verify service account has necessary permissions
- Check IAM bindings for Cloud Run service
