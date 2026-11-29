# FlowMind — Network Intelligence MCP

Turn your network fabric into an AI-callable brain.

FlowMind is a network telemetry MCP (Model Context Protocol) server. It sits between a network fabric and any LLM-based agent, exposing decision-ready tools rather than raw telemetry.

## Status

v1 in active development. See `docs/FlowMind_PRGuide.docx` for the 12-PR build plan.

## Architecture (v1)

Four-layer pipeline:

1. **Ingestion** — sFlow-RT collector (Docker), polled over RESTflow
2. **Normalization** — FastAPI service that buckets, sampling-corrects, and stores flows + counters in Postgres
3. **Intelligence** — MCP server exposing bounded, read-only tools
4. **Consumption** — Any MCP-compatible client (Claude Desktop, Cursor, custom agents)

## MCP Tools

v1 tools (sFlow-derived):

- `get_top_talkers` — Who is generating the most traffic?
- `get_interface_utilization` — How loaded is this link?
- `compare_traffic_windows` — What changed vs baseline?
- `get_recent_anomalies` — Is something wrong right now?
- `summarize_protocol_mix` — What protocols are running?
- `explain_hot_link` — Why is this interface saturated?

v2 tools (gNMI / OpenConfig):

- `get_device_state` — Interface state, BGP peers, queue depth, PFC/ECN counters for a device.
- `get_rdma_health` — RoCE/RDMA fabric health: PFC pauses, ECN marking, drops on lossless queues.

Every tool response includes a `confidence_note` describing sampling coverage
(or noting that gNMI snapshots are exact).

## Local development

```
docker compose up
```

Starts sFlow-RT, Postgres, Redis, the telemetry API, and the MCP server.
The MCP server is exposed over Streamable HTTP at `http://localhost:8090/mcp`.

## Testing the MCP server

Create a local Python 3.11 virtualenv, install the dev dependencies, then run
the test suite:

```
python3.11 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

For an interactive MCP protocol test, run the Inspector against the stdio
entrypoint:

```
npx @modelcontextprotocol/inspector .venv/bin/python apps/mcp-server/server.py
```

Or start the full stack and connect the Inspector to
`http://localhost:8090/mcp` using Streamable HTTP:

```
docker compose up --build
```

## Deployment modes

### 1. All-in-one (local, pull mode)

`docker compose up` runs sFlow-RT, Postgres, Redis, Jaeger, the telemetry API and the MCP server on one machine. The API **pulls** from sFlow-RT every 30 seconds (`SFLOW_RT_URL` set). Database migrations run automatically when the API starts.

Point sFlow at UDP 6343 on that machine: switches, or `hsflowd` on hosts (`/etc/hsflowd.conf`):

```
sflow {
  collector { ip=<collector address> udpport=6343 }
  sampling = 64
  polling = 10
  pcap { dev = eth0 }
}
```

### 2. Hosted (push mode)

sFlow is UDP and usually lives on a private network, so a hosted API cannot pull it. Instead:

```
 customer site                                         hosted
 hosts/switches ──sFlow UDP──► sFlow-RT ──► edge forwarder ──HTTPS push──► telemetry API (Postgres)
                                                                                  ▲
                                         MCP clients ──bearer token──► MCP server ┘
```

- **Edge collector** (`deploy/edge`): sFlow-RT plus `apps/edge-forwarder`, which reads flows and interface counters from the local sFlow-RT and pushes them to `POST /ingest/sflow` every 30 s. Outbound HTTPS only.
  ```bash
  cd deploy/edge
  FLOWMIND_API_URL=https://<your-flowmind-api> FLOWMIND_API_KEY=<edge key> docker compose up -d
  ```
- **Telemetry API**: leave `SFLOW_RT_URL` unset to turn pull ingestion off. Pushed rows are stored under the tenant of the API key that pushed them (role `operator` or higher).
- **Platform provisioning**: with `PLATFORM_ADMIN_TOKEN` set, `POST /platform/tenants` (header `X-Platform-Token`) creates one tenant per customer and returns an **edge key** (`operator`, for the forwarder) and a **reader key** (`viewer`). Calling it again re-keys the tenant and turns the old keys off.
- **MCP server**: with `MCP_AUTH_TOKEN` set, every request needs `Authorization: Bearer <token>`. A trusted caller may send `X-FlowMind-Key: <tenant key>`; the tools then read only that tenant (stateless HTTP, one request at a time). `/health` is open.
- **Hosted safety**: `DISABLE_DEV_KEY=1` turns off the seeded `dev-insecure-key` at startup. `OTEL_ENABLED=0` when there is no tracing backend. `DATABASE_URL` may be a plain `postgres://...?sslmode=require` URL (Neon); it is converted for asyncpg and psycopg2.

**Render + Neon (free):** create a database named `flowmind` in a Neon project, then New → Blueprint → this repo (`render.yaml`). Set `DATABASE_URL` on `flowmind-api` and `TELEMETRY_API_URL` (flowmind-api's public URL) on `flowmind-mcp`; `PLATFORM_ADMIN_TOKEN` and `MCP_AUTH_TOKEN` are generated. Give those two tokens to the platform that uses FlowMind (for GPUProof: `FLOWMIND_PLATFORM_TOKEN`, `FLOWMIND_MCP_TOKEN`).

**Try hosted mode locally:**

```bash
docker compose -f docker-compose.yml -f docker-compose.hosted-sim.yml up -d --build
curl -X POST localhost:8080/platform/tenants -H "X-Platform-Token: dev-platform-token" \
     -H "Content-Type: application/json" -d '{"slug":"acme","name":"Acme"}'      # -> edge_key, reader_key
SFLOW_RT_URL=http://localhost:8008 FLOWMIND_API_URL=http://localhost:8080 FLOWMIND_API_KEY=<edge_key> \
     python apps/edge-forwarder/forwarder.py
```

## Fixes in this branch

The stack did not run end to end before these changes:

- `mcp` pinned below 2.0 (FastMCP was renamed in 2.x) and SQLAlchemy below 2.1 (2.1 casts text binds to VARCHAR, breaking uuid inserts).
- Migrations now run at API start, with `psycopg2` as the sync driver; migration 0008 had a stray character before its docstring; migration 0007 used a Python 3.12-only f-string and copied rows with `SELECT *` across tables whose columns were in a different order.
- The sFlow-RT client called endpoints that do not exist (`/activeflows/json` without a defined flow, `/ifcounters`). It now defines a flow and reads `/activeflows/ALL/<flow>/json` and `/table/...`, converting per-second rates to bytes per poll window.
- The partition retention query failed on its interval parameter.

Verified with `hsflowd` on two Ubuntu VMs sending real iperf3 traffic: flows and counters reach Postgres, MCP tools return them, and tenants are isolated (a second tenant's key sees nothing of the first tenant's machines).

## Docs

- `docs/FlowMind_Pitch.docx` — Problem, solution, target market
- `docs/FlowMind_TechSpec.docx` — Full architecture + tool contracts
- `docs/FlowMind_PRGuide.docx` — 12-PR build plan with code and acceptance criteria
