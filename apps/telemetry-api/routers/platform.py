"""Platform provisioning: a trusted platform (e.g. GPUProof) creates one tenant per customer and gets two keys.

  edge key   (role operator) - runs on the customer's edge forwarder; can push data and read its own tenant
  reader key (role viewer)   - kept by the platform; passed to the MCP server to read only this tenant

Guarded by PLATFORM_ADMIN_TOKEN (header X-Platform-Token). If the variable is unset the endpoint is disabled.
Calling it again for the same slug keeps the tenant and issues fresh keys (old ones are revoked).
"""
from __future__ import annotations

import hmac
import os
import re

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from db import AsyncSessionLocal
from db.models import APIKey, Tenant
from services.api_key_rotation import mint_key
from services.rls_session import bypass_rls

router = APIRouter(prefix="/platform", tags=["platform"])


class TenantIn(BaseModel):
    slug: str = Field(min_length=3, max_length=64)
    name: str = Field(min_length=1, max_length=255)


def _check(token: str | None) -> None:
    want = os.getenv("PLATFORM_ADMIN_TOKEN", "")
    if not want:
        raise HTTPException(404, "not enabled")
    if not token or not hmac.compare_digest(token, want):
        raise HTTPException(401, "bad platform token")


@router.post("/tenants")
async def provision_tenant(body: TenantIn, x_platform_token: str | None = Header(default=None)):
    _check(x_platform_token)
    slug = body.slug.lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", slug):
        raise HTTPException(422, "slug must be lowercase letters, digits and dashes")
    async with AsyncSessionLocal() as db:
        async with db.begin():
            async with bypass_rls(db):
                t = (await db.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none()
                if t is None:
                    t = Tenant(slug=slug, name=body.name)
                    db.add(t)
                    await db.flush()
                tenant_id = str(t.id)
                await db.execute(update(APIKey).where(APIKey.tenant_id == tenant_id, APIKey.name.in_(["edge", "reader"]))
                                 .values(is_active=False))
    async with AsyncSessionLocal() as db:
        edge = await mint_key(db, tenant_id=tenant_id, role="operator", name="edge")
    async with AsyncSessionLocal() as db:
        reader = await mint_key(db, tenant_id=tenant_id, role="viewer", name="reader")
    return {"tenant_id": tenant_id, "slug": slug, "edge_key": edge.plaintext, "reader_key": reader.plaintext}
