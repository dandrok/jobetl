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
# Thresholds are fractions: 0.5 = 50%, 1.0 = 100%. `percent=50` would mean $50.
gcloud billing budgets create --billing-account=<ID> \
  --display-name=jobetl-free-tier --budget-amount=1USD \
  --threshold-rule=percent=0.5 --threshold-rule=percent=1.0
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
  --network-interface=subnet=jobetl-use1,stack-type=IPV4_IPV6,no-address \
  --tags=jobetl
```

- `no-address` inside `--network-interface` is what suppresses the external IPv4.
  It must be a *network-interface key*: the top-level `--no-address` flag is
  mutually exclusive with `--network-interface`, so combining them fails.
- `no-address` is the whole point: **no external IPv4**. That removes the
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

SSH needs a key for the `ubuntu` user before the direct command can work — the
image does not accept passwords. If you have not already put a key in project
metadata, add yours now:

```bash
gcloud compute instances add-metadata jobetl \
  --zone=us-east1-b \
  --metadata-from-file ssh-keys=/dev/stdin <<EOF
ubuntu:$(cat ~/.ssh/id_ed25519.pub)
EOF
```

Then:

```bash
# direct over IPv6 (needs the firewall rule from step 2)
ssh -6 ubuntu@<ipv6-address>

# or via IAP — but IAP needs its own firewall rule, see below
gcloud compute ssh jobetl --zone=us-east1-b --tunnel-through-iap
```

If you want IAP as a fallback, it needs a rule for Google's forwarding range,
because IAP dials the instance's *internal* IPv4:

```bash
gcloud compute firewall-rules create jobetl-iap-ssh \
  --network=jobetl-vpc \
  --direction=INGRESS \
  --action=ALLOW \
  --rules=tcp:22 \
  --source-ranges=35.235.240.0/20 \
  --target-tags=jobetl

# IAP also requires permissions on the operator, not just network access
gcloud projects add-iam-policy-binding <PROJECT_ID> \
  --member=user:you@example.com \
  --role=roles/iap.tunnelResourceAccessor
gcloud projects add-iam-policy-binding <PROJECT_ID> \
  --member=user:you@example.com \
  --role=roles/compute.osAdminLogin
```

> If you would rather not open 22 to `35.235.240.0/20`, skip IAP and rely on
> direct IPv6 SSH. Do one of the two, not both by default.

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

**`github.com` has no AAAA record, so this host cannot clone or fetch from
GitHub at all.** The pull-deploy model therefore needs a dual-stack git remote:

1. In GitHub, enable the mirror workflow: create an empty repo on a dual-stack
   host (Codeberg and GitLab both publish AAAA records), add a write deploy key
   there, put the private key in the repository secret `MIRROR_SSH_KEY`, and set
   the repository variable `MIRROR_REMOTE`, e.g.
   `git@codeberg.org:dandrok/jobetl.git`.
   **`MIRROR_HOST_KEY` is required** (the workflow fails without it): a complete
   `known_hosts` line for the mirror host, verified out of band. Fetch it once on
   a machine you trust and check the fingerprint against the host's published
   key before pasting:

   ```bash
   ssh-keyscan -t ed25519 codeberg.org 2>/dev/null | tee /tmp/cb.key
   ssh-keygen -lf /tmp/cb.key      # compare with Codeberg's published fingerprint
   ```

   Paste the single line from `/tmp/cb.key` into the variable. The workflow
   deliberately does **not** fall back to scanning: `ssh-keyscan` retrieves the
   key over the same connection it is supposed to authenticate.
2. Run the mirror workflow **once, manually** (Actions → *Mirror to a dual-stack
   remote* → *Run workflow*) and wait for it to succeed. Setting the secret and
   variable does not trigger it, and an empty mirror cannot be cloned.
3. Every later push to `master` force-pushes the same SHAs there
   (`.github/workflows/mirror.yml`). Because SHAs are preserved,
   `.deploy-state` on the VM stays meaningful. The workflow always publishes
   `origin/master`, so a manual dispatch on another branch cannot publish that
   branch by accident.

Then clone **from the mirror**, with a read-only deploy key. Pin the host key
first — the first clone would otherwise trust whatever key answers:

```bash
ssh-keyscan -t ed25519 codeberg.org 2>/dev/null >> ~/.ssh/known_hosts
# verify before trusting: ssh-keygen -lf ~/.ssh/known_hosts | grep codeberg

ssh-keygen -t ed25519 -C jobetl-deploy -f ~/.ssh/jobetl_deploy -N ''
cat ~/.ssh/jobetl_deploy.pub
# → add it on the mirror host as a read-only deploy key

cat >> ~/.ssh/config <<'EOF'
Host codeberg.org
  IdentityFile ~/.ssh/jobetl_deploy
  IdentitiesOnly yes
EOF

git clone git@codeberg.org:dandrok/jobetl.git ~/jobetl
cd ~/jobetl
git remote -v      # origin must be the mirror, not github.com
```

If you would rather not run a mirror, the alternative is a public IPv4 on the
VM ($3.65/month, step 3 without `--no-address`) — see the limitations table.

**Stage the secrets from AWS first.** The three `scp` commands at the start of
step 6 pull `jobetl-*.dump`, `cv.md`, `cv-ai.md` and `.env` down to your laptop;
run those before continuing, so you have `env.from-aws` to copy values from.

Then `.env` (never committed — it holds `DASHBOARD_PASSWORD_HASH` and API keys):

```bash
cp .env.example .env
npm ci --no-audit --no-fund

# Argon2id digest for the dashboard login. Single quotes are required in .env:
# the digest contains '$'. Paste the printed line into .env.
npm run hash:password
```

**Fill in `.env` before `docker compose up`, not after.** The Postgres volume
bakes `POSTGRES_PASSWORD` on first initialisation; changing it later leaves the
container expecting the old password and every connection fails. Required:

- `POSTGRES_PASSWORD` — a real password, and the same one inside `DATABASE_URL`
- `DEEPSEEK_API_KEY`, `DASHBOARD_PASSWORD_HASH` — the app will start without
  them and simply never scrape, score or email
- `JINA_API_KEY`, `RESEND_API_KEY`/`SENDER_EMAIL`/`RECIPIENT_EMAIL`, and
  `NOTION_TOKEN`/`NOTION_DATABASE_ID` if you use those features

The AWS `.env` also contains a `DATABASE_URL` pointing at the old host — keep
the host `127.0.0.1:5432` and change only the credentials.

```bash
# verify the important ones are set before starting anything
grep -E '^(DATABASE_URL|POSTGRES_PASSWORD|DEEPSEEK_API_KEY|DASHBOARD_PASSWORD_HASH)=' .env \
  | sed 's/=.*/=<set>/'

docker compose up -d          # postgres on 127.0.0.1:5432 only
npm run db:migrate
npm run build
npm run build:ui
```

**Before starting the API, fill in `.env`.** `.env.example` leaves every key
empty, and the app starts happily with empty values — it will simply never
scrape, score or email. The AWS `.env` is staged on your laptop as
`env.from-aws` in step 6; copy the values across by hand (the AWS file also
contains a `DATABASE_URL` pointing at the old host, which must not be carried
over), then confirm:

```bash
grep -E '^(DATABASE_URL|DEEPSEEK_API_KEY|DASHBOARD_PASSWORD_HASH)=' .env | sed 's/=.*/=<set>/'
```

Then start and verify:

```bash
npx pm2 start ecosystem.config.cjs --env production

# survive a reboot: pm2's process list is not persistent by default
npx pm2 startup systemd -u ubuntu --hp /home/ubuntu
# → run the sudo command it prints, then:
npx pm2 save
systemctl is-enabled pm2-ubuntu    # enabled

# the API must answer on loopback (401 without a session is correct)
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3001/api/jobs
```

`ecosystem.config.cjs` runs `dist/cli.js serve`, not `tsx src/cli.ts serve`: the
dev runner costs ~100 MB of extra RSS on a machine that has 1 GB.

The `cv.md` / `cv-ai.md` files (gitignored, PII) are staged through your laptop
in step 6 — this host cannot reach the old box, and the old box has no IPv6.

## 6. Copy the data from AWS

There is no direct IPv6 route between the two hosts, so stage the dump through
your laptop.

**Freeze AWS writes first.** Anything written after this snapshot and before the
AWS stop in section 11 is never copied and is lost on termination. Removing the
cron entry does not stop a scrape that is already running, and the dashboard can
still accept status changes, so all three steps are required:

```bash
# --- on the AWS box: make it read-only before dumping ---
crontab -l > ~/aws-crontab.bak              # keep this: rollback needs it back
crontab -l | grep -v 'cli.js scrape' | crontab -
npx pm2 stop jobetl-api                     # closes the dashboard, stops status writes

# a scrape may already be mid-flight; wait for it rather than racing it
while pgrep -f 'cli.js scrape' >/dev/null; do
  echo "waiting for an in-flight scrape to finish"; sleep 10
done
```

```bash
# --- on the AWS box: snapshot ---
docker exec jobetl-postgres pg_dump -U jobetl_user -Fc jobetl \
  > ~/jobetl-$(date +%F).dump
docker exec jobetl-postgres psql -U jobetl_user -d jobetl \
  -c 'select count(*) as jobs from jobs;'   # record this number

# --- on your laptop: pull from AWS (IPv4), push to GCP (IPv6) ---
scp ubuntu@<ec2-ip>:~/jobetl-*.dump .
scp ubuntu@<ec2-ip>:~/jobetl/cv.md .
scp ubuntu@<ec2-ip>:~/jobetl/cv-ai.md .
scp ubuntu@<ec2-ip>:~/jobetl/.env ./env.from-aws     # secrets: diff, never commit

# IPv6 destinations MUST be bracketed, or scp reads the colons as a path
# separator and the copy silently goes to the wrong place.
scp jobetl-*.dump cv.md cv-ai.md 'ubuntu@[<gcp-ipv6>]:~/'

# --- on the GCP box ---
mv ~/cv.md ~/cv-ai.md ~/jobetl/

# Resolve the dump to one path first: a glob as a stdin redirect target is an
# "ambiguous redirect" the moment two dumps are present.
dump="$(ls -1t ~/jobetl-*.dump | head -1)"
echo "restoring $dump"

docker exec -i jobetl-postgres pg_restore -U jobetl_user -d jobetl \
  --clean --if-exists --no-owner < "$dump"

# The AWS dump carries AWS's schema. If this checkout is newer, that is a
# downgrade: --clean replaced the already-migrated tables with older ones. Always
# migrate after restoring, before any traffic.
npm run db:migrate

docker exec jobetl-postgres psql -U jobetl_user -d jobetl \
  -c 'select count(*) as jobs from jobs;'   # must equal the number from AWS
```

**Keep the GCP scrape cron disabled until section 11 passes.** If GCP starts
scraping now, the counts diverge and a later re-restore would overwrite the new
rows.

The GCP host has no IPv4 egress and the AWS box has no IPv6 address, so **every
transfer from AWS goes through the laptop** — including the CV briefs and
`.env`, which is why they are staged above rather than `scp`-ed host to host.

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
  when nothing moved, otherwise `git reset --hard`, `npm ci` **only when the
  installed lockfile hash differs** from the target, migrations, build, then a
  readiness check before the revision is recorded.
- `0 11,19 * * * ... node dist/cli.js scrape` — the compiled bundle, not
  `tsx`/`npm run dev`, holding the same `flock` as the deploy so a rebuild can
  never swap source mid-run.

**Install only the deploy line now.** Add the scrape line at cutover
(section 11b): until the data restore is verified, a GCP scrape makes the counts
diverge and would be overwritten by any re-restore.

Verify the deploy line:

```bash
tail -f ~/jobetl/logs/deploy.log
sudo systemctl status cron
npx pm2 logs jobetl-api --lines 50
```

## 10. Backups

The database now lives on a free-tier VM with no snapshot budget, so dump it
nightly with `ops/backup-db.sh` and move the result off the host:

```bash
# crontab
15 3 * * * /home/ubuntu/jobetl/ops/backup-db.sh >> /home/ubuntu/jobetl/logs/backup.log 2>&1
```

The script refuses to publish an empty or corrupt archive, writes to a temp file
and only then moves it into place, and runs 14-day retention **after** a
successful publish. A failing `docker exec` therefore cannot shrink your backup
set — the usual `pg_dump | gzip > f && find … -delete` one-liner can, because
`gzip` exits 0 on empty input.

Then copy the newest file offsite (Backblaze B2 / Cloudflare R2 free tier via
`rclone`). An always-free VM has no durability guarantee and no SLA.

## 11. Cut over, verify, then retire AWS

The GCP scrape cron is still disabled (section 6 told you to keep it off). This is
the only point where GCP may start writing, and it happens **after** the restore
is verified — so a re-restore can never overwrite new GCP rows.

### 11a. Verify before GCP writes anything

- [ ] `count(*)` equals the number you recorded on AWS in section 6
- [ ] `npm run db:migrate` ran after the restore and reported no errors
- [ ] Dashboard loads over the tunnel and login works
- [ ] `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:3001/api/jobs` → `401`
- [ ] `npx pm2 status` → `jobetl-api` **online**
- [ ] `pull-deploy.sh` picks up a commit: push a trivial commit, watch
      `~/jobetl/logs/deploy.log`, confirm `.deploy-state` advances
- [ ] no `nofluffjobs` entries in the log (it is disabled — it should be absent)

### 11b. Enable GCP scraping, then run it twice

```bash
crontab -e     # add the scrape line from ops/crontab.example
# or run one immediately, serially with any deploy:
cd ~/jobetl && flock -w 3600 .deploy.lock node dist/cli.js scrape
```

- [ ] two runs completed: `grep -c "matches" ~/jobetl/logs/crawler.log`
- [ ] email digest arrived (Resend works over IPv6)
- [ ] `count(*)` is **greater than or equal to** the AWS figure. It will not be
      equal once GCP has scraped, and that is correct: only jobs GCP has never
      seen are added, and the count also changes as listings expire upstream.

### 11c. Re-restore, only if AWS accepted writes after the dump

If a scrape or a dashboard edit landed on AWS after section 6 (you will know
because you skipped the freeze, or the count moved), the clean sequence is: stop
GCP writes, re-dump AWS, restore, migrate, verify. **`--clean` replaces the
tables, so anything GCP wrote in the meantime is destroyed** — do this before
11b, or accept the loss:

```bash
# on GCP: quiesce BOTH jobs before touching the data. Removing the scrape entry
# does not stop a run that is already in flight, and the deploy cron would
# happily restart the API you just stopped.
crontab -l | grep -v 'cli.js scrape\|pull-deploy' | crontab -
npx pm2 stop jobetl-api
while pgrep -f 'cli.js scrape' >/dev/null; do echo "waiting for scrape"; sleep 10; done

# Hold the shared lock for the whole restore so nothing starts writing mid-way.
exec 8>.deploy.lock
flock -w 3600 8

DUMP="$(ls -1t ~/jobetl-*.dump | head -1)"
echo "restoring $DUMP"
docker exec -i jobetl-postgres pg_restore -U jobetl_user -d jobetl \
  --clean --if-exists --no-owner < "$DUMP"
npm run db:migrate

exec 8>&-     # release before starting anything that writes

# only after the restore succeeded: put the crontab back and start the API
crontab -e && npx pm2 start ecosystem.config.cjs --env production
```

### 11d. Retire AWS

Run the verified setup for **3–5 days** before deleting anything.

```bash
# --- AWS teardown, in this order ---
aws ec2 stop-instances --instance-ids <id>          # keep as a fallback for a few days
aws ec2 create-snapshot --volume-id <vol-id> --description "jobetl pre-GCP"
# create-snapshot returns immediately. Do not terminate until the snapshot is
# COMPLETED, or you can delete the source volume with no usable backup.
aws ec2 wait snapshot-completed --snapshot-ids <snap-id>
aws ec2 describe-snapshots --snapshot-ids <snap-id> --query 'Snapshots[0].State'   # completed
aws ec2 terminate-instances --instance-ids <id>
# release the Elastic IP: this is what stops the $3.65/mo charge
aws ec2 release-address --allocation-id <alloc-id>
# confirm the EBS volume is gone (terminate deletes it only if DeleteOnTermination)
aws ec2 describe-volumes --filters Name=status,Values=available
```

Stopping an instance does **not** stop storage or Elastic IP billing; only
terminating the instance and releasing the address do.

### 11e. Rollback

The AWS box is stopped, its scrape cron is removed, and its API is stopped. All
three must be restored — but **in the right order**, because restoring AWS first
lets it accept writes that a subsequent `pg_restore --clean` would erase.

```bash
# --- 1. stop GCP writes: nothing may change while you copy its database ---
crontab -l | grep -v 'cli.js scrape\|pull-deploy' | crontab -
npx pm2 stop jobetl-api
while pgrep -f 'cli.js scrape' >/dev/null; do sleep 10; done

# --- 2. copy GCP's database out ---
docker exec jobetl-postgres pg_dump -U jobetl_user -Fc jobetl > ~/gcp-rollback.dump
# laptop: scp 'ubuntu@[<gcp-ipv6>]:~/gcp-rollback.dump' . && scp gcp-rollback.dump ubuntu@<ec2-ip>:~/

# --- 3. start AWS but NOT its writers, then restore into it ---
aws ec2 start-instances --instance-ids <id>
# on AWS: keep API and cron down until the restore finished
npx pm2 stop jobetl-api 2>/dev/null || true
docker exec -i jobetl-postgres pg_restore -U jobetl_user -d jobetl \
  --clean --if-exists --no-owner < ~/gcp-rollback.dump
npm run db:migrate

# --- 4. only now resume AWS writes ---
crontab ~/aws-crontab.bak          # the backup you took in section 6
npx pm2 start ecosystem.config.cjs --env production
```

Then re-enable GCP or leave it idle; **do not run both scrapers** against one
mental dataset.

About the data: a status you changed **only on GCP** is not automatically on AWS.
Step 2–3 transfers it; skipping them means that edit is gone. Scraped jobs can
always be re-fetched, a manual `applied` flag cannot. If you want a rollback to
cost nothing, do the status edits on GCP only after you have decided to keep it,
or accept step 2 as mandatory.

## Known limitations of this setup

| Limitation | Consequence |
|---|---|
| **No IPv4 egress, and `github.com` has no AAAA record** | The host cannot clone or fetch from GitHub. Deployment requires a dual-stack mirror (Codeberg/GitLab via `.github/workflows/mirror.yml`) or a public IPv4. This is the main reason to reconsider the $0 target. |
| No IPv4 egress at all | `nofluffjobs` is disabled in `src/core/config.ts` (it is the only source without AAAA). Re-enabling needs a public IPv4 ($3.65/mo), Cloud NAT (~$32/mo), or a WARP SOCKS5 proxy for that one fetcher. |
| No public web | The dashboard is SSH-tunnel only. No phone access unless your phone has IPv6 and an SSH client. |
| e2-micro (~0.25 vCPU sustained) | Builds take minutes. Swap is required; builds run on the host because Actions cannot ship artifacts to an IPv6-only box. |
| 1 GB/month egress (Premium) | Fine for requests and JSON. Pulling a `pg_dump` off the box counts as egress — a 100 MB dump is 10% of the month. Use Standard tier (200 GB) if you dump often. |
| No SLA, ephemeral IPv6 | The address is stable while the VM exists but is not reserved. Nothing depends on it (no DNS), so this is acceptable. |
| In-memory sessions | `pm2 reload` logs you out. Unchanged from before. |

See **11e. Rollback** above for the actual procedure: the AWS crontab and API
were stopped in section 6, so both must be restored, and any GCP-side status
changes are lost unless you dump GCP first.
