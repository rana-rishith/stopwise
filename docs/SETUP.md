# Setup guide

Everything needed to install, configure, run, deploy and publish Route Optimizer, in one place.

1. [What you need](#1-what-you-need)
2. [How the code is organised](#2-how-the-code-is-organised)
3. [Run it on your PC](#3-run-it-on-your-pc)
4. [Settings (.env)](#4-settings-env)
5. [External services and API keys](#5-external-services-and-api-keys)
6. [Docker](#6-docker)
7. [REST API](#7-rest-api)
8. [Command line](#8-command-line)
9. [Tests, lint and benchmark](#9-tests-lint-and-benchmark)
10. [Push to GitHub](#10-push-to-github)
11. [Troubleshooting](#11-troubleshooting)

---

## 1. What you need

| Tool | Needed for | Get it |
|---|---|---|
| Python 3.10 to 3.14 | running the app and tests | https://www.python.org/downloads/ (tick "Add python.exe to PATH") |
| Git | pushing to GitHub | https://git-scm.com/download/win |
| Docker Desktop (optional) | the Docker setup in section 6 | https://www.docker.com/products/docker-desktop/ (uses WSL 2 on Windows) |
| GitHub CLI (optional) | one-command repository creation | `winget install GitHub.cli` |
| OpenRouteService key (optional) | steadier road times and geocoding | section 5 |

Check what you have:

```powershell
python --version
git --version
docker --version          # only for Docker
```

No API key is needed to run the project. Out of the box it uses free services that need no account.

---

## 2. How the code is organised

The package is split into layers. A layer only calls the layers below it.

```
route-optimizer/
├── README.md  GLOSSARY.md              overview, every short form explained
├── pyproject.toml                        package, dependencies, test and lint settings
├── .env.example                          every setting, with comments; copy to .env
├── Dockerfile  docker-compose.yml  .dockerignore
├── alembic.ini                           database migration settings
├── scripts/
│   └── check_secrets.py                  blocks .env files and API keys from being committed
├── data/samples/orders-sample.csv        example import file (the rest of data/ is local only)
├── docs/                                 SETUP.md (this guide)
├── tests/
│   ├── optimizer/                        solver: constraints, engines, feasibility
│   ├── services/                         business rules against a real database
│   ├── web/                              pages, REST API, security fixes (HTTP level)
│   └── integrations/                     API-key providers, secrets kept out of git
└── src/route_optimizer/
    ├── web/                              presentation: the HTML application
    │   ├── app.py                        create_app(): middleware, templates, static files, routers
    │   ├── deps.py  middleware.py        sign-in, RBAC checks, CSRF; security headers, body limit
    │   ├── controllers/                  one file per screen group (orders, planning, dispatch, ...)
    │   ├── templates/                    Jinja pages, one folder per screen group
    │   │   └── layout/                   base.html, macros.html, error page, logo
    │   └── static/
    │       ├── css/                      app.css imports base/, layout/, components/, pages/, utilities/
    │       └── js/                       core/ (shared), components/ (map), pages/ (one per screen), sw.js
    ├── api/v1.py                         presentation: REST API (JSON), OpenAPI at /api/docs
    ├── services/                         application: AuthService, OrderService, RoutePlanningService, ...
    ├── optimizer/                        domain logic: CVRPTW solver, to 2.4
    ├── repositories/                     persistence: base.py (Repository[T]) + one file per entity
    ├── models/                           the nine domain entities, one file each, plus enums.py and base.py
    ├── integrations/                     outside services: geocoding.py, routing.py, google_maps.py
    ├── core/                             config, db, security, audit, timeutil
    ├── cli/                              main.py (commands), seed.py (demo data), bench.py
    ├── migrations/                       Alembic schema versions
    └── main.py                           ASGI entry point for uvicorn
```

Where to look for a change:

| I want to change... | Edit |
|---|---|
| a colour, spacing or font | `web/static/css/base/tokens.css` |
| how a page looks | `web/templates/<area>/...html` and `web/static/css/components/` |
| what a button does on the driver phone | `web/static/js/pages/driver.js` |
| a business rule (who may approve, what counts as late) | `services/` |
| the solver | `optimizer/` |
| a table or column | `models/<entity>.py`, then add a migration in `migrations/versions/` |
| a setting | `core/config.py` and `.env.example` |

---

## 3. Run it on your PC

### Windows (PowerShell)

```powershell
cd route-optimizer
python -m venv .venv
.\.venv\Scripts\Activate.ps1            # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
python -m pip install --upgrade pip
pip install -e ".[dev]"
copy .env.example .env                   # optional; every setting has a default
route-optimizer init-db --seed           # database + demo data for today and tomorrow
route-optimizer serve                    # http://127.0.0.1:8000
```

### macOS / Linux

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
route-optimizer init-db --seed
route-optimizer serve
```

Stop the server with `Ctrl+C`. Next time you only need to activate the virtual environment and run `route-optimizer serve`.

### Demo accounts

Demo passwords only; change them under **Password** after signing in.

| Role | Email | Password |
|---|---|---|
| Administrator | admin@routeoptimizer.local | Admin@Route2026 |
| Dispatcher | dispatcher@routeoptimizer.local | Dispatch@Route2026 |
| Operations Manager | manager@routeoptimizer.local | Manager@Route2026 |
| Driver (4) | driver1@routeoptimizer.local to driver4@ | Driver@Route2026 |

### Start again with fresh demo data

Stop the server, delete `data\route_optimizer.db`, then run `route-optimizer init-db --seed` again. The demo data is only added to an empty database.

### Try it on a phone

GPS and the offline page cache only work over `https://` or on `localhost` (a browser rule). Two free options:

* `cloudflared tunnel --url http://localhost:8000` (install with `winget install Cloudflare.cloudflared`) prints an `https://....trycloudflare.com` link to open on the phone.
* Chrome's USB port forwarding (`chrome://inspect` on the PC, phone plugged in) makes the phone see `localhost:8000`.

With Docker, `docker compose --profile tunnel up -d` does the first option for you (section 6).

**Warning:** a tunnel makes the app public. If you loaded the demo data, anyone with the link can sign in with the demo passwords from the README. Use USB port forwarding, or change every demo password before you start a tunnel.

---

## 4. Settings (.env)

All settings are environment variables. The easiest way to set them is a `.env` file in the repository folder:

```powershell
copy .env.example .env
notepad .env
```

`.env` is listed in `.gitignore` and `.dockerignore`. It stays on your PC: git never commits it and Docker never copies it into an image. Restart the server after editing it.

| Variable | Default | What it does |
|---|---|---|
| `RO_ROUTING_PROVIDER` | `osrm` | Travel times: `osrm` (free public server), `ors` (OpenRouteService, needs key) or `haversine` (offline estimate) |
| `RO_GEOCODER` | `nominatim` | Address to coordinates: `nominatim` (free), `ors` (needs key) or `none` (place stops on the map by hand) |
| `RO_ORS_API_KEY` | empty | Your OpenRouteService key (section 5). Secret |
| `RO_SECRET_KEY` | generated | Signs sessions and API tokens. Generated into `data/.secret_key` on first run. Set it on a server. Secret |
| `RO_DATABASE_URL` | SQLite in `data/` | e.g. `postgresql+psycopg://user:password@host:5432/route_optimizer` |
| `RO_DATA_DIR` | `./data` | Database file, POD photos, matrix cache, audit log |
| `RO_TIMEZONE` | `Asia/Kolkata` | Time zone for times shown on screen |
| `RO_TIME_LIMIT_S` | `60` | Default solver time budget, 5 to 300 seconds |
| `RO_SECURE_COOKIES` | `0` | Set to `1` when the site is served over HTTPS |
| `RO_CONTACT_EMAIL` | empty | Sent to Nominatim so they can contact you if something goes wrong |
| `RO_OSRM_URL` | public demo server | Your own OSRM server, if you run one |
| `RO_CIRCUITY_FACTOR` / `RO_AVERAGE_SPEED_KMH` | `1.3` / `30` | Used by the offline estimate and when a routing service is down |
| `RO_GEOCODE_MIN_CONFIDENCE` | `0.6` | Below this, an address is shown under "Addresses to fix" |
| `RO_POD_RETENTION_DAYS` | `365` | `route-optimizer purge-pod` deletes proof of delivery older than this |
| `RO_FAILURE_REASONS` | 8 reasons | Driver's failure reasons, separated by `;` |
| `POSTGRES_PASSWORD`, `RO_PORT`, `RO_SEED`, `RO_DOMAIN` | | Docker only, see section 6 |

Check what the running app picked up: open http://127.0.0.1:8000/health. It shows the routing and geocoding providers and, when OpenRouteService is selected, whether the key is `set` or `missing`. The key itself is never shown.

---

## 5. External services and API keys

### What the app talks to

| Service | Used for | Key? | Cost | Setting |
|---|---|---|---|---|
| OpenStreetMap tiles | the map background | no | free | built in |
| Leaflet (from unpkg.com) | drawing the map | no | free | built in |
| Google Maps links | "Navigate in Google Maps" on the driver phone | no | free | built in (plain `https://www.google.com/maps/dir/?api=1...` links, no Maps Platform API) |
| OSRM public server | road travel times | no | free, shared, best effort | `RO_ROUTING_PROVIDER=osrm` |
| Nominatim | address to coordinates | no | free, 1 request per second | `RO_GEOCODER=nominatim` |
| OpenRouteService | road travel times and geocoding | **yes** | free plan | `RO_ROUTING_PROVIDER=ors`, `RO_GEOCODER=ors` |
| Google Fonts | the Roboto font | no | free | built in |

### Which ones should you connect?

* **For a demo on your PC:** nothing. The defaults work without an account.
* **If the OSRM demo server is slow or refuses requests** (it is shared by everyone and has no uptime promise): get a free OpenRouteService key and set `RO_ROUTING_PROVIDER=ors`. The app falls back to the straight-line estimate whenever a routing service fails, and says so on the plan ("estimated travel times").
* **If many addresses come back unresolved:** also set `RO_GEOCODER=ors`. Its free plan allows 1,000 geocoding requests a day, against Nominatim's 1 per second.
* **Do not use the Google Maps Platform APIs** (Distance Matrix, Geocoding, Maps JavaScript). They need a billing account. The project only uses free Google Maps navigation links.

### Get an OpenRouteService key

1. Sign up at https://openrouteservice.org/dev/#/signup and confirm your email.
2. In the dashboard, under **Tokens**, create a token: type *Standard*, any name (for example `route-optimizer`).
3. Copy the key.

Free plan limits at the time of writing: 500 matrix requests and 1,000 geocoding requests a day, 40 matrix requests a minute. One optimisation uses one to a few matrix requests, and results are cached per delivery date.

### Where the key goes

Only in `.env`:

```ini
RO_ORS_API_KEY=<paste your key here>
RO_ROUTING_PROVIDER=ors
RO_GEOCODER=ors
```

Then restart (`route-optimizer serve`, or `docker compose up -d` for Docker) and check http://127.0.0.1:8000/health shows `"ors_api_key": "set"`.

How the key is kept out of GitHub and out of images:

* `.env` is in `.gitignore`, so `git add` skips it.
* `.env` is in `.dockerignore`, so `docker build` never copies it into an image. Docker Compose passes it to the container at run time instead (`env_file` in `docker-compose.yml`).
* `scripts/check_secrets.py` runs before every push from the push scripts. It stops the push if a `.env` file or anything shaped like a key is about to be committed.
* The app sends the key only in the `Authorization` header (never in a URL, so it does not end up in server logs), and settings objects hide it when printed.

### If a key leaks

Delete the token in the OpenRouteService dashboard and create a new one; the old one stops working at once. Removing it from the latest commit is not enough, because it stays in git history. If the repository is public, treat the old key as gone.

---

## 6. Docker

Docker runs the app and a PostgreSQL database in containers. You don't need Python on the machine for this.

### Start

```powershell
cd route-optimizer
copy .env.example .env          # optional: keys and settings
$env:RO_SEED="1"; docker compose up --build -d    # demo data, local use only; omit RO_SEED on a server
```

Open http://localhost:8000. With `RO_SEED=1`, demo data and the public demo accounts are loaded on the first start only. Never set it on a server.

### Everyday commands

| Task | Command |
|---|---|
| see what is running | `docker compose ps` |
| follow the app log | `docker compose logs -f app` |
| stop (keeps data) | `docker compose down` |
| start again | `docker compose up -d` |
| rebuild after changing code | `docker compose up --build -d` |
| **delete all data** and start fresh | `docker compose down -v` then `docker compose up -d` |
| run a command inside the app | `docker compose exec app route-optimizer geocode` |
| open a shell in the app | `docker compose exec app sh` |
| database console | `docker compose exec db psql -U route route_optimizer` |
| back up the database | `docker compose exec db pg_dump -U route route_optimizer > backup.sql` |
| restore a backup | `Get-Content backup.sql \| docker compose exec -T db psql -U route route_optimizer` |
| use another port | set `RO_PORT=8080` in `.env`, then `docker compose up -d` |

What runs:

| Service | Image | Purpose | Data volume |
|---|---|---|---|
| `db` | postgres:16-alpine | database | `pgdata` |
| `app` | built from `Dockerfile` | the web app on port 8000 | `appdata` (secret key, POD photos, matrix cache, audit log) |
| `tunnel` (optional) | cloudflare/cloudflared | free temporary HTTPS link | none |
| `caddy` (optional) | caddy | HTTPS for your own domain | `caddydata` |

On every start the app container upgrades the database schema (`init-db`) and then starts the server. The image holds code only; keys and passwords come from `.env` at run time.

### Open it on a phone (free HTTPS link)

```powershell
docker compose --profile tunnel up -d
docker compose logs tunnel        # look for https://<random>.trycloudflare.com
```

Open that link on the phone. It changes each time the tunnel restarts. Stop it with `docker compose --profile tunnel down`.

### Without PostgreSQL (one container, SQLite)

```powershell
docker build -t route-optimizer .
docker run -d --name route-optimizer -p 127.0.0.1:8000:8000 -v ro-data:/data -e RO_SEED=1 --env-file .env route-optimizer
```

Leave out `--env-file .env` if you have no `.env`. The SQLite file lives in the `ro-data` volume.

### On a server with your own domain

1. Point the domain's DNS `A` record at the server and open ports 80 and 443.
2. In `.env` on the server:

   ```ini
   RO_DOMAIN=routes.example.com
   RO_SECURE_COOKIES=1
   RO_SECRET_KEY=<long random value>     # python -c "import secrets; print(secrets.token_urlsafe(48))"
   POSTGRES_PASSWORD=<strong password>
   RO_SEED=                              # empty: never seed on a server
   ```
3. `docker compose --profile https up -d`. Caddy gets a free Let's Encrypt certificate.
4. Do not seed. Create the first administrator. The command asks for the password:

   ```bash
   docker compose exec app route-optimizer create-admin --email you@example.com
   ```
5. Sign in as this administrator. Create the other accounts under **Admin**.

Set `POSTGRES_PASSWORD` **before** the first start. PostgreSQL only reads it when the `pgdata` volume is created; changing it later needs `docker compose down -v` (which deletes the data) or an `ALTER USER` in the database console.

Checklist before exposing it to the internet: `RO_SECRET_KEY` set, `RO_SECURE_COOKIES=1`, a strong `POSTGRES_PASSWORD`, no demo accounts (`RO_SEED` empty), port 8000 closed in the firewall (only 80/443 open), regular `pg_dump` backups.

---

## 7. REST API

Every screen has a JSON API under `/api/v1`. Interactive documentation (try requests in the browser): http://127.0.0.1:8000/api/docs. The machine-readable description is at `/api/v1/openapi.json`.

### Sign in

`POST /api/v1/auth/token` with an email and password returns a bearer token, valid for 12 hours. Send it on every request as `Authorization: Bearer <token>`. API calls with a bearer token don't need the CSRF token that the web pages use.

### Endpoints

Roles: A = Administrator, D = Dispatcher, M = Operations Manager, Dr = Driver.

| Method and path | What it does | Roles |
|---|---|---|
| `POST /auth/token` | exchange email + password for a token | everyone |
| `GET /me` | who am I, my role | signed in |
| `GET /orders?order_date=YYYY-MM-DD[&status=PENDING]` | orders for a date | A D M |
| `POST /orders` | create one order (JSON, see below) | A D |
| `POST /orders/import` | CSV upload: form fields `file`, `order_date` | A D |
| `GET /plans/{date}` | the plan: routes, stops, unassigned orders | A D M |
| `POST /plans/{date}/optimise` | start the solver; returns a job | A D |
| `GET /jobs/{id}` | solver progress: `running`, `done`, `failed`, `cancelled` | A D M |
| `POST /jobs/{id}/cancel` | stop the solver; the previous draft stays unchanged | A D |
| `POST /stops/{id}/move` | move a stop: `{"route_id": 5, "position": 2}` | A D |
| `POST /plans/{date}/approve` | approve the draft plan | A D |
| `POST /plans/{date}/dispatch` | release approved routes to drivers | A D |
| `POST /plans/{date}/recall` | take dispatched routes back | A D |
| `GET /routes/{id}` | one route with stops and live ETAs | staff, or the route's driver |
| `POST /stops/{id}/arrived` | driver arrived | Dr A |
| `POST /stops/{id}/delivered` | delivered | Dr A |
| `POST /stops/{id}/failed` | failed: `{"reason": "Recipient not available"}` | Dr A |
| `POST /stops/{id}/pod` | proof of delivery: form fields `recipient_name`, `signature_data`, `latitude`, `longitude`, files `photos` | Dr A |
| `GET /board/{date}` | dispatch board: progress and at-risk stops | A D M |
| `GET /reports/plan/{date}` | planned against actual for one day | A D M |
| `GET /reports/range?start=...&end=...` | totals over a date range | A D M |

Stop status calls accept an optional body `{"latitude": 26.91, "longitude": 75.78, "recorded_at": "2026-10-13T10:15:00+05:30"}`. `recorded_at` lets an offline phone send the time the event really happened.

Errors come back as JSON `{"detail": "..."}` with status 400 (bad input), 401 (not signed in), 403 (role not allowed), 404 (not found) or 409 (conflict, for example approving a plan twice).

### Example session in PowerShell

PowerShell's `curl` is a different program, so these examples use `Invoke-RestMethod`.

```powershell
$B = "http://127.0.0.1:8000/api/v1"
$t = Invoke-RestMethod -Method Post "$B/auth/token" -ContentType "application/json" `
      -Body '{"email":"dispatcher@routeoptimizer.local","password":"Dispatch@Route2026"}'
$H = @{ Authorization = "Bearer $($t.access_token)" }
$day = (Get-Date).ToString("yyyy-MM-dd")

# orders for today
Invoke-RestMethod "$B/orders?order_date=$day" -Headers $H | Select-Object reference, status, window

# add an order
$order = @{ recipient_name="Test Shop"; address="MI Road, Jaipur"; demand=10; service_duration=5;
            earliest="10:00"; latest="16:00"; order_date=$day; latitude=26.9157; longitude=75.8077 } | ConvertTo-Json
Invoke-RestMethod -Method Post "$B/orders" -Headers $H -ContentType "application/json" -Body $order

# optimise (engine "ortools" or "native"), then poll until done
$job = Invoke-RestMethod -Method Post "$B/plans/$day/optimise" -Headers $H -ContentType "application/json" `
        -Body '{"engine":"ortools","time_limit_s":15}'
do { Start-Sleep 2; $j = Invoke-RestMethod "$B/jobs/$($job.id)" -Headers $H; $j.phase } while ($j.state -eq "running")
$j.summary

# approve, dispatch, watch the board
Invoke-RestMethod -Method Post "$B/plans/$day/approve"  -Headers $H
Invoke-RestMethod -Method Post "$B/plans/$day/dispatch" -Headers $H
Invoke-RestMethod "$B/board/$day" -Headers $H
```

### The same with curl (Git Bash, macOS, Linux)

```bash
B=http://127.0.0.1:8000/api/v1
TOKEN=$(curl -s -X POST $B/auth/token -H "Content-Type: application/json" \
  -d '{"email":"dispatcher@routeoptimizer.local","password":"Dispatch@Route2026"}' \
  | python -c "import sys, json; print(json.load(sys.stdin)['access_token'])")
DAY=$(date +%F)
curl -s "$B/orders?order_date=$DAY" -H "Authorization: Bearer $TOKEN"
curl -s -X POST "$B/plans/$DAY/optimise" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d '{"engine":"ortools","time_limit_s":15}'
curl -s -X POST "$B/orders/import" -H "Authorization: Bearer $TOKEN" \
  -F "file=@data/samples/orders-sample.csv" -F "order_date=$DAY"
```

### CSV import format

The header row of `data/samples/orders-sample.csv`:

```
reference,recipient_name,address,demand,service_duration,earliest,latest,latitude,longitude,delivery_date,priority,notes
```

`demand` in kg, `service_duration` in minutes, times as `HH:MM`. Latitude and longitude are optional; empty ones are geocoded. Each rejected row is reported with its line number and reason.

---

## 8. Command line

Run inside the virtual environment (or `docker compose exec app ...`):

| Command | What it does |
|---|---|
| `route-optimizer init-db` | create or upgrade the database schema |
| `route-optimizer init-db --seed [--date YYYY-MM-DD]` | same, plus demo data (only into an empty database) |
| `route-optimizer create-admin --email E` | add an administrator; asks for the password (use this on a server, not `--seed`) |
| `route-optimizer serve [--host 0.0.0.0] [--port 8000] [--reload]` | start the web server; `--host 0.0.0.0` lets phones on your Wi-Fi reach it |
| `route-optimizer geocode` | locate addresses that are still pending |
| `route-optimizer purge-pod` | delete proof of delivery older than `RO_POD_RETENTION_DAYS` |
| `route-optimizer bench --n 50 --vehicles 5 --seeds 3 --time 10` | compare the two solver engines |
| `route-optimizer bench --solomon C101.txt --time 30` | run a Solomon VRPTW benchmark file |

`python -m route_optimizer <command>` works the same way.

---

## 9. Tests, lint and benchmark

```powershell
pytest                       # 55 tests, all offline (network calls are faked)
pytest tests/optimizer       # one folder
pytest --cov                 # with a coverage report
ruff check src tests         # lint
```

GitHub runs the lint and the tests on every push (`.github/workflows/ci.yml`). The result shows as a tick or cross next to each commit on GitHub.

---

## 10. Push to GitHub

### By hand

```powershell
git config --global user.name "Your Name"            # once per PC
git config --global user.email "you@example.com"
python scripts/check_secrets.py                      # must say "passed"
git add -A
git status                                           # .env and data/ must NOT be listed
git commit -m "Route Optimizer: CVRPTW planning, dispatch and POD"
git branch -M main
git remote add origin https://github.com/<your-user>/route-optimizer.git   # create it empty at https://github.com/new first
git push -u origin main
```

When git asks for a password, GitHub wants a personal access token (Settings, Developer settings, Personal access tokens) rather than your account password. Signing in once with `gh auth login` avoids this.

### What is never pushed

`.env`, everything in `data/` except `data/samples/`, `.venv/`, caches, `*.pem`/`*.key` files and `*.tar.gz` archives (see `.gitignore`).

---

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then open a new PowerShell |
| `route-optimizer` is not recognised | the virtual environment is not active: `.\.venv\Scripts\Activate.ps1` |
| `pip install` fails on `ortools` | use Python 3.10 to 3.14, 64-bit (`python -c "import struct; print(struct.calcsize('P')*8)"` must print 64) |
| port 8000 already in use | `route-optimizer serve --port 8001`, or `RO_PORT=8001` for Docker |
| plan says "estimated travel times" | the routing service could not be reached; the plan used straight-line estimates. Check your internet, or switch to `ors` with a key |
| many "Addresses to fix" | Nominatim could not place them precisely. Place them on the map, add the city to the address, or switch to `RO_GEOCODER=ors` |
| map is grey | the map tiles need internet; the routes and stops still show |
| `/health` shows `"ors_api_key": "missing"` | the key is not in `.env`, or the server was not restarted after editing it |
| phone shows no GPS, or the offline page fails | open the site over `https://` (tunnel) or `localhost` (USB forwarding), see section 3 |
| Docker: `password authentication failed` | `POSTGRES_PASSWORD` changed after the first start; see section 6 |
| Docker: app keeps restarting | `docker compose logs app` shows the reason |
| `git push` rejected (`fetch first`) | the GitHub repo is not empty; create an empty one, or `git pull --rebase origin main` and push again |
| `.git/index.lock` exists | close other git tools (VS Code, GitHub Desktop), delete the file, retry |
