# Glossary

Every keyword and short form used in the code, the comments and the documents. Terms follow the SRS (IEEE 830) and the project diagrams (ERD, DFD levels 0-2, class, object and activity diagrams).

## Problem and optimisation

| Term | Meaning |
|---|---|
| **CVRPTW** | Capacitated Vehicle Routing Problem with Time Windows - the planning problem this system solves |
| **VRP** | Vehicle Routing Problem - choose routes for a fleet so every customer is visited once |
| **TW** | time window - earliest and latest time service may start at a stop |
| **depot** | node 0; every route starts and ends there |
| **node** | a point in the matrix; 0 = depot, k = the k-th order of the request |
| **demand** | load (kg) delivered at a stop; summed per route and compared with capacity |
| **capacity** | maximum load (kg) a vehicle may carry on one route |
| **service time** | minutes/seconds spent at a stop (unloading, signature) |
| **shift** | maximum route duration of a vehicle, from leaving to returning to the depot |
| **feasible** | satisfies every constraint: capacity, time windows, depot hours, shift, locks |
| **lock** | dispatcher's pin of a stop to a vehicle or to a position, honoured on re-optimisation (REQ-26) |
| **matrix** | DistanceMatrix: pairwise distances (m) and travel times (s) between all nodes |
| **haversine** | great-circle (straight-line over the Earth) distance between two coordinates |
| **circuity factor** | multiplier turning straight-line distance into an estimate of road distance (default 1.3) |
| **WGS 84** | World Geodetic System 1984, the coordinate system used by GPS and web maps |
| **OSRM** | Open Source Routing Machine - free road-network routing server (Table service gives travel matrices) |
| **ORS** | OpenRouteService - hosted routing and geocoding API from HeiGIT (Heidelberg); free plan with a personal API key |
| **Pelias** | the open-source geocoder behind ORS geocoding; returns GeoJSON features with a confidence from 0 to 1 |
| **savings** | Clarke-Wright savings heuristic: s(i,j) = d(i,0) + d(0,j) - d(i,j), merge routes with the biggest saving first |
| **2-opt** | local-search move that reverses a segment of one route to remove crossings |
| **relocate** | local-search move that moves one stop to another position or vehicle |
| **exchange** | local-search move that swaps two stops between vehicles |
| **first improvement** | apply the first improving move found instead of searching for the best one |
| **VND** | variable neighbourhood descent - apply several move types in turn until none improves |
| **ILS** | iterated local search - perturb the best solution, re-optimise, keep it if better |
| **ruin-and-recreate** | remove a cluster of stops and re-insert them (the perturbation used by ILS here) |
| **forward time slack** | how long departure can be delayed without making any later stop late (Savelsbergh) |
| **OR-Tools** | Google's open-source operations-research library; its routing solver is one engine |
| **GLS** | guided local search - OR-Tools metaheuristic that penalises frequently used arcs to escape local optima |
| **disjunction** | OR-Tools construct letting a node be dropped for a penalty (used for unassigned orders) |
| **dimension** | OR-Tools cumulative quantity along a route (Capacity, Time, Stops) |
| **cumul / CumulVar** | value of a dimension when a vehicle reaches a node (e.g. arrival time) |
| **span** | OR-Tools: end cumul minus start cumul of a route (here, route duration) |
| **Solomon** | standard VRPTW benchmark instances (C101, R101, ...) from Solomon (1987) |
| **BKS** | best-known solution of a benchmark instance |

## Delivery operations

| Term | Meaning |
|---|---|
| **ETA** | estimated time of arrival |
| **POD** | proof of delivery - recipient name, signature, photos, GPS position |
| **GPS** | Global Positioning System - here, the phone's latitude/longitude |
| **lat / lng** | latitude / longitude in decimal degrees (WGS 84) |
| **geocoding** | turning an address into latitude/longitude |
| **Nominatim** | OpenStreetMap's free geocoder (address -> coordinates), max 1 request/second |
| **place_rank** | Nominatim precision: 30 = building, 26 = street, 16 = city; confidence = rank/30 |
| **Maps URLs** | Google's free deep links that open Google Maps directions without an API key |
| **OSM** | OpenStreetMap: free map tiles and data (no key, attribution required) |
| **Leaflet** | open-source JavaScript map library used for the plan map |

## Requirements and design documents

| Term | Meaning |
|---|---|
| **SRS** | Software Requirements Specification (IEEE 830 / Wiegers template) |
| **REQ-n** | numbered functional requirement in the SRS |
| **BR-n** | business rule in the SRS |
| **CON-n** | design constraint in the SRS |
| **SEC-n / PER-n / QUA-n / SAF-n / OTH-n** | security, performance, quality, safety and other non-functional requirements |
| **DFD** | data flow diagram; process 2.0 = route optimisation, 2.1-2.4 its sub-processes |
| **ERD** | entity-relationship diagram (the nine persistent entities) |

## Software architecture

| Term | Meaning |
|---|---|
| **controller** | web route handler: reads the request, calls a service, renders or redirects |
| **service** | class holding business rules between controllers and repositories |
| **repository** | class that owns all queries for one entity (Repository pattern) |
| **facade** | one simple class (RouteOptimizer) in front of a subsystem |
| **strategy pattern** | interchangeable algorithms behind one interface (construction/improvement strategies) |
| **DTO** | data transfer object - plain data passed between layers (e.g. OrderInput) |
| **ORM** | object-relational mapper (SQLAlchemy) - Python classes mapped to tables |
| **PK / FK** | primary key / foreign key |
| **session (DB)** | SQLAlchemy unit of work; changes are written on commit |
| **flush / commit** | flush sends pending SQL; commit makes it permanent |
| **eager loading** | load related rows in the same query (selectinload) to avoid N+1 queries |
| **N+1 query** | one query for a list, then one more per item - slow; avoided with eager loading |
| **Alembic** | database migration tool for SQLAlchemy (OTH-1) |
| **migration** | versioned script that changes the database schema |
| **CLI** | command-line interface (python -m route_optimizer ...) |
| **ASGI** | Asynchronous Server Gateway Interface - how uvicorn runs FastAPI |
| **Jinja** | the HTML template engine |

## Web and security

| Term | Meaning |
|---|---|
| **API** | application programming interface; here the versioned REST interface under /api/v1 |
| **REST** | Representational State Transfer - resource URLs with GET/POST and JSON bodies |
| **JSON** | JavaScript Object Notation - the API's data format |
| **CSV** | comma-separated values - spreadsheet import/export format |
| **UTF-8** | standard Unicode text encoding (REQ-1) |
| **BOM** | byte order mark - invisible first character that tells Excel a CSV is UTF-8 |
| **HTTP 303** | 'See Other' redirect, used after a form post (post/redirect/get) |
| **PRG** | post/redirect/get - after a form post, redirect so a refresh does not resubmit |
| **session (web)** | signed cookie that remembers who is signed in |
| **CSRF** | cross-site request forgery; blocked with a per-session token on every form/API write |
| **XSS** | cross-site scripting; prevented by Jinja auto-escaping |
| **bearer token** | signed token sent as 'Authorization: Bearer <token>' by API clients |
| **scrypt** | memory-hard password hashing algorithm (SEC-2) |
| **salt** | random bytes mixed into a hash so equal passwords hash differently |
| **lockout** | temporary account lock after repeated failed sign-ins (SEC-3) |
| **RBAC** | role-based access control - permissions come from the user's role |
| **audit log** | append-only record of security and plan events (SEC-6) |
| **IndexedDB** | browser database used as the driver's offline outbox (REQ-34, REQ-41) |
| **service worker** | browser script that caches the driver page so it opens offline |

## Time

| Term | Meaning |
|---|---|
| **UTC** | Coordinated Universal Time; all timestamps are stored in UTC |
| **IST** | India Standard Time (UTC+05:30), the default display zone (Asia/Kolkata) |
| **naive datetime** | datetime without a time zone; treated as UTC here |

## Domain entities (ERD)

| Entity | Meaning |
|---|---|
| **Depot** | The single site every route starts and ends at, with opening and closing time. |
| **Vehicle** | A van or truck: registration, capacity (kg), type, maximum shift (minutes), status. |
| **Driver** | A person who drives a route; linked to a sign-in account with the Driver role. |
| **User** | A sign-in account with exactly one role: Administrator, Dispatcher, Operations Manager or Driver. |
| **Customer** | A recipient with a name, address and coordinates (from geocoding or the map). |
| **Order** | One delivery: reference, date, demand, service duration, time window, priority, status. |
| **Route** | The ordered stops of one vehicle on one date, with totals and status (Draft, Approved, Dispatched, In progress, Completed). |
| **RouteStop** | Junction between Route and Order: sequence number, planned and live ETA, actual arrival, outcome, lock. |
| **ProofOfDelivery** | Evidence for a delivered stop: recipient name, signature, up to three photos, GPS position, time, who captured it. |

## Status words

| Word | Meaning |
|---|---|
| **Pending** | Order not on any route yet. |
| **Planned** | Order on a draft or approved route. |
| **Dispatched** | Route released to its driver; order is out for delivery. |
| **Unassigned** | Order the optimiser could not place without breaking a constraint; the reason is stored. |
| **Unresolved** | Address could not be located; excluded from planning until fixed (REQ-5). |
| **At risk** | Open stop whose expected arrival is after its window closes (REQ-44). |

## Deployment, keys and project layout

| Term | Meaning |
|---|---|
| **API key** | secret string that identifies your account to a web service (here only `RO_ORS_API_KEY`); kept in `.env`, never committed |
| **.env** | local settings file read at start-up; listed in `.gitignore` and `.dockerignore` |
| **.gitignore / .dockerignore** | lists of files git will not commit / Docker will not copy into an image |
| **secret scan** | `scripts/check_secrets.py`: fails if a `.env` file or a key-shaped string would be committed |
| **Docker** | runs the app in a container: a packaged Linux system with Python and the code already installed |
| **image / container** | image = the built package (`docker build`); container = a running copy of it |
| **Docker Compose** | starts several containers together from `docker-compose.yml` (here: app + PostgreSQL) |
| **volume** | storage that outlives a container (`pgdata` = database, `appdata` = photos, cache, secret key) |
| **profile** | optional Compose services started only on request (`--profile tunnel`, `--profile https`) |
| **reverse proxy** | server in front of the app that handles HTTPS and forwards requests (Caddy here) |
| **Caddy** | web server that fetches free HTTPS certificates automatically (Let's Encrypt) |
| **cloudflared tunnel** | Cloudflare's free tool that gives a local app a temporary public `https://` link |
| **secure context** | page served over HTTPS or from localhost; browsers only allow GPS and service workers there |
| **health check** | `/health`: database, providers and whether a key is set (never the key itself) |
| **CI** | continuous integration: GitHub Actions runs lint and tests on every push |
| **gh** | GitHub's command-line tool; creates repositories and signs you in |
| **PAT** | personal access token: what GitHub accepts instead of a password for `git push` over HTTPS |
| **layered architecture** | web/api -> services -> optimizer/repositories -> models -> core; each layer calls only those below it |
| **integration / adapter** | module that talks to an outside service (geocoding, routing) behind a small interface |
| **cache busting** | `?v=<version>` on CSS/JS links so browsers fetch new files after an upgrade |
| **status colours** | green = success, red = failure, orange = in progress, grey = neutral; always shown with a text label |
