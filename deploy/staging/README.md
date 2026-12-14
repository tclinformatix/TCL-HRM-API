# Staging

The developer guide (commands before pushing, deploying, releasing, the setup record) is the
Developer Book chapter *Part V — Delivery & Operations → CI/CD and staging*
(`Nexora Developer Documentations/NEXORA DELIVERY/ci-cd-and-staging/`).

A copy of Nexora on the production server, for testing: its own databases, Redis indices,
services and host names, filled with a fictional company.

| | Host | Folder in `/srv/nexora-staging` | Service |
|---|---|---|---|
| HRM API | staging-hrm-api.tclinformatix.com | `hrm-api` | `nexora-staging-hrm`, `-worker`, `-beat` |
| ERP API | staging-erp-api.tclinformatix.com | `erp-api` | `nexora-staging-erp`, `-worker`, `-beat` |
| AI | staging-ai.tclinformatix.com | `ai` | `nexora-staging-ai`, `-worker` |
| Web | staging-hrm.tclinformatix.com | `frontend` | `nexora-staging-web` |

Pushing a repository's `staging` branch deploys it. Deploying
keeps the data. HRM's "Reset staging" workflow, run by hand, empties the HRM and ERP
databases and seeds them again: everything entered on staging is lost.

## Sign in

Passwords are in `/srv/nexora-staging/demo.env`: `ADMIN_PASSWORD` for TCL10001,
`DEMO_PASSWORD` for everyone else.

| User | Who |
|---|---|
| TCL10001 | Superuser |
| MTX1001 | HR manager, every permission |
| MTX2001 | Production manager, no extra permissions |
| MTX2004 | Machine operator, no extra permissions |

## What keeps it off production

- `settings/staging.py` in all three backends refuses to start on a database whose name
  does not end in `-STAGING`, or on a Redis index that is not staging's (HRM 8 and 9,
  ERP 14, AI 15).
- The wipe and seed commands (`reset_staging`, `seed_demo_company`) run on staging only.
- Postgres role `nexora_staging` owns staging's databases and nothing else.
- Everything runs as the user `nexora-staging`, which cannot read `/root`. As root it can run
  only `nexora-staging-ctl`, which restarts staging's services. Its Redis is its own, on 6390.
  To change a unit or that script: pull `/root/nexora-staging-setup`, run `setup.sh` again.
- All services together may use 3 GB, and the kernel kills them before production's.

Staging has no mail accounts, so it mails nobody.

## Set it up

Adds to the production server, so pick a quiet hour and check first that about 3 GB of
memory and 15 GB of disk are free (`free -h`, `df -h`).

1. **DNS.** Point the four hosts above at the server.
2. **Branches.** Make a `staging` branch in all four repositories, with this work merged.
3. **User and clones.** Staging runs as `nexora-staging`, which cannot read production's
   files in `/root`. Root keeps its own copy of the setup files, so that nothing staging can
   change ever runs as root.

   ```bash
   git clone -b staging git@github.com:tclinformatix/TCL-HRM-API.git /root/nexora-staging-setup  # root's key
   bash /root/nexora-staging-setup/deploy/staging/setup.sh --user

   sudo -iu nexora-staging          # until the `exit` below
   # One read-only deploy key per repository (GitHub allows a key on one repository only):
   for r in hrm-api erp-api ai frontend; do ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/repo-$r; done
   # ~/.ssh/config: a `Host github-<r>` block per key (HostName github.com, IdentityFile
   # ~/.ssh/repo-<r>, IdentitiesOnly yes). Add each .pub as a deploy key, write access off.
   git clone -b staging git@github-hrm-api:tclinformatix/TCL-HRM-API.git hrm-api
   git clone -b staging git@github-erp-api:tclinformatix/TCL-NEXORA-ERP-API.git erp-api
   git clone -b staging git@github-ai:tclinformatix/TCL-AGENTIC-AI.git ai
   git clone -b staging git@github-frontend:tclinformatix/TCL-HRM-SITE.git frontend
   ```

   Still as that user, install [nvm](https://github.com/nvm-sh/nvm#install--update-script) and
   the Node version production uses (`node -v` as root), then `nvm alias default` it.

4. **Environment files**, as the same user. Replace every `CHANGE_ME`. Do not start from
   production's files.

   ```bash
   cd ~
   cp hrm-api/deploy/staging/examples/hrm-api.example hrm-api/.env
   cp hrm-api/deploy/staging/examples/erp-api.example erp-api/.env
   cp hrm-api/deploy/staging/examples/ai.example ai/.env
   cp hrm-api/deploy/staging/examples/frontend.example frontend/.env.production.local
   cp hrm-api/deploy/staging/examples/demo.example demo.env
   exit
   ```

   The database password, `REDIS_SERVER_PASSWORD` and `SERVICE_AUTH_SECRET` are the same in
   all three `.env` files. None is production's.

5. **Databases, dependencies, services**, as root:
   `bash /root/nexora-staging-setup/deploy/staging/setup.sh`.
   It lists databases the staging role could connect to. If production's are
   listed, Postgres still lets any role open a connection there (it can read nothing).
   To close that, for each one, first make sure production's own role owns it or has been
   granted CONNECT, then `REVOKE CONNECT ON DATABASE "..." FROM PUBLIC`.
6. **nginx and certificates**, as root:
   `bash /root/nexora-staging-setup/deploy/staging/setup.sh --nginx`.
7. **GitHub**, in each repository: an environment named `staging`, holding the secrets
   `VPS_HOST`, `VPS_USER` (`nexora-staging`), `VPS_SSH_KEY` (a new key, its public half in
   `/srv/nexora-staging/.ssh/authorized_keys`; not production's) and `VPS_PORT`; then a repository variable
   `STAGING_READY` = `true`.
   - Web: secrets `E2E_USERNAME` (`MTX1001`) and `E2E_PASSWORD`.
   - HRM and ERP: secret `APP_DISPATCH_TOKEN` (a fine-grained token, *Contents: write* on
     the app's repository) and variable `APP_DISPATCH_READY` = `true`, so that a deploy
     starts the app's tests.
   - App: secrets `NEXORA_CONTRACT_USER` (`MTX1001`) and `NEXORA_CONTRACT_PASSWORD`,
     and variable `STAGING_READY` = `true`.
8. **First deploy.** Run "Deploy to staging" by hand: HRM, then ERP, AI and web. Then run
   HRM's "Reset staging", which seeds everything in the right order.

## Check it

- Production is untouched: before and after step 5 and after the first reset, compare
  `redis-cli -a ... INFO keyspace` for indices 0 to 5 (counts drift a little with traffic;
  none may drop to nothing) and a few row counts in production's databases.
- <https://staging-hrm.tclinformatix.com> signs in as MTX1001 and lists 51 employees.
- The app's *Staging checks* workflow (`nightly.yml`), started by hand, passes "App against staging API".

## When something is wrong

```bash
systemctl status 'nexora-staging-*'
journalctl -u nexora-staging-hrm -n 100
sudo -u nexora-staging bash /srv/nexora-staging/hrm-api/deploy/staging/reset.sh   # wipe and reseed now
```

To stop all of it: `systemctl stop 'nexora-staging-*'`.
To remove it: `systemctl disable --now` each unit, delete
`/etc/systemd/system/nexora-staging*`, `/etc/nginx/sites-enabled/nexora-staging`,
`/etc/sudoers.d/nexora-staging`, `/usr/local/sbin/nexora-staging-ctl` and the user with
its folder (`userdel -r nexora-staging`), and drop the three databases and the role.
