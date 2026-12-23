# AGENTS.md

Compose stacks and host files for a homelab. There is no application code here, only YAML, Markdown,
shell scripts and one Python check.

Merging to `main` redeploys all ten Portainer stacks, so keep stack changes small and validate them
before opening a pull request. The compose paths (`stacks/<name>/docker-compose.yaml`) must not move,
because Portainer reads them by path.

## Folders

```text
stacks/<name>/docker-compose.yaml   # one folder per Portainer stack
stacks/<name>/stack.env.example     # variables the stack needs, with placeholder values
stacks/portainer/                   # Portainer itself, started by hand
host-templates/                     # Compose files and scripts copied to hosts by hand
kubernetes/                         # guide and manifests of the kubeadm cluster (2025)
tools/                              # privacy check for pull requests, and its tests
```

## Checks

Run these before a pull request:

```bash
yamllint stacks/<name>
docker compose -f stacks/<name>/docker-compose.yaml config --no-interpolate
actionlint -shellcheck= -pyflakes=
npx markdownlint-cli2 README.md --config .markdownlint.json
python3 -m unittest discover -s tools
python3 tools/check_privacy.py --patterns-file <file>
```

`--no-interpolate` is needed because the real `stack.env` values are only in Portainer.
`check_privacy.py` reads the commits that are not on `origin/main` yet, so commit first. Its patterns
file stays outside the repo, and CI reads the same list from the `FORBIDDEN_PATTERNS` secret.

CI runs these on every pull request, with yamllint and Compose only for the stacks that changed. It adds
TruffleHog (leaked secrets) on `stacks/` and Trivy (critical vulnerabilities) on the images of those
stacks. Trivy also scans every image once a day. Pull requests are squash-merged.

## Compose conventions

- `docker-compose.yaml` as the file name, `services:` as the only required top-level key, no `version:`
- 4-space indentation, lines up to 120 characters, no `---` at the start
- `image`, `container_name` and `restart` on every service, with `container_name` equal to the service key
- `restart: unless-stopped`, or `always` for critical services
- `latest` image tags, because Watchtower updates the containers
- `TZ=America/New_York` for services that use the time zone, `PUID=0` and `PGID=0` for LinuxServer images
- Absolute host paths for volumes, under `/root/docker/`
- `network_mode: host` where it works, `bridge` with explicit `ports` for isolation, and
  `network_mode: service:<name>` to route a container through the VPN
- A `healthcheck` when the image supports one
- `security_opt: [no-new-privileges:true]` for sensitive services
- Quotes around ports, cron expressions and the strings `"true"` and `"false"`

## Secrets

- Secrets are `${VAR}` references, and their values are set in Portainer
- A stack with variables has a `stack.env.example` with placeholders
- `stack.env` and `.env` files are ignored by Git

## Commits

Conventional Commits, with the stack or area as the scope: `feat(media): add audiobookshelf`.
