# Deployment guide

Two supported ways to run MedNexus in production:

1. **Directly on a Linux host** (systemd + nginx + PostgreSQL), described below. No container
   runtime needed.
2. **Containers**: `docker-compose.yml` runs PostgreSQL, the API and the nginx-served web app
   (`docker compose up -d --build`). Use it if your platform runs OCI containers.

Both use the same environment variables.

## 1. Production checklist

- [ ] PostgreSQL 14+ database and a dedicated user (never SQLite in production).
- [ ] `SECRET_KEY`: 64+ random characters. `python -c "import secrets; print(secrets.token_urlsafe(64))"`
- [ ] `ENVIRONMENT=production`, `DEBUG=false`, `AUTO_CREATE_TABLES=false`
- [ ] `ALLOWED_ORIGINS=https://your.domain`, `ALLOWED_HOSTS=your.domain`
- [ ] `FRONTEND_URL=https://your.domain` (used in password-reset and verification emails)
- [ ] TLS terminates in front of the app (nginx, a load balancer, or your platform).
- [ ] `SAMBANOVA_API_KEY` set; rotate any key that was ever committed or shared.
- [ ] `SMTP_*` set, otherwise password reset and email verification cannot send mail.
- [ ] Knowledge base index copied to `storage/chroma_db` (see section 5).
- [ ] Backups configured for PostgreSQL and the upload directory (section 6).
- [ ] First administrator created with `python -m app.cli create-superuser`.

The API **refuses to start** in production with a weak `SECRET_KEY`, `DEBUG` on,
wildcard origins/hosts, or a SQLite database.

## 2. Host setup (Ubuntu example)

```bash
sudo apt install python3.11 python3.11-venv nginx postgresql libgomp1
sudo useradd --system --create-home --home-dir /srv/mednexus mednexus

# Database
sudo -u postgres psql -c "CREATE USER mednexus WITH PASSWORD '<strong-password>';"
sudo -u postgres psql -c "CREATE DATABASE mednexus OWNER mednexus;"

# Code and Python environment
sudo -u mednexus git clone <repo-url> /srv/mednexus/app
cd /srv/mednexus/app
sudo -u mednexus python3.11 -m venv /srv/mednexus/venv
sudo -u mednexus /srv/mednexus/venv/bin/pip install -r backend/requirements.txt
# AI stack; CPU-only torch keeps the install ~2 GB smaller:
sudo -u mednexus /srv/mednexus/venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.2.0"
sudo -u mednexus /srv/mednexus/venv/bin/pip install -r requirements-kb.txt
```

### Environment file `/etc/mednexus/backend.env` (mode 600, owner root)

```ini
ENVIRONMENT=production
DEBUG=false
DATABASE_URL=postgresql+asyncpg://mednexus:<strong-password>@127.0.0.1:5432/mednexus
AUTO_CREATE_TABLES=false
SECRET_KEY=<64+ random characters>
ALLOWED_ORIGINS=https://your.domain
ALLOWED_HOSTS=your.domain,127.0.0.1,localhost
FRONTEND_URL=https://your.domain
UPLOAD_DIR=/var/lib/mednexus/uploads
SAMBANOVA_API_KEY=<key>
SMTP_HOST=smtp.example.com
SMTP_USER=<user>
SMTP_PASSWORD=<password>
SMTP_FROM=MedNexus <no-reply@your.domain>
LOG_FORMAT=json
```

```bash
sudo install -d -o mednexus -g mednexus /var/lib/mednexus/uploads /srv/mednexus/app/storage
```

### Migrations and first admin

```bash
cd /srv/mednexus/app/backend
sudo -u mednexus env $(cat /etc/mednexus/backend.env | xargs) /srv/mednexus/venv/bin/alembic upgrade head
sudo -u mednexus env $(cat /etc/mednexus/backend.env | xargs) \
  /srv/mednexus/venv/bin/python -m app.cli create-superuser --email admin@your.domain
```

Existing database created before Alembic was introduced (tables exist, no `alembic_version`)?
Start the app once with `AUTO_CREATE_TABLES=true` so the new `user_settings` table is created,
then run `alembic stamp 0001` and `alembic upgrade head` (revision 0002 only tags existing
document rows as `document` or `report`). Back up first.

### systemd unit `/etc/systemd/system/mednexus.service`

```ini
[Unit]
Description=MedNexus API
After=network.target postgresql.service

[Service]
User=mednexus
WorkingDirectory=/srv/mednexus/app/backend
EnvironmentFile=/etc/mednexus/backend.env
ExecStart=/srv/mednexus/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 \
          --proxy-headers --forwarded-allow-ips=127.0.0.1
Restart=on-failure
RestartSec=3
# Hardening
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/var/lib/mednexus /srv/mednexus/app/storage /srv/mednexus/app/backend/storage

[Install]
WantedBy=multi-user.target
```

Run **one** uvicorn worker per host process: the embedding model and vector index load per
process. Scale by running more instances behind the proxy.

```bash
sudo systemctl enable --now mednexus
curl -fsS http://127.0.0.1:8000/ready        # {"status":"ready", ...}
```

## 3. Web app and nginx

```bash
cd frontend && npm ci && npm run build
sudo rsync -a --delete dist/ /var/www/mednexus/
```

Use `frontend/nginx.conf` as the starting point for the site. For a host install, replace
`proxy_pass http://backend:8000;` with `http://127.0.0.1:8000;`, copy `frontend/proxy_params.inc`
next to it, change `listen 8080` to your TLS listener, and keep the security headers
(especially the Content-Security-Policy, which limits the impact of any XSS because tokens live
in the browser's `localStorage`). Add `Strict-Transport-Security` once TLS works.

## 4. Updating

```bash
cd /srv/mednexus/app && sudo -u mednexus git pull
sudo -u mednexus /srv/mednexus/venv/bin/pip install -r backend/requirements.txt
cd backend && sudo -u mednexus env $(cat /etc/mednexus/backend.env | xargs) /srv/mednexus/venv/bin/alembic upgrade head
sudo systemctl restart mednexus
# rebuild and rsync the frontend as in section 3
```

Take a database backup before every `alembic upgrade`.

## 5. Knowledge base index

The vector index is generated data and is not in git. Either copy a verified
`storage/chroma_db/` directory to the server, or build it there:

```bash
cd /srv/mednexus/app
/srv/mednexus/venv/bin/python scripts/cli/main.py init
/srv/mednexus/venv/bin/python scripts/cli/main.py download --help   # sources: config/sources.yaml
```

The embedding model named in `config/embedding.yaml` is downloaded on first use; the server
needs outbound access to the model host once, or a pre-populated `HF_HOME` cache.
Never change the embedding model without re-indexing: query and document vectors must come
from the same model.

## 6. Backups

| Data | Where | How |
|------|-------|-----|
| Users, chats, reports | PostgreSQL | `pg_dump -Fc mednexus` daily, keep off-host |
| Uploaded files | `UPLOAD_DIR` | filesystem snapshot or `rsync` |
| Vector index | `storage/chroma_db` | rebuildable; copy after large re-indexing |
| Chat session memory | `backend/storage/sessions` | optional; conversation history is also in PostgreSQL |

Test a restore at least once. Uploaded medical documents are sensitive: encrypt backups and
restrict access.

## 7. Monitoring and operations

- `GET /live` liveness, `GET /ready` readiness (checks the database; 503 when it is down).
- Logs are JSON on stdout (`LOG_FORMAT=json`); every response carries `X-Request-ID`, and
  error bodies repeat it so a user report can be matched to a log line.
- Admin → logs lists authenticated API calls with status and latency.
- Rate limits are per client IP. Behind a proxy, pass `--proxy-headers` to uvicorn and make
  sure the proxy **overwrites** `X-Forwarded-For` (the shipped nginx config does).
- Rotate `SECRET_KEY` by changing it and restarting; all users must sign in again.

## 8. Health data and compliance

MedNexus stores personal health information. Before real patients use it, decide how you meet
the legal requirements that apply to you (for example HIPAA or GDPR): data processing
agreements with your hosting and LLM providers, retention and deletion policy, audit logging,
encryption at rest, and breach procedures. Report text is sent to the SambaNova API for
analysis and chat; confirm that is acceptable for your data.
