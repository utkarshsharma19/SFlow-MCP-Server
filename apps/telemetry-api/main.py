import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from collectors.gnmi_client import GNMIClient
from collectors.sflow_rt_client import SFlowRTClient
from db import AsyncSessionLocal
from middleware.auth import APIKeyMiddleware
from otel import setup_telemetry
from shared.logging import configure_logging
from routers import admin as admin_router
from routers import anomalies as anomalies_router
from routers import tool_audit as tool_audit_router
from routers import ingest as ingest_router
from routers import platform as platform_router
from routers import devices as devices_router
from routers import fabric as fabric_router
from routers import flows as flows_router
from routers import interfaces as interfaces_router
from routers import rdma as rdma_router
from routers import topology as topology_router
from routers import traffic as traffic_router
from services.anomalies import anomaly_loop
from services.baselines import baseline_loop
from services.gnmi_ingest import gnmi_ingestion_loop
from services.ingest import ingestion_loop
from services.partition_maintenance import partition_maintenance_loop
from services.source_freshness_loop import source_freshness_loop

configure_logging("flowmind-telemetry-api", level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Pull mode (local / same-network deployments): poll sFlow-RT directly.
    # Hosted mode: leave SFLOW_RT_URL unset; an edge forwarder pushes to POST /ingest/sflow instead.
    if os.getenv("DISABLE_DEV_KEY", "0") == "1":
        # Migration 0003 seeds a well-known 'dev-insecure-key' (tenant_admin). Never leave it active when hosted.
        from sqlalchemy import text as _text
        async with AsyncSessionLocal() as s:
            await s.execute(_text("SET LOCAL app.rls_bypass = 'on'"))
            await s.execute(_text("UPDATE api_keys SET is_active = false WHERE name = 'dev-insecure-key'"))
            await s.commit()
        log.info("dev-insecure-key disabled")
    sflow_url = os.getenv("SFLOW_RT_URL", "").strip()
    sflow = SFlowRTClient(sflow_url or "http://localhost:8008")
    gnmi = GNMIClient()
    if sflow_url:
        ingest_task = asyncio.create_task(ingestion_loop(sflow))
    else:
        log.info("SFLOW_RT_URL not set: pull ingestion off, waiting for pushes on /ingest/sflow")
        ingest_task = asyncio.create_task(asyncio.sleep(10**9))
    gnmi_task = asyncio.create_task(gnmi_ingestion_loop(gnmi))
    baseline_task = asyncio.create_task(baseline_loop())
    anomaly_task = asyncio.create_task(anomaly_loop())
    partition_task = asyncio.create_task(partition_maintenance_loop())
    freshness_task = asyncio.create_task(source_freshness_loop())
    log.info(
        "ingestion, baseline, anomaly, partition-maintenance, and "
        "source-freshness loops started"
    )
    try:
        yield
    finally:
        for t in (
            ingest_task,
            gnmi_task,
            baseline_task,
            anomaly_task,
            partition_task,
            freshness_task,
        ):
            t.cancel()
        await sflow.close()
        await gnmi.close()


app = FastAPI(title="FlowMind Telemetry API", lifespan=lifespan)
setup_telemetry(app)
app.add_middleware(APIKeyMiddleware)

app.include_router(flows_router.router)
app.include_router(interfaces_router.router)
app.include_router(anomalies_router.router)
app.include_router(traffic_router.router)
app.include_router(topology_router.router)
app.include_router(devices_router.router)
app.include_router(rdma_router.router)
app.include_router(fabric_router.router)
app.include_router(admin_router.router)
app.include_router(tool_audit_router.router)
app.include_router(ingest_router.router)
app.include_router(platform_router.router)


@app.get("/health")
async def health():
    return {"status": "ok"}
