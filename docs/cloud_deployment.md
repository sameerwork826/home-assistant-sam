# Cloud Deployment and Hosting Guide

The Cloud Command Broker (`cloud/app.py`) is a standard ASGI FastAPI service that supports async REST webhooks and persistent WebSockets.

---

## 1. Hosting Architecture Comparison and Recurring Costs

Amazon Alexa requires a publicly reachable **HTTPS** endpoint with a valid SSL certificate from a trusted Certificate Authority.

| Provider / Method | Pricing Tier | WebSocket Support | Monthly Cost | Ideal For |
| :--- | :--- | :--- | :--- | :--- |
| **Cloudflare Tunnel (`cloudflared`)** | Free | Yes (Native WSS) | **$0.00 / month** | Running the broker locally or on a home server with zero port forwarding |
| **Render.com** | Hobby / Free Tier | Yes (Native WSS) | **$0.00 - $7.00 / mo** | Easiest cloud deployment via Git repository |
| **Railway.app** | Hobby Tier ($5 credit) | Yes (Native WSS) | **~$3.00 - $5.00 / mo** | Fast single-click Docker container deployment |
| **Fly.io** | Hobby Tier | Yes (Native WSS) | **$0.00 - $3.00 / mo** | Global edge container hosting |
| **AWS Lightsail** | 512MB RAM / 1 vCPU | Yes (Native WSS) | **$3.50 / month** | Fully dedicated Linux VPS with static IPv4 |

*Sources: Render Pricing (render.com/pricing), Railway Pricing (railway.app/pricing), AWS Lightsail Pricing (aws.amazon.com/lightsail/pricing), Cloudflare Zero Trust (cloudflare.com/products/tunnel).*

---

## 2. Option A: Zero-Cost Local Hosting with Cloudflare Tunnel (Recommended for Testing)

If you do not want to deploy to a third-party cloud provider, you can run the broker on your Windows PC and expose it securely via **Cloudflare Tunnel**:
1. Download `cloudflared` from [Cloudflare](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/).
2. Run your local broker:
   ```powershell
   .venv\Scripts\python.exe -m uvicorn cloud.app:app --port 8000
   ```
3. In another terminal, run:
   ```powershell
   cloudflared tunnel --url http://localhost:8000
   ```
4. Cloudflare outputs a free public HTTPS address (e.g. `https://random-words.trycloudflare.com`).
5. Enter this URL in the Alexa Developer Console: `https://random-words.trycloudflare.com/alexa`.
6. Set `BROKER_API_URL` and `BROKER_WS_URL` in your `.env`.

---

## 3. Option B: Deployment to Render.com

Render natively supports WebSockets and custom domains:

1. Push this repository to GitHub or GitLab.
2. Sign in to [Render.com](https://render.com/) and click **New +** > **Web Service**.
3. Select your repository.
4. Configure service settings:
   * **Name**: `alexa-windows-broker`
   * **Environment**: `Python 3`
   * **Build Command**: `pip install -r requirements.txt`
   * **Start Command**: `uvicorn cloud.app:app --host 0.0.0.0 --port $PORT`
   * **Instance Type**: `Free` or `Starter` ($7/mo keeps the service continuously awake).
5. In the **Environment Variables** section, add:
   * `AGENT_AUTH_TOKEN`: a private, cryptographically random token of at least 32 characters. Configure the exact same token in the Windows Agent's private `.env`.
   * `ALEXA_SKILL_ID`: the exact Skill ID from the Alexa Developer Console.
   * `ALEXA_VERIFY_SIGNATURE`: `true` (required; the service refuses to start if set to `false`).
   * `DASHBOARD_USERNAME`: a unique username (the default `admin` is rejected).
   * `DASHBOARD_PASSWORD`: a private password of at least 16 characters.
   * `DATABASE_URL`: optional for first startup; see the SQLite persistence note below before relying on command history.
6. Click **Deploy Web Service**.
7. Once deployed, copy your Render URL (e.g. `https://alexa-windows-broker.onrender.com`).
8. In the Alexa Developer Console, enter: `https://alexa-windows-broker.onrender.com/alexa`.

### Render Configuration Safety

The checked-in Render blueprint contains development settings for values that must be private or enabled for production. Do not rely on those values. Set or verify the security variables above in the Render dashboard before deploying. The application fails closed if required credentials are missing, use known development defaults, or signature verification is disabled. A future blueprint sync must not reapply the development values.

### SQLite Persistence

The broker currently uses SQLite only; it does not implement a PostgreSQL driver. If `DATABASE_URL` is unset, it writes to a SQLite file in the service's working directory. Render's standard service filesystem is not persistent across all restarts and deploys. For durable history, attach a Render persistent disk and set `DATABASE_URL` to a SQLite path on its mount, for example `sqlite:////var/data/command_broker.db` when the disk is mounted at `/var/data`. Do not set a PostgreSQL URL until a PostgreSQL database adapter is implemented.

---

## 4. Option C: Deployment with Docker (AWS Lightsail, Railway, DigitalOcean)

The repository includes a ready-to-use `Dockerfile`.

1. Build the Docker container:
   ```bash
   docker build -t alexa-windows-broker .
   ```
2. Run the container:
   ```bash
   docker run -d \
     -p 8000:8000 \
     --name alexa-broker \
     -e AGENT_AUTH_TOKEN="$AGENT_AUTH_TOKEN" \
     -e ALEXA_SKILL_ID="$ALEXA_SKILL_ID" \
     -e ALEXA_VERIFY_SIGNATURE="true" \
     -e DASHBOARD_USERNAME="$DASHBOARD_USERNAME" \
     -e DASHBOARD_PASSWORD="$DASHBOARD_PASSWORD" \
     -e DATABASE_URL="$DATABASE_URL" \
     alexa-windows-broker
   ```
   Supply these values through your deployment secret manager; do not put production credentials in shell history or source control. `DATABASE_URL` must be a SQLite path unless a database adapter is added.
3. Use a reverse proxy (Caddy, Nginx, or AWS Application Load Balancer) with a Let's Encrypt SSL certificate for HTTPS termination.
