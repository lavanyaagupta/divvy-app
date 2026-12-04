# Divvy rebalancing app

FastAPI service plus a one-page dashboard. It answers the project's business question: where should
Divvy move bikes so riders find them? Live availability comes from Divvy's feed; history, net flow and
weather analytics come from the PostgreSQL database.

## Run it locally
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export DATABASE_URL='postgresql://divvy_app:PASSWORD@divvy-db.czw6020acykp.us-east-2.rds.amazonaws.com:5432/divvy?sslmode=require'
uvicorn app.main:app --port 8080 --reload
```
Open http://localhost:8080 (dashboard) or http://localhost:8080/docs (interactive API docs).
Your IP must be allowed on the RDS security group, as before.

## One-time database setup
Edit the password in `sql/03_app_support.sql`, then run it as `divvyadmin`:
```bash
psql "$ADMIN_DATABASE_URL" -f sql/03_app_support.sql
```
It adds an index on `status_snapshot(snapshot_ts)` and a read-only `divvy_app` login. The app connects with
`divvy_app`, never the master user, and every connection is also forced read-only in code.

## Endpoints
| Path | What it returns |
|---|---|
| `/` | Dashboard |
| `/api/stations/current` | Bikes at every station now. `source=gbfs` (default, Divvy's live feed) or `db`; falls back to `db` if the feed is down. Filters: `state`, `real_only` |
| `/api/metrics/empty-rate` | Share of snapshots with zero bikes, per station |
| `/api/metrics/low-bike` | Share of snapshots at or below a bike threshold |
| `/api/metrics/net-flow` | Arrivals minus departures (`direction=losing` or `gaining`) |
| `/api/metrics/weather-impact` | Trips per hour by temperature or rain bucket |
| `/api/flows` | Busiest station-to-station routes (graph database; see below) |
| `/api/quality` | Row counts, missing-station share, short rides, snapshot freshness |
| `/ping` | Liveness (no database). ECS Express Mode and the Dockerfile use it |
| `/health` | Readiness (checks the database; 503 if it is down) |
| `/metrics` | Prometheus metrics: request count and latency by route |

Logs are one JSON object per line (request id, method, path, status, duration), which CloudWatch can filter.

## Settings (environment variables)
| Name | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | required | PostgreSQL connection string |
| `LIVE_SOURCE` | `gbfs` | `gbfs` or `db` |
| `GRAPH_BACKEND` | `postgres` | `postgres` (stand-in) or `neo4j` |
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | empty | Needed when `GRAPH_BACKEND=neo4j` |
| `CACHE_TTL_SECONDS` | `300` | Cache for analytics endpoints (0 turns it off) |
| `STATEMENT_TIMEOUT_MS` | `20000` | Per-query limit |
| `LOW_BIKE_THRESHOLD` | `3` | Bikes at or below this count as low |
| `LOG_LEVEL` | `INFO` | |

## Swapping in the gold layer
Every SQL statement is in `app/queries.py`, written against `station`, `status_snapshot`, `trip` and
`weather_hourly`. When the star schema is final, change table and column names there, update
`tests/schema.sql` and the seed in `tests/conftest.py`, and run `pytest`. Nothing else needs to change.

## Live data caveat
`/api/stations/current` is live because it calls Divvy's feed directly. The history endpoints read
`status_snapshot`, which only contains what has been loaded into RDS. The EC2 collector writes files to S3;
it does not insert into the database. Use `/api/quality` (`latest_snapshot_age_minutes`) to see how stale
the stored data is, and schedule `load_sample.py`-style loading of new snapshots if the demo needs fresh history.

## Graph database
`/api/flows` currently runs a SQL stand-in and says so in its response (`backend: postgres-standin`) and on the
dashboard. Do not demo with it: the rubric needs a real non-relational query. When the graph database exists:
1. `pip install neo4j`, pin it in `requirements.txt`.
2. Set `GRAPH_BACKEND=neo4j` and the three `NEO4J_*` variables (password from Secrets Manager).
3. Edit `CYPHER_TOP_FLOWS` in `app/graph.py` to match the labels and properties in the graph model. The
   response must keep the keys `from_station_id`, `from_station`, `to_station_id`, `to_station`, `trips`.

## Tests
```bash
export TEST_DATABASE_URL='postgresql://USER:PASS@localhost:5432/divvy_test'   # an empty throwaway database
pytest -q
```
The tests drop and recreate the `public` schema in that database, so never point them at RDS.

## Docker
```bash
docker build -t divvy-app .
docker run --rm -p 8080:8080 -e DATABASE_URL="$DATABASE_URL" divvy-app
curl localhost:8080/ping
```
The image runs as a non-root user, uses pinned dependencies and has a health check.

## Deploy to AWS (ECS Express Mode)
Region `us-east-2`. Do these once; after that every push to `main` tests, builds and deploys.
1. **ECR repository** named `divvy-app`.
2. **Secret**: in Secrets Manager create `divvy/database-url` holding the full `DATABASE_URL` for the
   `divvy_app` login. Copy its ARN.
3. **Task execution role**: attach `AmazonECSTaskExecutionRolePolicy`, plus an inline policy allowing
   `secretsmanager:GetSecretValue` on that one secret.
4. **Infrastructure role**: attach `AmazonECSInfrastructureRoleforExpressGatewayServices`.
5. **GitHub deploy role**: add the GitHub OIDC identity provider to IAM, then a role GitHub can assume for
   this repo. Allow it to push to the ECR repo, call ECS Express Mode actions, and pass the two roles above.
   AWS's walkthrough for this is "Automated deployments with GitHub Actions for Amazon ECS Express Mode".
6. **Repository variables** (Settings, Secrets and variables, Actions, Variables): `AWS_ROLE_ARN`,
   `EXECUTION_ROLE_ARN`, `INFRASTRUCTURE_ROLE_ARN`, `DATABASE_URL_SECRET_ARN`.
7. **Push to `main`.** The first successful run creates the service. Open the Application URL from the ECS
   console and save a screenshot for the rubric.
8. **Let the app reach RDS**: find the service's security group (ECS console, service, Networking) and add an
   inbound PostgreSQL 5432 rule on the RDS security group with that group as the source.
9. Check `https://<application-url>/ping`, `/health` and `/`.

## Cost and cleanup
Express Mode itself is free, but it runs one Fargate task behind an Application Load Balancer. Budget roughly
$9 a month for the task (0.25 vCPU, 0.5 GB) and about $22 for the load balancer, plus a few cents for
logs and the secret. Confirm in the AWS pricing calculator and record the figure in your cost estimate.

Cleanup after grades post, in this order: delete the Express Mode service in the ECS console (this removes its
load balancer, target group and security group), delete the ECR repository, delete the secret, delete the IAM
roles, then delete the RDS instance, EC2 collector and S3 bucket from earlier.

## Governance notes for the demo
- Read-only database login, plus read-only sessions enforced in code.
- Database password lives in Secrets Manager, not in the image, repo or task definition.
- GitHub deploys with short-lived OIDC credentials, no stored AWS keys.
- Station names excluded from analytics are explicit and tested (`EXCLUDED_NAME_PATTERNS`).
- `/api/quality` exposes missing-station share and implausible ride counts.
