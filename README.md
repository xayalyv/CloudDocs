# CloudDocs

A small private document cloud, similar to Google Drive, built layer by layer on my own laptop:
virtual machines (**IaaS**), a Docker platform (**PaaS**) and a web application (**SaaS**).

Individual project for the **Cloud Technologies** course. Author: **Khayal Aliyev**.

[![CloudDocs demo video](docs/thumbnail.png)](docs/clouddocs-demo.mp4)

▶ [Watch the 20-second demo video](docs/clouddocs-demo.mp4)

---

## What it does

- Every user has a **private space**: upload, search, view, download, edit and delete documents.
- Editing a file creates a **new version** (version 1 → 2), and every file gets a **SHA-256 checksum**.
- Users are **isolated**: if user2 opens a document of user1, the server answers **404**.
- A normal user cannot open the admin panel (**403**, the attempt is logged as `ADMIN_DENIED`).
- The **admin** sees and manages the documents and activity of all users.
- Every action is written to an **activity log** with time and IP address.

## Architecture

![CloudDocs architecture](docs/architecture.png)

| Layer | What I built |
|---|---|
| **IaaS** | VMware Workstation 17 with 3 VMs. Server `cloud-docs-01`: Ubuntu Server 24.04.5, 2 vCPU, 2 GB RAM, 25 GB OS disk (LVM) + 10 GB data disk at `/srv/data`. Two Ubuntu Desktop clients: `client-01` (user1) and `client-02` (user2, a full clone of client-01 with a new hostname and machine-id). |
| **PaaS** | Docker Engine + Docker Compose with 3 containers: **nginx** (Nginx 1.27, HTTPS reverse proxy), **app** (Python 3.12, Flask, Gunicorn), **db** (PostgreSQL 16). |
| **SaaS** | The CloudDocs web application, used in the browser at `https://<server-ip>`. |

**Network:** the server has two network cards. *Host-only* (static IP) is the private network for users and the admin.
*NAT* is used only for updates and Docker images. All three VMs and the Windows host are on the same Host-only network.

**One request, step by step:** browser → HTTPS → nginx → app (checks the session and the owner) → PostgreSQL → file on the data disk → back to the browser.

## Screenshots

| | |
|---|---|
| ![Log in](docs/screenshots/1-login.png) | ![My documents](docs/screenshots/2-my-documents.png) |
| Log in | A user sees only their own documents |
| ![Version 2](docs/screenshots/3-document-version-2.png) | ![Admin panel](docs/screenshots/4-admin-panel.png) |
| After editing: version 2 and SHA-256 | Admin panel: all documents with the owner |
| ![404](docs/screenshots/5-other-users-file-404.png) | ![403](docs/screenshots/6-admin-page-403.png) |
| user2 opens user1's document: 404 | A normal user opens /admin: 403 |

*Screenshots use demo accounts and demo files.*

## Security

- **HTTPS only** (HTTP → HTTPS redirect), TLS 1.2 / 1.3, security headers (HSTS, CSP, X-Frame-Options, nosniff).
- **Firewall (UFW):** deny all incoming; only 22, 80 and 443 from the private network.
- **SSH with keys only**, password and root login disabled.
- Nginx publishes ports **only on the Host-only IP**. Docker writes its own firewall rules before UFW, so binding to one IP was important.
- **PostgreSQL has no published port** and sits on an `internal` Docker network with no Internet.
- Passwords are hashed (scrypt), **CSRF tokens** on every form, **login rate limit** (5 per minute per IP).
- The owner (or the admin role) is checked **on the server for every request**.
- Files are stored on disk under **random names**; the real name and owner are in the database.
- The app container runs as a **non-root user**. Secrets are only in `.env` (not in this repository).
- **Nightly backups** of the database and the documents (last 7 kept).

## Roles

| Role | Can do |
|---|---|
| User | Works only with their own documents. Other users' documents are invisible (404). `/admin` gives 403. |
| Admin | Everything a user can do, plus all users, all documents and the full activity log. |

The admin role **cannot** be taken through the website. It is given only on the server:

```bash
./scripts/make_admin.sh <username>            # give admin rights
./scripts/make_admin.sh <username> --remove   # back to a normal user
./scripts/admin_report.sh 20                  # users, documents and the last 20 events
```

## Run it yourself

Requirements: Ubuntu Server 24.04, Docker Engine with the Compose plugin, a data disk mounted at `/srv/data`.

```bash
git clone <this repository> clouddocs && cd clouddocs

# 1. Create .env with random secrets (never commit this file)
./scripts/init_env.sh            # then set HOST_IP in .env to your server IP

# 2. Create a self-signed TLS certificate for the server IP
./scripts/gen_cert.sh <server-ip>

# 3. Prepare folders on the data disk (the app container runs as UID 1000)
sudo mkdir -p /srv/data/documents /srv/data/postgres /srv/data/backups
sudo chown 1000:1000 /srv/data/documents
sudo chown $USER:$USER /srv/data/backups

# 4. Build and start the platform
docker compose up -d --build
docker compose ps                 # 3 containers "Up", db "healthy"
curl -k https://<server-ip>/health
```

Open `https://<server-ip>` in a browser. The certificate is self-signed, so the browser shows a warning the first time.

Nightly backup (cron, 02:00):

```bash
0 2 * * * /home/<user>/clouddocs/scripts/backup.sh >> /home/<user>/clouddocs-backup.log 2>&1
```

## Tests

15 test cases, all passed. The negative tests check that the system **refuses** an action.

| ID | Test | Result |
|---|---|---|
| TC-01 | VM starts, SSH login works | Passed |
| TC-02 | Ping from host to VM | 4/4 replies |
| TC-03 | VM reaches the Internet through NAT | Passed |
| TC-04 | Data disk is mounted again after reboot | Passed |
| TC-05 | `docker compose ps` and `/health` | 3 Up, db healthy, "ok" |
| TC-06 | Upload, search, view, download, delete | All work, all logged |
| TC-07 | Firewall rules | Active, default deny |
| TC-08 | **Negative:** SSH with a password | Permission denied |
| TC-09 | Backup script + cron | Failed first, passed after a fix |
| TC-10 | Updates and reboot | Containers start automatically |
| TC-11 | user1 on client-01: upload, edit, delete | Version 2, logged |
| TC-12 | **Negative:** user2 opens user1's document | 404 Not Found |
| TC-13 | **Negative:** normal user opens /admin | 403, `ADMIN_DENIED` logged |
| TC-14 | Admin edits and deletes other users' files | Works, owner shown in the log |
| TC-15 | Activity log shows both clients | Both client IPs visible |

## Problems I solved

1. **Backups were not created** – "Permission denied": the backup folder belonged to root, but the script runs as a normal user. Fixed with `chown`.
2. **SSH login was refused** – I used a wrong user name from an example command.
3. **Linux commands failed** – I typed them in Windows PowerShell instead of the VM. Now I always check the prompt first.

## Project structure

```
clouddocs/
├── docker-compose.yml      # PaaS: nginx, app, db, networks, volumes
├── .env.example            # configuration template (the real .env is not in the repo)
├── nginx/default.conf      # reverse proxy, TLS, security headers, rate limit
├── app/
│   ├── Dockerfile          # Python 3.12 image, non-root user
│   ├── requirements.txt
│   ├── app.py              # Flask application: models, routes, access checks
│   ├── templates/          # HTML pages
│   └── static/             # CSS and images
├── scripts/                # init_env, gen_cert, backup, make_admin, admin_report
└── docs/                   # architecture diagram, screenshots, demo video
```

## Moving to a real cloud

VM → EC2, disks → EBS, UFW → Security Groups, PostgreSQL → RDS, containers → ECS / Fargate,
Nginx → Load Balancer + ACM, files → S3, admin → IAM roles.

---

Official documentation for Docker, Flask, Nginx and PostgreSQL was used as technical reference. Claude AI was also used as a supplementary learning and troubleshooting assistant. All implementation, configuration, testing and verification were carried out by me.
