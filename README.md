# Stopwise

**Plan delivery routes with time windows, then run the day from one app.**

[![CI](https://github.com/rana-rishith/stopwise/actions/workflows/ci.yml/badge.svg)](https://github.com/rana-rishith/stopwise/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![solver](https://img.shields.io/badge/solver-OR--Tools-orange)
![licence](https://img.shields.io/badge/licence-MIT-green)

Stopwise plans the delivery routes for one depot and a mixed fleet. It also helps you control the deliveries during the day. You do not need a paid API key. The default map, route and address services are free.

The Python package and the command are named `route-optimizer`. This is the original name of the project.

![Three optimised delivery routes from one depot, shown on a map of Jaipur](docs/images/review.png)

The planner solves the Capacitated Vehicle Routing Problem with Time Windows (CVRPTW). Each vehicle has a capacity. Each order has a time window. The planner finds routes that obey these limits. It also keeps the total distance short.

## What the app does

| Step | Page | Result |
|---|---|---|
| Import orders from a CSV file, or type them in. | **Orders** | The app finds the coordinates of each address. You put unresolved addresses on the map by hand. |
| Select the vehicles and drivers. Start the planner. | **Plan** | The planner makes routes in the time limit that you set (5 to 300 s). |
| Examine the routes on the map. | **Review** | You can move, reorder, lock or remove stops. The app shows a warning when a change breaks a limit. |
| Send the routes to the drivers. | **Dispatch board** | You see the progress of each route and the stops that are at risk. |
| Make the deliveries with a phone. | **/driver** | The driver gets the next stop, a Google Maps link, and a signature and photo form. The page works offline. |
| Compare the plan with the actual day. | **Reports** | You get the success rate, the failed stops and a CSV export. |

## Screenshots

| Plan builder | Dispatch board | Driver phone |
|---|---|---|
| ![Orders, vehicles, drivers and a capacity check before the planner starts](docs/images/plan-builder.png) | ![Progress of each route, next stop and ETA](docs/images/dispatch-board.png) | ![The next stop with navigation and delivery buttons](docs/images/driver-phone.png) |

The screenshots show the demo data. The map tiles are from OpenStreetMap.

## Start the app

You must have Python 3.10 or later on your PATH.

```powershell
git clone https://github.com/rana-rishith/stopwise.git
cd stopwise
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
route-optimizer init-db --seed
route-optimizer serve
```

If PowerShell does not let you run `Activate.ps1`, run this command one time:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

On macOS or Linux, use `source .venv/bin/activate` instead of `.\.venv\Scripts\Activate.ps1`.

Open `http://127.0.0.1:8000`. The `--seed` option adds demo orders for today and tomorrow. It also adds these demo accounts:

| Role | Email | Password |
|---|---|---|
| Administrator | `admin@routeoptimizer.local` | `Admin@Route2026` |
| Dispatcher | `dispatcher@routeoptimizer.local` | `Dispatch@Route2026` |
| Operations manager | `manager@routeoptimizer.local` | `Manager@Route2026` |
| Driver (1 to 4) | `driver1@routeoptimizer.local` | `Driver@Route2026` |

> **Warning:** These passwords are public. Use them only on your own computer. Do not use `--seed` on a server.

### Run with Docker

```powershell
$env:RO_SEED="1"; docker compose up --build -d
```

This command starts the app and PostgreSQL at `http://localhost:8000`. `RO_SEED=1` loads the demo data and the demo accounts. Do not use `RO_SEED=1` with the `tunnel` or `https` profile, because these profiles make the demo accounts public. On a server, do not set `RO_SEED`. Set `POSTGRES_PASSWORD` and `RO_SECRET_KEY` in `.env` before you start the app on a server. To get the first administrator on a server, run `docker compose exec app route-optimizer create-admin --email you@example.com`. The command asks for the password.

## Try a demo in five minutes

1. Sign in as the dispatcher. Click **Build the plan**.
2. Set the time limit to 15 s. Click **Optimise routes**.
3. On **Review**, move one stop to a different route. Look at the warnings.
4. Click **Approve plan**. Then click **Dispatch to drivers**.
5. Open a second browser window. Set its size to 390 × 844 (a phone screen). Sign in as `driver1`.
6. Mark a stop as arrived. Then mark it as delivered.
7. In the browser developer tools, set the network to **Offline**. Mark the next stop as delivered. The page shows "waiting to send".
8. Set the network to **Online**. The page sends the update.
9. Sign in as the dispatcher again. The **Dispatch board** shows the new ETAs.

To test the import, use `data/samples/orders-sample.csv` on **Orders → Import CSV**.

## How the planner works

```
RouteOptimizer.solve(request)
  1. DistanceMatrixBuilder    road travel times from OSRM; a straight-line estimate if OSRM is down
  2. InitialRouteConstructor  Google OR-Tools (default) or a Clarke-Wright savings heuristic
  3. RouteImprover            2-opt and relocate moves (the savings engine adds exchange and ruin-and-recreate)
  4. FeasibilityChecker       a separate check of each constraint on the final routes
```

The planner obeys these constraints: vehicle capacity, time windows, depot hours, maximum shift length and locked stops. A vehicle can arrive early and wait. It cannot arrive late.

The planner ranks solutions in this sequence:

1. The fewest unassigned orders
2. The shortest total distance
3. The fewest vehicles

If the planner cannot assign an order, it shows the constraint that prevents the assignment.

## Settings

The app reads its settings from environment variables. Copy `.env.example` to `.env` and edit the values. Git ignores `.env`. Docker does not copy `.env` into the image.

| Variable | Default | Function |
|---|---|---|
| `RO_ROUTING_PROVIDER` | `osrm` | `osrm` (free), `ors` (OpenRouteService, free key) or `haversine` (no network) |
| `RO_GEOCODER` | `nominatim` | `nominatim` (free, 1 request per second), `ors` or `none` |
| `RO_ORS_API_KEY` | empty | Necessary only for the `ors` options |
| `RO_TIME_LIMIT_S` | `60` | The default planner time limit, 5 to 300 s |
| `RO_TIMEZONE` | `Asia/Kolkata` | The time zone for the pages. Set your own zone. |
| `RO_DATABASE_URL` | SQLite in `data/` | For example, `postgresql+psycopg://...` |

[docs/SETUP.md](docs/SETUP.md) has all the settings, the REST API, Docker on a server, and the steps to add an API key safely.

## Project structure

```
stopwise/
├── src/route_optimizer/
│   ├── web/            HTML pages, controllers, templates, CSS and JavaScript
│   ├── api/            REST API (OpenAPI docs at /api/docs)
│   ├── services/       business rules: sign-in, orders, planning, dispatch, proof of delivery
│   ├── optimizer/      the CVRPTW planner
│   ├── repositories/   database access, one repository for each entity
│   ├── models/         the database tables
│   ├── integrations/   address lookup, road routes, Google Maps links
│   ├── core/           settings, database, password hashes, audit log
│   ├── cli/            the route-optimizer command, demo data, benchmark
│   └── migrations/     Alembic database migrations
├── tests/              planner, service, web and integration tests
├── data/samples/       example CSV files for the import
├── docs/SETUP.md       the full setup guide
├── scripts/            check_secrets.py
├── GLOSSARY.md         the meaning of each abbreviation
├── Dockerfile
└── docker-compose.yml
```

## Tests

```powershell
pytest
ruff check src tests
```

The tests do not use the network. GitHub Actions runs the secret check, the linter and the tests on each push.

To compare the OR-Tools engine with the savings engine, run the benchmark:

```powershell
route-optimizer bench --n 50 --vehicles 5 --seeds 3 --time 10
```

## Security

Keep API keys in `.env` only. Before each push, run `python scripts/check_secrets.py`. The script fails if it finds a `.env` file or text that looks like a key. It shows the file and the line, but not the secret. GitHub Actions also runs it on each push.

To report a vulnerability, read [SECURITY.md](SECURITY.md).

## Licence

MIT. Read [LICENSE](LICENSE).
