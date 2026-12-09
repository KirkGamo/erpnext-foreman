# Running Foreman locally

The Compose stack runs ERPNext v16.63.0 with the `foreman` app baked into a local image (`foreman-erpnext:dev`). It creates one site, `foreman.localhost`, with ERPNext and Foreman installed, and serves it at http://foreman.localhost:8080. Browsers resolve `*.localhost` to your own machine, so no hosts entry is needed.

Use that address, not `localhost:8080`: Desk loads at both, but live updates only connect when the address matches the site name.

Run every command below from the repository root in PowerShell. Compose reads `docker/.env` if it exists.

## Prerequisites

- Docker Desktop with the WSL 2 backend and Compose v2.23 or later
- About 8 GB of free disk space and 4 GB of memory for Docker
- Port 8080 free on the host

## Configure

Copy the example environment file and add your Anthropic API key. The two passwords default to `admin` and are only applied when the site and database are first created. Those defaults are for a local demo; set your own before sharing or hosting the stack.

```powershell
Copy-Item docker/.env.example docker/.env
```

The stack also starts without `docker/.env`; Foreman then has no API key.

A variable set in your shell wins over `docker/.env`. If `ANTHROPIC_API_KEY` is already set in the terminal you run Compose from, that key is the one the stack uses.

## First start

```powershell
docker compose -f docker/compose.yaml up -d --build
```

This builds the image, starts MariaDB and Redis, creates the site, then starts the web, realtime and worker services. Expect about three minutes on a machine that already has the base images, longer if Docker has to pull them first. The command returns once the site is ready.

Open http://foreman.localhost:8080 and sign in as `Administrator` with the `ADMIN_PASSWORD` value (default `admin`). The setup wizard and demo data are not part of this stack yet.

Check that every service is up:

```powershell
docker compose -f docker/compose.yaml ps -a
```

`configurator` and `create-site` are one-off jobs and should show `Exited (0)`; the rest should be `Up`.

## After changing the code

The app's code and built assets are part of the image, not mounted from your checkout, so a change only reaches the site after a rebuild. One command rebuilds the image, recreates the containers that use it and runs `bench migrate` (through `create-site`) before the web and worker services start again:

```powershell
docker compose -f docker/compose.yaml up -d --build
```

If the migration fails, the web and worker services stay down so that new code is never served against an old schema. Read the reason with `docker compose -f docker/compose.yaml logs create-site`, fix it and run the command again.

To run the migration again by hand:

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost migrate
```

## Running bench commands

```powershell
docker compose -f docker/compose.yaml exec backend bench --site foreman.localhost list-apps
```

For an interactive shell in the bench directory:

```powershell
docker compose -f docker/compose.yaml exec backend bash
```

## Logs

All services, following new output:

```powershell
docker compose -f docker/compose.yaml logs -f
```

One service, for example the site setup job:

```powershell
docker compose -f docker/compose.yaml logs create-site
```

## Stopping and starting

Stop the stack and keep the site and database:

```powershell
docker compose -f docker/compose.yaml down
```

Start it again (about 40 seconds; `create-site` runs a quick migrate each time):

```powershell
docker compose -f docker/compose.yaml up -d
```

## Full reset

This deletes the site, the database and the logs. The next `up` creates a fresh site.

```powershell
docker compose -f docker/compose.yaml down -v
```

```powershell
docker compose -f docker/compose.yaml up -d --build
```

To also remove the local image:

```powershell
docker image rm foreman-erpnext:dev
```
