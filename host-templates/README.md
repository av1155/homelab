# Host templates

Compose files and scripts that I copy to a host by hand, outside of Portainer.

To use a Compose template, copy it to the host as `docker-compose.yaml`, fill in the variables and run
`docker compose up -d`.

## agents

The base containers for a Docker host:

- `beszel-agent`: server metrics (CPU, memory, disk, network and temperatures)
- `portainer-agent`: lets Portainer manage Docker on the host
- `dozzle-agent`: container logs
- `dockerproxy`: read-only access to the Docker API, for Homepage and others
- `watchtower`: image updates, reported in Slack

## nodes

A Tdarr node, which transcodes video for the Tdarr server in the `media` stack. It uses the Intel GPU
through VA-API and runs on two containers, `ct-tdarr-node-01` and `ct-tdarr-node-02`.

## gh-runner

Maintenance scripts for self-hosted GitHub Actions runners:

- `runner-housekeeping` and its cron file clean the caches at night while the runners are idle, and can
  report to Uptime Kuma
- `runner-upgrade` installs apt updates while the runners are idle and stopped
