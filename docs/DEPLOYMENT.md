# Deployment

ApplyPilot runs on Kubernetes (k3s) on a single always-free Oracle Cloud Ampere VM.

```text
Traefik (HTTPS) -> api (FastAPI + React) -> Redis queue -> dispatcher -> one Job per application
                          |                                               |
                          +------------- Supabase PostgreSQL -------------+
                                  persistent volume: one Chromium profile per user
```

## 1. Create the server

In Oracle Cloud, create an **Always Free** instance: shape `VM.Standard.A1.Flex` (4 OCPU, 24 GB),
image Ubuntu 24.04, with your SSH public key and a public IPv4 address. In the subnet's security
list, allow inbound TCP 80 and 443.

The hostname can be `applypilot.<server-ip>.sslip.io`, which needs no domain purchase.

## 2. Install the cluster

```sh
scp -r deploy ubuntu@SERVER_IP:
ssh ubuntu@SERVER_IP ./deploy/setup-server.sh
```

## 3. Create the secret

On the server, write `applypilot.env` (mode 600), create the secret, then delete the file:

```text
SUPABASE_URL=https://PROJECT.supabase.co
SUPABASE_PUBLISHABLE_KEY=PUBLIC_KEY
DATABASE_URL=PRIVATE_SESSION_POOLER_URI
AUTH_REQUIRED=1
GROQ_API_KEY=FREE_PLAN_KEY
CONTENT_MODE=groq
REDIS_URL=redis://redis:6379/0
JOB_AGENTS_DATA_DIR=/app/runtime
```

```sh
sudo k3s kubectl -n applypilot create secret generic applypilot-env --from-env-file=applypilot.env
rm applypilot.env
```

Add `APPLY_DRY_RUN=1` to fill and verify real forms without submitting them.
Never set `ALLOW_LOCAL_APPLY` on a public server: it lets signed-out visitors apply.

## 4. Deploy from GitHub

In the repository's Actions settings:

| Kind | Name | Value |
| --- | --- | --- |
| Variable | `DEPLOY_HOST` | server IP |
| Variable | `DEPLOY_HOSTNAME` | `applypilot.SERVER_IP.sslip.io` |
| Variable | `DEPLOY_KNOWN_HOSTS` | output of `ssh-keyscan SERVER_IP` |
| Secret | `DEPLOY_SSH_KEY` | private key of a deploy-only key pair authorised on the server |

Every push to `main` builds an ARM image, publishes it to GitHub Container Registry, and rolls it
out. Make the container package public after the first build so the cluster can pull it.

Then point the Supabase and Google redirect URLs at the new hostname
([account setup](ACCOUNTS_SETUP.md)).

## Operating it

| Setting | Default | Meaning |
| --- | --- | --- |
| `PACE_MIN_SECONDS`, `PACE_MAX_SECONDS` | 90, 240 | random gap between one user's submissions |
| `PER_SITE_CONCURRENCY` | 2 | simultaneous applications per ATS |
| `MAX_WORKERS` | 2 | browser Jobs running at once |
| `TAKEOVER_SECONDS` | 600 | how long a CAPTCHA waits for the user |

```sh
sudo k3s kubectl -n applypilot get pods,jobs
sudo k3s kubectl -n applypilot logs deployment/dispatcher
```

Always Free instances that stay idle can be reclaimed by Oracle; check the console's notices.
