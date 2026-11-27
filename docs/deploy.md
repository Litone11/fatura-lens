# Deploying FaturaLens on a cloud VM

This guide deploys the full stack (Postgres, Redis, API, worker, review UI) behind
[Caddy](https://caddyserver.com/) with automatic HTTPS on a single VM.

## 1. Server

* Ubuntu 24.04 LTS, **≥ 4 vCPU / 8 GB RAM** (Docling's layout + OCR models run on CPU and
  use ~2-3 GB per worker), 40 GB disk.
* A domain with two DNS `A` records pointing to the VM: `fatura.example.com` (UI) and
  `api.fatura.example.com` (API).
* Firewall: allow 22, 80 and 443 only.

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER   # log out and back in
```

## 2. Code and configuration

```bash
sudo mkdir -p /opt/fatura-lens && sudo chown $USER /opt/fatura-lens
git clone https://github.com/Litone11/fatura-lens.git /opt/fatura-lens
cd /opt/fatura-lens
cp .env.example .env
```

Edit `.env`:

| Variable | Value |
|---|---|
| `DOMAIN` | `fatura.example.com` |
| `POSTGRES_PASSWORD` | a long random string (`openssl rand -hex 24`) |
| `API_KEY` | a long random string — clients send it as `X-API-Key` |
| `ANTHROPIC_API_KEY` | your LLM API key |
| `UI_USER` / `UI_PASSWORD_HASH` | login for the review UI; hash with `docker run --rm caddy:2 caddy hash-password --plaintext '…'` (escape `$` as `$$`) |
| `WEBHOOK_URL` / `WEBHOOK_SECRET` | optional ERP webhook |

## 3. Start

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
curl -H "X-API-Key: $API_KEY" https://api.fatura.example.com/stats
```

Migrations run automatically when the `api` container starts. Scale workers with
`--scale worker=2` if the queue grows (each needs ~3 GB RAM).

## 4. Backups

```bash
sudo crontab -e
# 30 3 * * * /opt/fatura-lens/scripts/backup.sh >> /var/log/fatura-backup.log 2>&1
```

Restore: `docker compose … exec -T db pg_restore -U fatura -d fatura --clean < db-….dump`
and extract `storage-….tar.gz` into `/opt/fatura-lens/storage`.

## 5. Updates

```bash
git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

## Webhook verification (ERP side)

Each approved invoice is POSTed as JSON with headers `X-FaturaLens-Event`,
`X-FaturaLens-Delivery` and `X-FaturaLens-Signature: sha256=<hex>`, where the signature is
the HMAC-SHA256 of the raw body with `WEBHOOK_SECRET`:

```python
import hashlib, hmac

expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
assert hmac.compare_digest(expected, request.headers["X-FaturaLens-Signature"])
```

Failed deliveries are retried 5 times with backoff (10 s → 30 min) and every attempt is
recorded in the `webhook_deliveries` table.
