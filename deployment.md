# Deploying JobETL on GCP Always Free (IPv6-only, no public web)

Production runs on a single Google Cloud `e2-micro` in `us-east1`, with **no
external IPv4 address** and **no public HTTP listener**. Everything is reached
over SSH:

```text
laptop ──ssh -L 8080──▶ nginx 127.0.0.1:8080 ──▶ node 127.0.0.1:3001 ──▶ postgres 127.0.0.1:5432
                              └── serves ui/dist              (pm2: jobetl-api)   (docker)

cron ──▶ scripts/pull-deploy.sh   (git fetch over IPv6, rebuild, pm2 reload)
cron ──▶ node dist/cli.js scrape  (outbound IPv6 → boards, Jina, DeepSeek, Resend)
```

Cost: **$0/month** while it stays inside the Always Free limits — 1 `e2-micro`,
30 GB `pd-standard`, 1 GB egress (Premium tier) or 200 GB (Standard tier), in
`us-west1`/`us-central1`/`us-east1` only.

## What this replaces

The previous setup (nginx on 443 with a Let's Encrypt certificate, a Cloudflare
`A` record for `jobetl.thedotfile.com`, and a push-to-deploy GitHub Actions
workflow over SSH) is **retired**. It cannot work here:

- GitHub-hosted runners have **no IPv6 egress** (`actions/runner-images#668`),
  so `appleboy/ssh-action` cannot reach an IPv6-only host. Deploys are pulled by
  the VM instead.
- There is no public IPv4 and no public HTTP port, so there is no certificate to
  issue and no DNS record to point anywhere.

`jobetl.thedotfile.com` should no longer resolve to anything — remove the
Cloudflare record when you cut over.

## 0. Guardrails

Set a budget alert before creating anything, so a mis-sized disk or a stray
IPv4 address cannot run up a bill silently:

```bash
gcloud billing budgets create --billing-account=<ID> \
  --display-name=jobetl-free-tier --budget-amount=1USD \
  --threshold-rule=percent=50 --threshold-rule=percent=100
```

Do not create: external IPv4 addresses, `pd-balanced`/`pd-ssd` disks, snapshots
(unbilled only for the default limits — check), or a NAT gateway.

## 1. Network: custom VPC with a dual-stack subnet

```bash
gcloud compute networks create jobetl-vpc --subnet-mode=custom

gcloud compute networks subnets create jobetl-use1 \
  --network=jobetl-vpc \
  --region=us-east1 \
  --range=10.10.0.0/24 \
  --stack-type=IPV4_IPV6 \
  --ipv6-access-type=EXTERNAL
```

- `--stack-type=IPV4_IPV6` + external IPv6 gives the subnet an IPv6 range that
  instances can draw a public IPv6 address from.
- The internal IPv4 range (`10.10.0.0/24`) is still needed: the metadata server,
  DNS resolver and Docker daemon use it. It is internal, free, and not reachable
  from the internet.
- **Optional 200 GB egress:** GCP's `Standard` network tier includes 200 GB/month
  of free egress (Premium's Always Free allowance is 1 GB). If your `gcloud`
  accepts it, add `--ipv6-network-tier=STANDARD` to the subnet command; if it is
  rejected for dual-stack, skip it — 1 GB/month is far more than this app needs
  and overage is charged per GB, so watch the budget alert.

## 2. Firewall: SSH from your IPv6 only

GCP's implied IPv6 deny-ingress rule blocks everything by default. Open exactly
one port, from your own prefix:

```bash
# on your laptop: the global address, first 64 bits
ip -6 addr show scope global

gcloud compute firewall-rules create jobetl-ssh \
  --network=jobetl-vpc \
  --direction=INGRESS \
  --action=ALLOW \
  --rules=tcp:22 \
  --source-ranges=2a02:xxxx:xxxx:xxxx::/64 \
  --target-tags=jobetl
```

If your ISP rotates the prefix, use `--source-ranges=::/0` and rely on key-only
auth (the default on Ubuntu images). **Never** open 80, 443, 3001 or 5432 —
nothing needs them, and 5432 is backed by a password that lives in `.env`.

## 3. Create the instance

```bash
gcloud compute instances create jobetl \
  --zone=us-east1-b \
  --machine-type=e2-micro \
  --image-family=ubuntu-2404-lts-amd64 \
  --image-project=ubuntu-os-cloud \
  --boot-disk-type=pd-standard \
  --boot-disk-size=30GB \
  --network-interface=subnet=jobetl-use1,stack-type=IPV4_IPV6 \
  --no-address \
  --tags=jobetl
```

- `--no-address` is the whole point: **no external IPv4**. That removes the
  ~$3.65/month address charge and is why `nofluffjobs` is disabled (it is the
  only IPv4-only source).
- `--boot-disk-type=pd-standard --boot-disk-size=30GB` is the Always Free
  allowance. `pd-balanced` is billed (~$3/month) and is not covered.
- Ubuntu is required: IPv6-only/dual-stack external IPv6 images are supported
  for Ubuntu and Debian only.

Verify both addresses before going further:

```bash
INSTANCE=jobetl; ZONE=us-east1-b

# must print a global IPv6 (2a00:... / 2600:...)
gcloud compute instances describe $INSTANCE --zone=$ZONE \
  --format='value(networkInterfaces[0].ipv6AccessConfigs[0].externalIpv6)'

# must print nothing
gcloud compute instances describe $INSTANCE --zone=$ZONE \
  --format='value(networkInterfaces[0].accessConfigs[0].natIP)'
```

SSH:

```bash
# direct over IPv6 (needs the firewall rule from step 2)
ssh -6 ubuntu@<ipv6-address>

# or via IAP, which uses the internal IPv4 and needs no firewall rule
gcloud compute ssh jobetl --zone=us-east1-b --tunnel-through-iap
```

## 4. First boot: swap, packages, Node, Docker

The machine has 1 GB of RAM and roughly 0.25 vCPU of sustained burst headroom,
and `npm ci` + `tsup` + `vite build` run **on this box**. Swap is not optional.

```bash
# 2 GB swap, persistent
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h    # expect ~1.9Gi swap

sudo apt-get update && sudo apt-get upgrade -y

# Node 24 from NodeSource: a system node is on cron's PATH, an nvm one is not.
curl -fsSL https://deb.nodesource.com/setup_24.x | sudo -E bash -
sudo apt-get install -y nodejs git nginx acl fail2ban

sudo apt-get install -y docker.io docker-compose-v2
sudo usermod -aG docker ubuntu     # log out and back in for this to apply
sudo npm install -g pm2
```

Confirm outbound IPv6 works before blaming the app for anything:

```bash
curl -6 -fsS https://www.cloudflare.com/cdn-cgi/trace | head -3
curl -4 -m 5 -fsS https://example.com || echo "no IPv4 egress (expected)"
```

The second command failing is correct and intended.

## 5. Clone, configure, build

GitHub has AAAA records, so `git fetch` works with no IPv4 at all. Use a
read-only deploy key:

```bash
ssh-keygen -t ed25519 -C jobetl-deploy -f ~/.ssh/jobetl_deploy -N ''
cat ~/.ssh/jobetl_deploy.pub
# → add it in GitHub: repo → Settings → Deploy keys → Add deploy key (read-only)

cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/jobetl_deploy
  IdentitiesOnly yes
EOF

git clone git@github.com:dandrok/jobetl.git ~/jobetl
cd ~/jobetl
```

Then `.env` (never committed — it holds `DASHBOARD_PASSWORD_HASH` and API keys):

```bash
cp .env.example .env
npm ci

# Argon2id digest for the dashboard login. Single quotes are required in .env:
# the digest contains '$'. Paste the printed line into .env.
npm run hash:password

# cv.md / cv-ai.md are gitignored (PII). Copy them from the old box.
scp ubuntu@<ec2-ip>:~/jobetl/cv.md ~/jobetl/cv.md
scp ubuntu@<ec2-ip>:~/jobetl/cv-ai.md ~/jobetl/cv-ai.md

docker compose up -d          # postgres on 127.0.0.1:5432 only
npm run db:migrate
npm run build
npm run build:ui
npx pm2 start ecosystem.config.cjs --env production
```

`ecosystem.config.cjs` runs `dist/cli.js serve`, not `tsx src/cli.ts serve`: the
dev runner costs ~100 MB of extra RSS on a machine that has 1 GB.

## 6. Copy the data from AWS

There is no direct IPv6 route between the two hosts, so stage the dump through
your laptop.

```bash
# --- on the AWS box ---
docker exec jobetl-postgres pg_dump -U jobetl_user -Fc jobetl \
  > ~/jobetl-$(date +%F).dump
docker exec jobetl-postgres psql -U jobetl_user -d jobetl \
  -c 'select count(*) as jobs from jobs;'

# --- on your laptop ---
scp ubuntu@<ec2-ip>:~/jobetl-*.dump .
scp jobetl-*.dump ubuntu@<gcp-ipv6>:~/

# --- on the GCP box ---
docker exec -i jobetl-postgres pg_restore -U jobetl_user -d jobetl \
  --clean --if-exists --no-owner < ~/jobetl-*.dump
docker exec jobetl-postgres psql -U jobetl_user -d jobetl \
  -c 'select count(*) as jobs from jobs;'   # must match the source count

# also bring the Notion/Resend/Jina/DeepSeek keys across
scp ubuntu@<ec2-ip>:~/jobetl/.env ~/jobetl/.env.aws   # diff, then paste into .env
```

`pg_restore --clean --if-exists` drops and recreates the migrated tables, which
is safe on an empty database and makes the step re-runnable.

## 7. nginx on loopback only

```bash
sudo cp ~/jobetl/ops/nginx/jobetl-loopback.conf /etc/nginx/sites-available/jobetl
sudo ln -sf /etc/nginx/sites-available/jobetl /etc/nginx/sites-enabled/jobetl
sudo rm -f /etc/nginx/sites-enabled/default   # stops the 0.0.0.0:80 listener

# www-data must be able to walk to the bundle but not read the source
sudo setfacl -m u:www-data:x /home/ubuntu /home/ubuntu/jobetl /home/ubuntu/jobetl/ui
sudo setfacl -R -m u:www-data:rX /home/ubuntu/jobetl/ui/dist
sudo setfacl -R -d -m u:www-data:rX /home/ubuntu/jobetl/ui/dist

sudo nginx -t && sudo systemctl reload nginx
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/    # 200
ss -ltnp | grep -E ':80|:443|:8080|:3001|:5432'                    # all 127.0.0.1
```

The nginx config deliberately drops HSTS (meaningless over loopback HTTP) and
keeps the CSP, `X-Frame-Options`, `nosniff` and the login throttle.

## 8. Access from your laptop

Both tunnels in one command:

```bash
ssh -N \
  -L 8080:127.0.0.1:8080 \
  -L 5433:127.0.0.1:5432 \
  ubuntu@<gcp-ipv6>
```

- **Dashboard:** <http://localhost:8080> — the `Secure` session cookie still sets,
  because browsers treat `http://localhost` as a secure context.
- **Database:** in a second terminal:

```bash
DATABASE_URL='postgres://jobetl_user:PASSWORD@127.0.0.1:5433/jobetl' npm run db:studio
# → http://127.0.0.1:4983  (Drizzle Studio: table browser, row edits, SQL)
```

`db:studio` binds `127.0.0.1` so the studio UI is never reachable from your LAN.
Port 4983 is drizzle-kit's default; the dashboard is on 8080 through nginx.

## 9. Cron: pull-deploy and scrape

```bash
crontab -e      # paste the contents of ops/crontab.example
```

Two entries:

- `*/5 * * * * scripts/pull-deploy.sh` — fetches `origin/master`, exits silently
  when nothing moved, otherwise `git reset --hard`, `npm ci` *only if*
  `package-lock.json` changed, migrations, build, `pm2 reload`.
- `0 11,19 * * * ... node dist/cli.js scrape` — the compiled bundle, not
  `tsx`/`npm run dev`, holding the same `flock` as the deploy so a rebuild can
  never swap source mid-run.

Verify both:

```bash
tail -f ~/jobetl/logs/deploy.log
sudo systemctl status cron
npx pm2 logs jobetl-api --lines 50
```

## 10. Backups

The database now lives on a free-tier VM with no snapshot budget. Dump it
nightly and move it off the host:

```bash
# crontab
15 3 * * * mkdir -p /home/ubuntu/backups && docker exec jobetl-postgres pg_dump -U jobetl_user -Fc jobetl | gzip > /home/ubuntu/backups/jobetl-$(date +\%F).dump.gz && find /home/ubuntu/backups -name 'jobetl-*.dump.gz' -mtime +14 -delete
```

Then copy the newest file offsite (Backblaze B2 / Cloudflare R2 free tier via
`rclone`). An always-free VM has no durability guarantee and no SLA.

## 11. Verify, then retire AWS

Checklist before you touch AWS:

- [ ] `scrape` ran twice from cron: `grep -c "matches" ~/jobetl/logs/crawler.log`
- [ ] Email digest arrived (Resend works over IPv6)
- [ ] Dashboard loads over the tunnel and login works
- [ ] `count(*)` matches the old box
- [ ] `pm2 status` shows `jobetl-api` online after a `pm2 restart`
- [ ] `pull-deploy.sh` picks up a new commit on master
- [ ] no `nofluffjobs` errors in the log (it is disabled, so it should be
      absent entirely)

Run it like this for **3–5 days** before deleting anything.

```bash
# --- AWS teardown, in this order ---
aws ec2 stop-instances --instance-ids <id>          # keep as a fallback for a few days
aws ec2 create-snapshot --volume-id <vol-id> --description "jobetl pre-GCP"  # then verify it exists
aws ec2 terminate-instances --instance-ids <id>
# release the Elastic IP: this is what stops the $3.65/mo charge
aws ec2 release-address --allocation-id <alloc-id>
# confirm the EBS volume is gone (terminate deletes it only if DeleteOnTermination)
aws ec2 describe-volumes --filters Name=status,Values=available
```

Stopping an instance does **not** stop storage or Elastic IP billing; only
terminating the instance and releasing the address do.

## Known limitations of this setup

| Limitation | Consequence |
|---|---|
| No IPv4 egress at all | `nofluffjobs` is disabled in `src/core/config.ts` (it is the only source without AAAA). Re-enabling needs a public IPv4 ($3.65/mo), Cloud NAT (~$32/mo), or a WARP SOCKS5 proxy for that one fetcher. |
| No public web | The dashboard is SSH-tunnel only. No phone access unless your phone has IPv6 and an SSH client. |
| e2-micro (~0.25 vCPU sustained) | Builds take minutes. Swap is required; builds run on the host because Actions cannot ship artifacts to an IPv6-only box. |
| 1 GB/month egress (Premium) | Fine for requests and JSON. Pulling a `pg_dump` off the box counts as egress — a 100 MB dump is 10% of the month. Use Standard tier (200 GB) if you dump often. |
| No SLA, ephemeral IPv6 | The address is stable while the VM exists but is not reserved. Nothing depends on it (no DNS), so this is acceptable. |
| In-memory sessions | `pm2 reload` logs you out. Unchanged from before. |

## Rollback

The AWS box stays stopped-but-present until the checklist above passes. To roll
back, start it and point your tunnel at it; nothing on the GCP side is
authoritative until you terminate AWS.
