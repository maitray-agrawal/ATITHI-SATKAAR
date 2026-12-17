# ATITHI-SATKAAR (अतिथि-सत्कार) — Deployment & Operations Guide

**Repository & Stack Name:** `atithi-satkaar`  
**Infrastructure Template:** [`infra/template.yaml`](../infra/template.yaml)

---

## 1. Pre-Deployment Checklist (Approval Required Before Deploying)

> **Important:** Per project rules, no AWS resources have been deployed and no paid resources have been created. Before running `sam deploy`, review and approve the target account, region, resources, and estimated costs below.

| Field | Value / Status |
|---|---|
| **AWS Account** | *Not yet queried* — `aws` CLI is not installed in this environment. Run `aws sts get-caller-identity` after installing AWS CLI v2. |
| **Target Region** | `ap-south-1` (Mumbai) default in `backend/app/config.py` (override via `--region` in `sam deploy`). |
| **SAM Stack Name** | `atithi-satkaar` |

### Cloud Resources Defined in `infra/template.yaml`
1. **Amazon API Gateway HTTP API (`AtithiSatkaarHttpApi`):**
   - Stage `prod`, CORS enabled, Cognito JWT Authorizer (`AtithiSatkaarCognitoJwt`).
   - Open routes `GET /health` and `GET /api/health` (`Authorizer: NONE`), authenticated proxy `/api/{proxy+}`.
   - Throttling: `ThrottlingBurstLimit: 50`, `ThrottlingRateLimit: 25`.
   - Structured JSON access logs to `/aws/httpapi/atithi-satkaar` (14-day retention).
2. **AWS Lambda Container Image (`AtithiSatkaarApiFunction`):**
   - Image built from `backend/Dockerfile` (`public.ecr.aws/lambda/python:3.12`, `Mangum` ASGI adapter).
   - **Memory:** `2048 MB`, **Timeout:** `29 s`, **Architecture:** `x86_64`.
   - Structured JSON logs (`LogFormat: JSON`) to `/aws/lambda/atithi-satkaar-api` (14-day retention).
3. **Amazon ECR Repository:** Auto-created by `sam deploy --resolve-image-repos` to host the `atithi-satkaar` Lambda container image.
4. **Amazon DynamoDB Table (`AtithiSatkaarStateTable`):**
   - Name: `atithi-satkaar-state`, `PAY_PER_REQUEST` billing, composite key `PK` (`S`, HASH) and `SK` (`S`, RANGE), Point-in-Time Recovery enabled.
5. **Amazon Cognito (`AtithiSatkaarUserPool`, `AtithiSatkaarPlannerGroup`, `AtithiSatkaarUserPoolClient`, `AtithiSatkaarUserPoolDomain`):**
   - Email sign-in + `planner` group for single-guest unlock authorization.
6. **Amazon CloudWatch Dashboard (`AtithiSatkaarDashboard`):**
   - Tracks Lambda p95 duration, invocations, errors, and HTTP API 4xx/5xx counts.
7. **AWS Amplify Hosting (`amplify.yml`):**
   - Serves the `frontend/` React + TypeScript + Vite bundle.

### Estimated Likely AWS Cost (Sandbox / Hackathon Demo Traffic)
Actual billing depends on traffic and AWS account free-tier eligibility:
- **API Gateway HTTP API:** ~$1.00 per million requests (1M free/month for first 12 months on new accounts).
- **AWS Lambda (2048 MB, x86_64):** ~$0.0000333334 per GB-second (~$0.0000667 per second of 2048 MB execution; 400,000 GB-seconds/month Always Free tier).
- **Amazon ECR:** ~$0.10 per GB-month for container image storage (500 MB/month free for 12 months).
- **Amazon DynamoDB (`PAY_PER_REQUEST` + PITR):** ~$1.25/million write request units, ~$0.25/million read request units (25 GB storage Always Free tier; PITR adds ~$0.20/GB-month).
- **Amazon Cognito:** 50,000 MAUs/month free on Essentials/Lite tiers.
- **Amazon CloudWatch Logs & Dashboard:** 5 GB log ingestion free/month; up to 3 dashboards with <=50 metrics free/month.
- **AWS Amplify Hosting:** ~$0.01/build minute and ~$0.15/GB served (1,000 build mins & 15 GB/month free for 12 months).

For low-volume hackathon testing (<1,000 solves, <50 MB stored), total cost is typically **< $1–$3/month** (mostly ECR storage beyond free tier + CloudWatch/PITR pennies).

---

## 2. Local Run with Docker & Telemetry Recording

> **Environment Note:** During verification in this workspace, the Docker Desktop Linux engine daemon was not running (`//./pipe/dockerDesktopLinuxEngine` unavailable), so image build and container runtime metrics below must be captured once Docker Desktop is started.

### Build the Lambda Container Image
```powershell
docker build -t atithi-satkaar-backend:latest ./backend
docker images atithi-satkaar-backend:latest --format "table {{.Repository}}\t{{.Tag}}\t{{.Size}}"
```

### Option A: Run FastAPI Locally Inside Docker (for Frontend `/health` & API)
```powershell
docker run --rm -p 8000:8000 `
  -e STORAGE_BACKEND=local `
  -e AUTH_MODE=local `
  --entrypoint python `
  atithi-satkaar-backend:latest `
  -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Then verify:
```powershell
curl.exe http://localhost:8000/health
```
And start the frontend (`cd frontend; npm run dev`) so the UI queries `/health` and `/api/*`.

### Option B: Run via AWS Lambda Runtime Interface Emulator (Cold Start & Memory Check)
```powershell
docker run --rm -p 9000:8080 `
  -e STORAGE_BACKEND=local `
  -e AUTH_MODE=local `
  atithi-satkaar-backend:latest
```
Invoke `GET /health` through the RIE HTTP API v2 event payload:
```powershell
curl.exe -X POST "http://localhost:9000/2015-03-31/functions/function/invocations" `
  -H "Content-Type: application/json" `
  -d '{"version":"2.0","routeKey":"GET /health","rawPath":"/health","headers":{},"requestContext":{"http":{"method":"GET","path":"/health"}}}'
```

### Observed Runtime Telemetry Table
*(Fill in after running Docker Desktop / AWS Lambda deployment — never fabricate values.)*

| Metric | Value | Source |
|---|---|---|
| **Docker Image Size** | *Pending Docker daemon start* | `docker images atithi-satkaar-backend:latest` |
| **Lambda Cold Start (`Init Duration`)** | *Pending AWS Lambda / RIE run* | CloudWatch `REPORT` log line |
| **Lambda Max Memory Used (`Max Memory Used`)** | *Pending AWS Lambda / RIE run* | CloudWatch `REPORT` log line (`2048 MB` configured) |
| **Local `GET /health` OR-Tools Check** | Tested in `pytest` (`OPTIMAL`, `objective=2`, `x=1`) | `backend/tests/test_api.py` |

---

## 3. DynamoDB `(PK, SK)` Write & Read Verification

Run the unit stub test locally:
```powershell
cd backend
.venv\Scripts\python.exe -m pytest tests/test_dynamodb.py -v
```
After deployment (or with DynamoDB Local via `DYNAMODB_ENDPOINT_URL`), verify live `PK`/`SK` round-trip by pointing `DYNAMODB_TABLE_NAME=atithi-satkaar-state` and `STORAGE_BACKEND=dynamodb`.

---

## 4. Deploy Commands (After Approval)
```powershell
# 1. Verify AWS identity and region
aws sts get-caller-identity

# 2. Build & deploy SAM stack (container image -> ECR, HTTP API, Lambda, DynamoDB, Cognito, CloudWatch)
cd infra
sam build
sam deploy --guided --stack-name atithi-satkaar
```
