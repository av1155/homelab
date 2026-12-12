# Self-Hosted GitHub Actions Runners (ct-gh-runner, -02, -03)

Three unprivileged LXCs run the self-hosted GitHub Actions runners for two
private repositories: `<org>/<repo>`, whose runners are registered to the
organization, and `<owner>/<repo2>`, whose runners use a short label `<r2>`.
Each runner user hosts one runner for each, in `~/actions-runner` and
`~/actions-runner-<r2>`. The containers hold nothing
worth restoring: a lost one is rebuilt from the template (CT 140) with the steps
below, which are also the Notes of CTs 113, 114, 115 and 140 in Proxmox.

## Layout

As of 11 December 2026:

| CT  | Hostname           | Node         | Cores | CPU weight | Runners                                                      |
| --- | ------------------ | ------------ | ----- | ---------- | ------------------------------------------------------------ |
| 113 | ct-gh-runner       | pve-eqi13-01 | 6     | 50         | runner-01 to 03, `<r2>`-runner-01 to 03                      |
| 114 | ct-gh-runner-02    | pve-nuc11-01 | 6     | 50         | runner-04, 05, `<r2>`-runner-04, 05 (the 06 pair is stopped) |
| 115 | ct-gh-runner-03    | pve-nuc12-01 | 8     | 100        | runner-07 to 09, `<r2>`-runner-07 to 09                      |
| 140 | gh-runner-template | pve-eqi13-01 | -     | -          | none (stopped template)                                      |

Every runner CT has 16 GB RAM, 4 GB swap, an 80 GB root disk on `nvme-zfs`,
`nesting=1`, `onboot: 1`, Ubuntu 24.04 and Docker 29 (overlayfs). None is in HA
or ZFS replication. CPU weight is `cpuunits` (cgroup `cpu.weight`, default 100).

## Decisions (11 December 2026)

- CPU weight 50 on 113 and 114. Under contention the runners yield to the node's
  other guests (Plex and Tdarr on the EQi13; Portainer, the Tdarr node and UpSnap
  on the NUC11); idle CPU is still theirs. In the week before, the NUC11 host ran
  at 77% CPU (p95), peaked at 86% with a load of 20 on 8 threads, and the EQi13
  filled its 8 GB swap once.
- The NUC11 runs four runners in place of six: `runner-06` and
  `<r2>-runner-06` are stopped and disabled, still registered.
- 115 has 8 cores: the NUC12 was the least loaded node (CPU p95 38%).
- The 80 GB disk stays. `runner-housekeeping` keeps it under 70%.
- The runner CTs are excluded from the daily backup job
  (`backup-86893ccc-8bef`, `exclude 113,114,115`), since they are rebuilt and
  never restored. Their 24 backups (1.15 TB) were deleted, which took
  `nas-backups` from 77% to 67%. The template stays in the job.
- Docker's default log driver is `local`, which rotates at 100 MB per container;
  the default `json-file` never rotates.

## Rebuild a runner CT

### Prerequisites

- Restore the template (CT 140) to a new CT.
- Settings: unprivileged, 6 cores, 16 GB RAM, 4 GB swap, 80 GB disk, nesting
  enabled. On a busy node add `pct set <CTID> --cpuunits 50`.
- The restore keeps the template's name and boot setting:
  `pct set <CTID> --hostname ct-gh-runner-0N --onboot 1`.

### 1. Start and enter the container

```bash
pct start <CTID>
pct enter <CTID>
```

### 2. Delete the template user

```bash
userdel -r runner
```

### 3. Create runner users

```bash
for i in XX YY ZZ; do
  useradd -m -G sudo,docker -s /bin/bash "runner-$i"
  echo "runner-$i ALL=(ALL) NOPASSWD:ALL" > "/etc/sudoers.d/runner-$i"
  chmod 440 "/etc/sudoers.d/runner-$i"
done
```

### 4. Install Playwright system deps

```bash
npx playwright install-deps chromium
for i in XX YY ZZ; do su - "runner-$i" -c "npx playwright install --with-deps"; done
```

### 5. Docker: rotating logs and shared images

```bash
printf '{\n    "log-driver": "local"\n}\n' > /etc/docker/daemon.json
systemctl restart docker
docker info --format '{{.LoggingDriver}}'  # expect local
docker pull semgrep/semgrep:latest
```

### 6. Pin host pnpm (before runner registration)

The template ships pnpm 10 from NodeSource. Pin the version in `<repo>`'s
`package.json#packageManager` (11.28.2 on 11 December 2026). Rerun this whenever
the project bumps it. CI jobs set pnpm up themselves through
`pnpm/action-setup`, so this only keeps debug shells in step with them.

```bash
PNPM_VERSION=11.28.2
corepack enable
corepack prepare "pnpm@$PNPM_VERSION" --activate
hash -r
pnpm --version  # expect $PNPM_VERSION
```

### 7. Host-level npm/pnpm fetch resilience

```bash
cat > /etc/npmrc <<'EOF'
fetch-timeout=600000
fetch-retries=5
fetch-retry-maxtimeout=120000
EOF
```

### 8. Download the runner

The runner updates itself after it registers, so any recent release works.

```bash
RUNNER_VERSION=2.338.2
curl -o "/tmp/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz" -L \
  "https://github.com/actions/runner/releases/download/v$RUNNER_VERSION/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz"
```

### 9. Register runners

Tokens: `https://github.com/organizations/<org>/settings/actions/runners/new`

```bash
for i in XX YY ZZ; do
  su - "runner-$i" -c "mkdir ~/actions-runner && cd ~/actions-runner && \
    tar xzf /tmp/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz && \
    ./config.sh --url https://github.com/<org> --token <TOKEN-$i> --name runner-$i --unattended"
done
```

The `<repo2>` runners register to the repository. Tokens:
`https://github.com/<owner>/<repo2>/settings/actions/runners/new`

```bash
for i in XX YY ZZ; do
  su - "runner-$i" -c "mkdir ~/actions-runner-<r2> && cd ~/actions-runner-<r2> && \
    tar xzf /tmp/actions-runner-linux-x64-$RUNNER_VERSION.tar.gz && \
    ./config.sh --url https://github.com/<owner>/<repo2> --token <TOKEN2-$i> --name <r2>-runner-$i --unattended"
done
```

### 10. Install and start services

```bash
for i in XX YY ZZ; do
  for d in actions-runner actions-runner-<r2>; do
    cd "/home/runner-$i/$d" && ./svc.sh install "runner-$i" && ./svc.sh start
  done
done
```

### 11. Migrate from a v10-era setup (skip on fresh installs)

If the LXC has a `~/.pnpm-store/v10/` (~2 GB per user) or a stale
`~/.config/pnpm/rc`:

```bash
for i in XX YY ZZ; do
  rm -rf "/home/runner-$i/.pnpm-store/v10" \
         "/home/runner-$i/.pnpm-store/v3" \
         "/home/runner-$i/.local/share/pnpm/store"/v* \
         "/home/runner-$i/.config/pnpm/rc" \
         "/home/runner-$i/package.json"
  rm -f /tmp/package.json
done
```

### 12. Configure the persistent pnpm store

The pre-pnpm-11 method (`pnpm config set --global`) writes to `~/.config/pnpm/rc`,
which v11 ignores. Use the `pnpm_config_*` env-var prefix in each runner's
systemd `.env` file. The same file disables Corepack's interactive download
prompt.

```bash
for i in XX YY ZZ; do
  install -d -o "runner-$i" -g "runner-$i" -m 700 "/home/runner-$i/.pnpm-store"
  for d in actions-runner actions-runner-<r2>; do
    ENV_FILE="/home/runner-$i/$d/.env"
    touch "$ENV_FILE"
    chown "runner-$i:runner-$i" "$ENV_FILE"
    sed -i '/^PNPM_STORE_PATH=/d;/^npm_config_store_dir=/d;/^pnpm_config_store_dir=/d;/^COREPACK_ENABLE_DOWNLOAD_PROMPT=/d' "$ENV_FILE"
    cat >> "$ENV_FILE" <<EOF
COREPACK_ENABLE_DOWNLOAD_PROMPT=0
pnpm_config_store_dir=/home/runner-$i/.pnpm-store
EOF
  done
done && systemctl restart 'actions.runner.*'
```

### 13. Per-user Corepack activation

Step 6 activated pnpm for root only. Each runner user needs its own activation so
`sudo -iu` debug shells match what jobs use.

```bash
PNPM_VERSION=${PNPM_VERSION:-$(pnpm --version)}  # the pnpm step 6 activated
cat > /tmp/per-user-corepack.sh <<EOF
#!/bin/bash
mkdir -p "\$HOME/.local/bin"
corepack enable --install-directory "\$HOME/.local/bin"
corepack prepare pnpm@$PNPM_VERSION --activate
grep -q "\.local/bin" "\$HOME/.bashrc" || echo 'export PATH="\$HOME/.local/bin:\$PATH"' >> "\$HOME/.bashrc"
hash -r
pnpm --version
EOF
chmod 755 /tmp/per-user-corepack.sh
for i in XX YY ZZ; do echo "=== runner-$i ==="; sudo -iu "runner-$i" /tmp/per-user-corepack.sh; done
```

### 14. Pre-warm the pnpm store (recommended)

Without this, the first PR landing on each runner pays a 4 to 5 minute
cold-cache cost. The repository is private, so git asks for a credential that can
read it; without one the clone fails and the store stays cold, and the step can
be skipped.

```bash
cat > /tmp/prewarm.sh <<'EOF'
#!/bin/bash
set -a; source ~/actions-runner/.env; set +a
TMP=$(mktemp -d)
cd "$TMP"
git clone --depth 1 https://github.com/<org>/<repo>.git . 2>&1 | tail -2
pnpm install --frozen-lockfile 2>&1 | tail -3
echo "v11 size: $(du -sh ~/.pnpm-store/v11 | cut -f1)"
cd /tmp && rm -rf "$TMP"
EOF
chmod 755 /tmp/prewarm.sh
for i in XX YY ZZ; do echo "=== prewarm runner-$i ==="; sudo -iu "runner-$i" /tmp/prewarm.sh; done
```

### 15. Hardening

```bash
cd /etc/systemd/system
for u in $(systemctl list-unit-files 'actions.runner.*' --no-legend | awk '{print $1}'); do
  mkdir -p "$u.d"
  printf '[Service]\nOOMPolicy=continue\nRestart=always\nRestartSec=10\n' > "$u.d/resilience.conf"
done
systemctl daemon-reload
f=/etc/sysctl.d/90-supabase-ports.conf
echo 'net.ipv4.ip_local_reserved_ports = 54320-54329' > "$f" && sysctl -p "$f"
```

Rerun it after installing a runner.

### 16. Nightly housekeeping

From a checkout of this repo, in a shell on the node (steps 17 and 18 run in
the CT again). To update a script later, use the same lines: `pct push`
rewrites a file in place, and bash reads a running script from its file, so the
copy goes to a new name and `mv` swaps it in.

```bash
pct push <CTID> host-templates/gh-runner/runner-housekeeping /usr/local/sbin/runner-housekeeping.new --perms 755
pct exec <CTID> -- mv -f /usr/local/sbin/runner-housekeeping.new /usr/local/sbin/runner-housekeeping
pct push <CTID> host-templates/gh-runner/runner-housekeeping.cron /etc/cron.d/runner-housekeeping --perms 644
```

### 17. Verify

```bash
for i in XX YY ZZ; do
  systemctl is-active "actions.runner.<org>.runner-$i.service" \
    "actions.runner.<owner>-<repo2>.<r2>-runner-$i.service"
done
grep -H pnpm_config_store_dir /home/runner-*/actions-runner*/.env

PNPM_VERSION=${PNPM_VERSION:-$(pnpm --version)}  # the pnpm step 6 activated
cat > /tmp/verify.sh <<EOF
#!/bin/bash
set -a; source ~/actions-runner/.env; set +a
PROBE_DIR="\$(mktemp -d -t pnpm-probe-XXXX)"
cd "\$PROBE_DIR"
printf '{"name":"probe","packageManager":"pnpm@$PNPM_VERSION"}\n' > package.json
echo "pnpm version: \$(pnpm --version)"
echo "store-dir:    \$(pnpm config get store-dir)"
pnpm add lodash 2>&1 | tail -3
echo "v11 size:     \$(du -sh "\$HOME/.pnpm-store/v11" 2>/dev/null | cut -f1)"
echo "fallback:     \$(ls -A "\$HOME/.local/share/pnpm/store/" 2>/dev/null | wc -l) entries"
cd /tmp && rm -rf "\$PROBE_DIR"
EOF
chmod 755 /tmp/verify.sh
for i in XX YY ZZ; do echo "=== runner-$i ==="; sudo -iu "runner-$i" /tmp/verify.sh; done
```

Expected: the pinned pnpm version, `store-dir: /home/runner-XX/.pnpm-store`, a
populated `v11/` and `fallback: 0 entries`. Then:

```bash
pgrep -c -x Runner.Listener  # one per runner
systemctl show -p Id,OOMPolicy,Restart 'actions.runner.*'
sysctl net.ipv4.ip_local_reserved_ports
docker info --format '{{.LoggingDriver}}'
```

### 18. Clean up

```bash
rm -f /tmp/actions-runner-linux-x64-*.tar.gz \
      /tmp/per-user-corepack.sh /tmp/prewarm.sh /tmp/verify.sh
```

## Operations

### Housekeeping

`host-templates/gh-runner/runner-housekeeping` runs from cron at 03:30 UTC every
night. It cleans on Sundays, or any night the disk is at 70% or more, and only
while every runner is idle: it waits up to two hours, stops the runner services,
deletes regenerable caches (pnpm, runner tool and temp dirs, old runner versions,
unused Playwright browsers, stopped containers, old images, the build cache) and
starts the services again. It logs to `/var/log/runner-housekeeping.log`. Run it
by hand with `--now`; on a full disk add `RUNNER_HOUSEKEEPING_LOG=-`.

Only one maintenance run goes at a time: housekeeping and `runner-upgrade` share
`/run/runner-maintenance.lock`, and a run that finds it taken logs "skipped".

If `/etc/runner-housekeeping/heartbeat-url` (mode 600) holds an Uptime Kuma push
URL, as Kuma shows it or cut at the token, every run ends with a push: down when
the run was killed or the disk is still at 70% or more, up otherwise. Give the
Push monitor a heartbeat interval of 27 hours: a night that waits for busy
runners pushes up to about two hours late. A night with no push then raises an
alert too. The URL carries the monitor's token and never reaches the log.

```bash
pct exec <CTID> -- install -d -m 700 /etc/runner-housekeeping
pct exec <CTID> -- bash -c 'umask 077; cat > /etc/runner-housekeeping/heartbeat-url'  # paste, Enter, Ctrl-D
```

### Package updates

`host-templates/gh-runner/runner-upgrade` installs pending apt updates while the
runners are idle and stopped, then runs housekeeping. Start it detached so a
closed shell does not stop it:

```bash
pct push <CTID> host-templates/gh-runner/runner-upgrade /usr/local/sbin/runner-upgrade.new --perms 755
pct exec <CTID> -- mv -f /usr/local/sbin/runner-upgrade.new /usr/local/sbin/runner-upgrade
pct exec <CTID> -- systemd-run --unit=runner-upgrade --collect /usr/local/sbin/runner-upgrade
pct exec <CTID> -- tail -f /var/log/runner-upgrade.log
```

Unattended upgrades still install security updates daily and never reboot.

### Stop or restore a runner

```bash
systemctl disable --now actions.runner.<org>.runner-06.service \
    actions.runner.<owner>-<repo2>.<r2>-runner-06.service
systemctl enable --now actions.runner.<org>.runner-06.service \
    actions.runner.<owner>-<repo2>.<r2>-runner-06.service
```

Stop a runner only while it is idle. GitHub deletes a runner that has been
offline for 14 days; to bring one back after that, stop its unit,
`rm -f .runner* .credentials*` in its directory, rerun `config.sh` with
`--replace` and a new token, and start it.

### Switching between runner types

Workflows use `runs-on: ${{ vars.GH_RUNNER || 'ubuntu-latest' }}` with
`runner.environment` conditionals, so no workflow edit is needed to switch.

| Action                      | How                                             |
| --------------------------- | ----------------------------------------------- |
| Use self-hosted runners     | Set repo variable `GH_RUNNER` = `self-hosted`   |
| Use GitHub-hosted runners   | Set repo variable `GH_RUNNER` = `ubuntu-latest` |
| Use GitHub-hosted (default) | Delete the `GH_RUNNER` variable                 |

The variable lives under the org or repo's Settings, in Secrets and variables,
Actions, Variables.
