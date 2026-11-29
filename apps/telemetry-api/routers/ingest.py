"""Push ingest: an edge forwarder at the customer's site sends sFlow data here.

Used when the telemetry API is hosted and cannot reach the customer's sFlow-RT collector
(the usual case: the collector sits on a private network next to the switches).
All rows are stored under the tenant of the API key that pushed them.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth.context import TenantContext, get_tenant_context, require_role
from db import AsyncSessionLocal
from db.models import FlowSummaryMinute, InterfaceUtilizationMinute
from services.ingest import normalize_counters, normalize_flows
from shared.schemas.flow import FlowRecord
from shared.schemas.interface import InterfaceCounter

router = APIRouter(prefix="/ingest", tags=["ingest"])

MAX_FLOWS = 2000
MAX_COUNTERS = 2000


class SFlowBatch(BaseModel):
    collector: str = Field("edge", max_length=120)
    flows: List[FlowRecord] = Field(default_factory=list, max_length=MAX_FLOWS)
    counters: List[InterfaceCounter] = Field(default_factory=list, max_length=MAX_COUNTERS)


class _FixedTenant:
    """normalize_* resolve a tenant per sFlow agent; pushed data always belongs to the pushing key's tenant."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id

    async def tenant_for(self, kind: str, identifier: str) -> str:
        return self.tenant_id


@router.post("/sflow", dependencies=[Depends(require_role("operator"))])
async def ingest_sflow(batch: SFlowBatch, ctx: TenantContext = Depends(get_tenant_context)):
    now = datetime.now(timezone.utc)
    stale = [f for f in batch.flows if abs((now - f.timestamp).total_seconds()) > 600]
    if stale:
        raise HTTPException(422, f"{len(stale)} flow record(s) are more than 10 minutes old or in the future")
    tenant = _FixedTenant(ctx.tenant_id)
    flow_rows = await normalize_flows(batch.flows, tenant)
    counter_rows = await normalize_counters(batch.counters, tenant)
    async with AsyncSessionLocal() as session:
        if flow_rows:
            session.add_all([FlowSummaryMinute(**r) for r in flow_rows])
        if counter_rows:
            session.add_all([InterfaceUtilizationMinute(**r) for r in counter_rows])
        await session.commit()
    return {"accepted_flows": len(flow_rows), "accepted_counters": len(counter_rows), "tenant_id": ctx.tenant_id}
