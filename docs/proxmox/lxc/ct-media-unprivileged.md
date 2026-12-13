# Unprivileged LXC for Media Server

<!--toc:start-->

- [Unprivileged LXC for Media Server](#unprivileged-lxc-for-media-server)
    - [Prepare the LXC Environment](#prepare-the-lxc-environment)
    - [Create the NAS Shared Folder for NFS](#create-the-nas-shared-folder-for-nfs)
    - [Configure NFS Permissions on the NAS](#configure-nfs-permissions-on-the-nas)
    - [Mount the NFS Folder](#mount-the-nfs-folder)
    - [Enable Intel iGPU passthrough for VAAPI/QSV in LXC on Proxmox](#enable-intel-igpu-passthrough-for-vaapiqsv-in-lxc-on-proxmox)
    - [Pass Intel iGPU and TUN device into the LXC](#pass-intel-igpu-and-tun-device-into-the-lxc)
        - [GPU (Intel iGPU)](#gpu-intel-igpu)
        - [VPN (qBittorrent via Gluetun)](#vpn-qbittorrent-via-gluetun)
    - [Docker Container Environment (inside CT)](#docker-container-environment-inside-ct)
    - [Plex Streaming & Downloads Transcode Directories (inside CT)](#plex-streaming--downloads-transcode-directories-inside-ct)
        - [Local SSD transcode directory for live streaming](#local-ssd-transcode-directory-for-live-streaming)
        - [NFS Mount for Plex Downloads Transcode](#nfs-mount-for-plex-downloads-transcode)
    - [Ownership / PUID-PGID policy](#ownership--puid-pgid-policy)
    - [Example Container Config (`/etc/pve/lxc/<vmid>.conf`)](#example-container-config-etcpvelxcvmidconf)

<!--toc:end-->

---

## Prepare the LXC Environment

Update and upgrade:

```bash
apt update -y && apt upgrade -y
reboot
```

Install Docker using the apt repository:

> Run the following command to uninstall all conflicting packages:
>
> ```bash
> for pkg in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do sudo apt-get remove $pkg; done
> ```

1. Set up Docker's apt repository.

    ```bash
    # Add Docker's official GPG key:
    sudo apt-get update
    sudo apt-get install ca-certificates curl
    sudo install -m 0755 -d /etc/apt/keyrings
    sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    sudo chmod a+r /etc/apt/keyrings/docker.asc

    # Add the repository to Apt sources:
    echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu \
    $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | \
    sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
    sudo apt-get update
    ```

2. Install the Docker packages.

    ```bash
    sudo apt-get install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    ```

---

## Create the NAS Shared Folder for NFS

On a Synology NAS:

`Control Panel > Shared Folder > Create > Create Shared Folder`:

- Do **not** enable encryption
- Do **not** enable data checksum for advanced data integrity
- Do **not** enable file compression
- Leave permissions at the default (no need to tick any boxes)

> Permissions don’t matter here, since we use **NFS squash = map all users to admin** in the next step.  
> This forces all clients (Proxmox + containers) to access the share as `admin`, avoiding UID/GID mismatch issues.
> Only adjust Synology permissions here if you want to **explicitly deny access** to certain users or groups.

---

## Configure NFS Permissions on the NAS

`Control Panel > Shared Folder > media-folder > Edit`:

`NFS Permissions > Create`:

- Hostname or IP: `<YOUR-HOMELAB-SUBNET>.0/24`
- Privilege: Read/Write
- Squash: Map all users to admin
- Security: sys
- [x] Enable asynchronous

> This avoids UID/GID mismatch headaches and makes the share portable.

---

## Mount the NFS Folder

1. On the Proxmox host

    Make the mountpoint:

    ```bash
    mkdir -p /mnt/nas-media
    ```

    Add to `/etc/fstab`:

    ```bash
    <YOUR-NAS-IP>:/volume1/media-test /mnt/nas-media nfs defaults,_netdev,nofail,x-systemd.automount 0 0
    ```

    > If you have NFS 4.1 enabled in settings, then use the following instead:
    >
    > ```bash
    > <YOUR-NAS-IP>:/volume1/media-test /mnt/nas-media nfs vers=4.1,_netdev,nofail,x-systemd.automount 0 0
    > ```

    Mount immediately (without reboot):

    ```bash
    mount -a
    ```

    Check:

    ```bash
    df -h | grep nas-media
    ls -ld /mnt/nas-media
    ```

2. Pass it into your unprivileged CT

    Edit `/etc/pve/lxc/<vmid>.conf`:

    ```txt
    lxc.mount.entry: /mnt/nas-media mnt/nas-media none bind,create=dir
    ```

    Inside the CT you’ll now see it as `/mnt/nas-media`.

---

## Enable Intel iGPU passthrough for VAAPI/QSV in LXC on Proxmox

1. On the Proxmox Host (not inside CT)

    Install Intel GPU drivers and tools:

    ```bash
    apt update
    sed -i -E '/^deb /s/\bmain contrib\b/& non-free non-free-firmware/' /etc/apt/sources.list

    apt update
    apt install -y \
        intel-media-va-driver-non-free \
        intel-gpu-tools \
        intel-microcode \
        libdrm-intel1 \
        linux-headers-amd64 \
        vainfo
    ```

2. Reboot the node

    ```bash
    reboot
    ```

3. After reboot, confirm iGPU is present:

    ```bash
    lspci | grep VGA
    ```

4. Check DRM device nodes:

    ```bash
    ls -l /dev/dri
    ```

    Should show `card0` and `renderD128`.

5. Validate hardware codecs:

    ```bash
    vainfo
    ```

## Pass Intel iGPU and TUN device into the LXC

### GPU (Intel iGPU)

**Option 1: Proxmox ≥8.2 (WebUI)**

1. CT → **Resources → Add → Device Passthrough**
2. Add separately:
    - `/dev/dri/card0`
    - `/dev/dri/renderD128`

**Option 2: Manual edit (/etc/pve/lxc/<vmid>.conf)**

```txt
dev0: /dev/dri/card0
dev1: /dev/dri/renderD128
```

**Inside the CT, verify:**

```bash
ls -l /dev/dri
```

You should see `card0` and `renderD128`

```bash
apt update && apt install -y vainfo intel-media-va-driver-non-free i965-va-driver-shaders
vainfo
```

`vainfo` should list Intel hardware codecs.

---

### VPN (qBittorrent via Gluetun)

To use a VPN container, also pass `/dev/net/tun` into the CT:

**Option 1: WebUI**

- CT → **Resources → Add → Device Passthrough** → `/dev/net/tun`

**Option 2: Manual edit (/etc/pve/lxc/<vmid>.conf)**

```txt
dev2: /dev/net/tun
```

---

## Docker Container Environment (inside CT)

At this point, Docker can see both `/mnt/nas-media` and the GPU/TUN devices.  
Sample docker-compose snippet for Plex:

```yaml
services:
    plex:
        image: ghcr.io/linuxserver/plex:latest
        network_mode: host
        devices:
            - /dev/dri:/dev/dri
        environment:
            - TZ=America/New_York
            - PUID=0
            - PGID=0
        volumes:
            - /mnt/nas-media:/media
            - /root/docker/plex:/config
```

---

## Plex Streaming & Downloads Transcode Directories (inside CT)

### Local SSD transcode directory for live streaming

Streaming transcodes go to a ZFS dataset on the node's local NVMe pool, bound into the CT.
Plex's [transcoder settings](https://support.plex.tv/articles/transcoder/) say the temporary
directory needs free space roughly equal to the source file plus 100 MB and should not sit on
a network share. A RAM `tmpfs` counts against the CT's memory limit: the earlier 6 GiB one, in
this CT when it had 8 GiB, filled to 5.5 GiB in one night (12 to 13 Dec 2026) and pushed the
other apps into swap.

1. **On every Proxmox node** (the bind is fail-closed, so the CT can only fail over to a node that has it):

    ```bash
    zfs create -o quota=200G -o atime=off nvme-zfs/plex-transcode
    chown 100000:100000 /nvme-zfs/plex-transcode # root inside the unprivileged CT
    ```

    PVE manages only guest volumes on `nvme-zfs`, so this dataset is neither replicated nor
    backed up. The 200G quota covers several worst-case transcodes (the largest library file is
    about 35 GiB) and keeps a runaway from filling the pool that holds every guest disk.

2. **In `/etc/pve/lxc/<vmid>.conf`:**

    ```txt
    lxc.mount.entry: /nvme-zfs/plex-transcode mnt/plex-transcode none bind,create=dir
    ```

3. **Restart the CT before the stack deploys the new volume.** If `/mnt/plex-transcode` is not a
   mount when Plex starts, Docker creates an empty folder on the CT's root disk and Plex
   transcodes there, outside the quota. The CT is HA-managed and `pct reboot` bypasses HA, so
   take it out of HA for the restart, and wait until HA has let go of it before rebooting:

    ```bash
    ha-manager set ct:<vmid> --state ignored
    until ! grep -q '"ct:<vmid>"' /etc/pve/ha/manager_status; do sleep 2; done # the CRM dropped it
    sleep 20 # one more LRM round on the new status
    pct reboot <vmid> &&
        pct exec <vmid> -- findmnt -n -o SOURCE,FSTYPE /mnt/plex-transcode | grep -qx 'nvme-zfs/plex-transcode zfs' &&
        ha-manager set ct:<vmid> --state started
    ```

    If the reboot or the mount check fails, the CT stays out of HA: fix the cause, start it with
    `pct start <vmid>`, then set it back to `started`.

4. **In `stacks/media/docker-compose.yaml`**, Plex maps it and gets a memory cap so a runaway
   transcode cannot starve the other apps in the CT:

    ```yaml
    plex:
        mem_limit: 8g
        memswap_limit: 8g
        volumes:
            - /mnt/plex-transcode:/transcode
            - /mnt/plex-nfs-transcode:/nfs-transcode
    ```

---

### NFS Mount for Plex Downloads Transcode

1. **On the NAS (Synology):**  
   Create a shared folder (e.g. `plex-transcode`) under `/volume2/proxmox-ha-storage`.

    Set NFS permissions:
    - Host/IP: `<YOUR-HOMELAB-SUBNET>.0/24`
    - Privilege: **Read/Write**
    - Squash: **Map all users to admin**
    - Security: **sys**
    - [x] Enable asynchronous
    - [x] Allow connections from non-privileged ports (>1024)
    - [x] Allow users to access mounted subfolders

    These options are required when mounting subfolders (e.g. `/plex-transcode`) inside an unprivileged CT.

---

2. **On Proxmox Datacenter UI:**
    - Add storage: **Datacenter → Storage → Add → NFS**
    - Server: `192.168.x.x` (NAS IP)
    - Export: `/volume2/proxmox-ha-storage`
    - Content: **Disk image, Container** (or leave as needed)

---

3. **On Proxmox host / LXC config:**  
   Mount the same export on every node with an fstab automount, then bind the subdir into your CT:

    ```txt
    # /etc/fstab on every node
    <NAS-IP>:/volume2/proxmox-ha-storage /mnt/nas-ha nfs vers=4.1,_netdev,nofail,x-systemd.automount,x-systemd.mount-timeout=10min,retry=10 0 0

    # /etc/pve/lxc/<vmid>.conf
    lxc.mount.entry: /mnt/nas-ha/plex-transcode mnt/plex-nfs-transcode none bind,create=dir
    ```

    Bind from the automount (`/mnt/nas-ha`). PVE mounts storages such as `/mnt/pve/nas-ha-nfs`
    asynchronously, so a bind on that path fails at once when the NAS is late; the automount makes
    the CT start wait for the NAS instead. Inside the CT, the directory is available at
    `/mnt/plex-nfs-transcode`.

---

Then, set in Plex Web UI:

- **Settings → Transcoder → Transcoder temporary directory** → `/transcode`
- **Settings → Transcoder → Downloads temporary directory** → `/nfs-transcode`

This ensures:

- **Local SSD (`/transcode`)** holds streaming transcodes, outside the CT's memory and sized for whole sessions.
- **NFS (`/nfs-transcode`)** holds transcoded downloads until clients fetch them. Plex's article
  advises against a network share for this directory too. It stays on the NAS by choice: nobody
  watches a download while it transcodes, and the files stay reachable from whichever node runs the CT.

---

## Ownership / PUID-PGID policy

- **Run all containers as `PUID=0` and `PGID=0`** in compose.
- Local config paths (e.g. `/root/docker/...`) should be owned by `root:root`:
    ```bash
    chown -R 0:0 /root/docker
    ```
- The **NFS share** on Synology uses **Squash: map all users to admin**, so files appear
  as `root:root` on the CT and are writable from containers without UID/GID juggling.
- This is safe here because you’re in an **unprivileged LXC** (root inside CT is
  mapped and contained on the host).

---

## Example Container Config (`/etc/pve/lxc/<vmid>.conf`)

```txt
arch: amd64
cores: 8
dev0: /dev/dri/card0
dev1: /dev/dri/renderD128
dev2: /dev/net/tun
features: nesting=1
hostname: ct-media
memory: 12288
net0: ...
onboot: 1
ostype: ubuntu
rootfs: ...
swap: 2048
unprivileged: 1
lxc.mount.entry: /mnt/nas-media mnt/nas-media none bind,create=dir
lxc.mount.entry: /mnt/nas-ha/plex-transcode mnt/plex-nfs-transcode none bind,create=dir
lxc.mount.entry: /mnt/nas-ha/tdarr-cache mnt/tdarr-cache none bind,create=dir
lxc.mount.entry: /nvme-zfs/plex-transcode mnt/plex-transcode none bind,create=dir
```

---
