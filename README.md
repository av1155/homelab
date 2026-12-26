# Homelab

[![CI](https://github.com/av1155/homelab/actions/workflows/ci.yaml/badge.svg)](https://github.com/av1155/homelab/actions/workflows/ci.yaml)

This is my homelab, a 3-node Proxmox virtualization cluster running about 100 Docker containers. The
main services move to another node by themselves when one goes down, and in a full power cut test the
whole lab shut down cleanly and came back without anyone touching it. Ten stacks deploy from this repo
when I merge a pull request.

| What                                                | Result                   |
| --------------------------------------------------- | ------------------------ |
| Failover to another node after a node shuts down    | 74 seconds               |
| Full recovery after a power outage, all monitors up | 7 minutes                |
| Containers restored from backup and booted          | 10 of 10                 |
| Replication to the other nodes                      | every 5 to 15 minutes    |
| Uptime checks                                       | 77                       |
| Deployed from this repo                             | 10 stacks, 37 containers |

![Network and infrastructure diagram](assets/Home-Infra.excalidraw.png)

_The lab with the 6-node Kubernetes cluster running, late 2025._

## High availability

Docker runs inside Proxmox containers (LXC), and Proxmox high availability (HA) manages the main ones:

- DNS
- Nginx Proxy Manager, the reverse proxy
- Portainer, which manages Docker on every host
- Vaultwarden, a self-hosted password manager
- the media server
- monitoring
- Dokploy, a self-hosted platform for deploying web apps
- UpSnap, for turning machines on over the network

Their disks replicate to the other two nodes with ZFS every 15 minutes, or every 5 for the password
manager. When a node goes down, its containers start on another one automatically. I measured 74 seconds
from shutting a node down to its containers running somewhere else, and failover has also worked in real
node failures.

## Power outages

The UPS reports to the NAS over USB, and the nodes and the Pi follow it over the network with NUT
(Network UPS Tools).

| Time on battery | What happens                                                   |
| --------------- | -------------------------------------------------------------- |
| 5 minutes       | The cluster turns off HA, then the three nodes shut down       |
| 8 minutes       | The Raspberry Pi shuts down                                    |
| 9 minutes       | The NAS shuts down and tells the UPS to switch its outlets off |

Switching the outlets off means every machine powers on by itself when the electricity is back. I
tested it by unplugging the UPS from the wall. Everything shut down in order, and all the monitors were
up about 7 minutes after the power returned.

## Backups

Proxmox backs up the containers to the NAS every morning, 7 daily and 1 monthly copy each. The backups
are protected by snapshots that can't be deleted for 7 days. Backups of the password vault and the
Raspberry Pi are also copied to OneDrive.

I restored all ten service containers from their backups into an isolated test container, and every one
of them booted. Nine were restored in about a minute or less.

## CI

A pull request has to pass these checks before it can merge:

- actionlint for the GitHub Actions workflows
- yamllint and `docker compose config` for the stacks it changes
- TruffleHog, which looks for leaked secrets
- a privacy check for internal addresses, MAC addresses and emails

Trivy scans the container images for critical vulnerabilities when a stack changes and once a day.

Merging to `main` deploys the stacks through Portainer webhooks (GitOps). Secrets are set in Portainer,
and each stack that needs them has a `stack.env.example`.

## Monitoring

- Uptime Kuma for uptime: 77 checks and email alerts, plus a second one on the Pi that watches the
  cluster from outside
- Beszel for server metrics: CPU, memory, disk and temperature on 12 systems
- Dozzle for container logs from 9 Docker hosts
- Prometheus and Grafana for metrics and dashboards of the media server

## Network

- Four VLANs to keep my own devices, the lab, IoT and untrusted devices apart
- Two AdGuard Home DNS servers that also block ads, one in the cluster and one on the Pi, kept in sync
- Cloudflare for public DNS and as a proxy, with Zero Trust logins (Cloudflare Access) in front of admin
  pages
- Nginx Proxy Manager as the reverse proxy, with automatic TLS certificates
- WireGuard VPN for remote access

## Kubernetes

I built and ran a 6-node kubeadm cluster on Proxmox VMs, with 3 control planes and 3 workers:

- kube-vip for a highly available control plane address
- MetalLB for load balancer IPs and NGINX Ingress for HTTP routing
- Longhorn for replicated storage, backed up to the NAS
- Argo CD for GitOps deployments
- Prometheus and Grafana for monitoring

The setup guide and manifests are in [`kubernetes/`](kubernetes/README.md).

![Grafana dashboard for the Kubernetes cluster](assets/Grafana.jpeg)

## Hardware

| Device                              | Specs                                  | Used for                                 |
| ----------------------------------- | -------------------------------------- | ---------------------------------------- |
| Intel NUC 12 Pro                    | i5-1240P, 32 GB RAM, 1 TB NVMe         | Proxmox node                             |
| Intel NUC 11                        | i5-1135G7, 32 GB RAM, 1 TB NVMe        | Proxmox node                             |
| Beelink EQi13 Pro                   | i5-13500H, 32 GB RAM, 1 TB NVMe        | Proxmox node, runs Plex                  |
| Synology DS423+                     | 2 x 12 TB hard drives, 2 x 400 GB NVMe | NAS for media and backups                |
| Raspberry Pi 5                      | 8 GB RAM                               | Second DNS server and outside monitoring |
| UniFi Express 7                     | 10 GbE and 2.5 GbE                     | Router and firewall                      |
| UniFi Flex 2.5G switches and U7 Pro | 2.5 GbE, Wi-Fi 7                       | Wired network and Wi-Fi                  |
| APC BE600M1                         | 330 W                                  | UPS battery backup                       |

## Stacks

| Stack              | What it runs                                                                                                                                               |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `dns`              | AdGuard Home (DNS and ad blocking), adguardhome-sync (keeps both servers the same)                                                                         |
| `homepage`         | Homepage (dashboard with links and status for every service)                                                                                               |
| `media`            | Plex (media server), Sonarr and Radarr (library management), Tdarr (video transcoding), Seerr (requests), Audiobookshelf (audiobooks), Houndarr and others |
| `media-monitoring` | Prometheus (metrics), Grafana (dashboards), cAdvisor and Node Exporter (container and host metrics)                                                        |
| `media-vpn`        | Gluetun (VPN gateway for containers), qBittorrent (torrent client)                                                                                         |
| `reverse-proxy`    | Nginx Proxy Manager (reverse proxy and TLS certificates)                                                                                                   |
| `upsnap`           | UpSnap (turns machines on with Wake-on-LAN)                                                                                                                |
| `utilities`        | Uptime Kuma (uptime checks), Beszel (server metrics), Dozzle (logs), PeaNUT (UPS status), IT-Tools (developer tools), OpenSpeedTest (network speed test)   |
| `vaultwarden`      | Vaultwarden (password manager) and its encrypted backups                                                                                                   |
| `wireguard`        | wg-easy (WireGuard VPN server with a web interface)                                                                                                        |

I wrote [Houndarr](https://github.com/av1155/houndarr), one of the apps in the media stack. It finds
missing movies and shows in small batches. My own web apps run here too, deployed with Dokploy.

## Screenshots

| Homepage                                   | Uptime Kuma                                         |
| ------------------------------------------ | --------------------------------------------------- |
| ![Homepage dashboard](assets/Homelab.jpeg) | ![Uptime Kuma status page](assets/Uptime-Kuma.jpeg) |

| Proxmox                                 | Beszel                                | Dozzle                             |
| --------------------------------------- | ------------------------------------- | ---------------------------------- |
| ![Proxmox cluster](assets/Proxmox.jpeg) | ![Beszel metrics](assets/Beszel.jpeg) | ![Dozzle logs](assets/Dozzle.jpeg) |

## Folders

- `stacks/`: the Compose files, one folder per stack
- `host-templates/`: Compose files and scripts I copy to hosts by hand
- `kubernetes/`: the Kubernetes guide and manifests
- `tools/`: the privacy check and its tests

## License

[MIT](LICENSE). You can find more of my work at [andreaventi.com](https://andreaventi.com).
