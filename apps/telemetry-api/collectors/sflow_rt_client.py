"""sFlow-RT RESTflow polling client.

The only component that talks to sFlow-RT. Everything downstream reads
from the database populated by the ingestion loop. Keep this client
free of DB coupling so it can be unit-tested against a live sFlow-RT
instance in isolation.
"""
import logging
from datetime import datetime, timezone
from typing import List, Optional

import httpx

from shared.schemas.flow import FlowRecord
from shared.schemas.interface import InterfaceCounter

log = logging.getLogger(__name__)


class SFlowRTClient:
    def __init__(self, base_url: str, timeout: int = 10):
        self.base_url = base_url.rstrip("/")
        self.client = httpx.AsyncClient(timeout=timeout)

    async def health_check(self) -> bool:
        try:
            resp = await self.client.get(f"{self.base_url}/version")
            return resp.status_code == 200
        except Exception as e:
            log.warning(f"sFlow-RT health check failed: {e}")
            return False

    FLOW_NAME = "flowmind"
    FLOW_KEYS = "agent,inputifindex,outputifindex,ipsource,ipdestination,ipprotocol"
    WINDOW_SECONDS = 30   # sFlow-RT reports rates per second; FlowMind stores bytes per poll window

    async def _ensure_flow(self) -> None:
        """sFlow-RT only tracks flows that have been defined. Define ours once (idempotent PUT)."""
        if getattr(self, "_flow_defined", False):
            return
        resp = await self.client.put(f"{self.base_url}/flow/{self.FLOW_NAME}/json",
                                     json={"keys": self.FLOW_KEYS, "value": "bytes", "log": False})
        if resp.status_code not in (200, 204):
            resp.raise_for_status()
        self._flow_defined = True

    async def get_top_flows(
        self,
        max_flows: int = 100,
        min_bytes: int = 0,
    ) -> List[FlowRecord]:
        """Fetch active flows from sFlow-RT (GET /activeflows/ALL/<flow>/json).

        Values are bytes/second, already scaled for sampling by sFlow-RT, so sampling_rate is 1.
        Returns empty list on error — caller should log and continue.
        """
        try:
            await self._ensure_flow()
            resp = await self.client.get(f"{self.base_url}/activeflows/ALL/{self.FLOW_NAME}/json",
                                         params={"maxFlows": max_flows, "minValue": min_bytes})
            resp.raise_for_status()
            now = datetime.now(timezone.utc)
            records: List[FlowRecord] = []
            for row in resp.json():
                try:
                    agent, in_if, out_if, src, dst, proto = (row["key"].split(",") + [""] * 6)[:6]
                    rate = float(row.get("value", 0))
                    records.append(
                        FlowRecord(
                            agent=row.get("agent") or agent,
                            input_if_index=int(in_if or 0),
                            output_if_index=int(out_if or 0),
                            src_ip=src or "0.0.0.0",
                            dst_ip=dst or "0.0.0.0",
                            protocol=int(proto or 0),
                            bytes=int(rate * self.WINDOW_SECONDS),
                            packets=0,
                            sampling_rate=1,
                            timestamp=now,
                        )
                    )
                except Exception as parse_err:
                    log.debug(f"Skipping malformed flow row: {parse_err}")
            return records
        except httpx.HTTPError as e:
            log.error(f"Failed to fetch flows from sFlow-RT: {e}")
            self._flow_defined = False
            return []

    async def get_interface_counters(
        self,
        agent: Optional[str] = None,
    ) -> List[InterfaceCounter]:
        """Fetch interface counters (GET /table/<agent>/<metrics>/json). Rates are per second; converted to
        bytes per poll window to match normalize_counters."""
        agent_path = agent if agent else "ALL"
        metrics = "ifindex,ifname,ifspeed,ifinoctets,ifoutoctets,ifinerrors,ifouterrors"
        try:
            resp = await self.client.get(f"{self.base_url}/table/{agent_path}/{metrics}/json")
            resp.raise_for_status()
            now = datetime.now(timezone.utc)
            counters: List[InterfaceCounter] = []
            for row in resp.json():          # one row per interface: a list of {agent, metricName, metricValue}
                if isinstance(row, list):
                    m = {c["metricName"]: c.get("metricValue") for c in row if isinstance(c, dict)}
                    first = next((c for c in row if isinstance(c, dict)), {})
                    if m.get("ifindex") is None:
                        continue
                    w = self.WINDOW_SECONDS
                    counters.append(
                        InterfaceCounter(
                            agent=first.get("agent", "unknown"),
                            if_index=int(float(m["ifindex"])),
                            if_name=str(m.get("ifname") or f"if{int(float(m['ifindex']))}"),
                            if_speed=int(float(m.get("ifspeed") or 1_000_000_000)),
                            if_in_octets=int(float(m.get("ifinoctets") or 0) * w),
                            if_out_octets=int(float(m.get("ifoutoctets") or 0) * w),
                            if_in_errors=int(float(m.get("ifinerrors") or 0) * w),
                            if_out_errors=int(float(m.get("ifouterrors") or 0) * w),
                            timestamp=now,
                        )
                    )
            return counters
        except httpx.HTTPError as e:
            log.error(f"Failed to fetch interface counters: {e}")
            return []

    async def close(self):
        await self.client.aclose()
