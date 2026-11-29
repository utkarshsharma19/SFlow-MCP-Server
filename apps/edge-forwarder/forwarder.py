"""FlowMind edge forwarder: reads the local sFlow-RT collector and pushes to a hosted FlowMind API.

Runs at the customer's site, next to sFlow-RT (which receives sFlow UDP from switches and hosts).
Only outbound HTTPS is needed; nothing has to be opened to the internet.

  SFLOW_RT_URL       local collector, default http://localhost:8008
  FLOWMIND_API_URL   hosted telemetry API, e.g. https://flowmind-api.onrender.com
  FLOWMIND_API_KEY   an API key with role operator or higher for your tenant
  INTERVAL_SECONDS   default 30 (must match the API's poll window)
"""
from __future__ import annotations

import logging
import os
import sys
import time
from datetime import datetime, timezone

import httpx

log = logging.getLogger("flowmind-edge")
FLOW_NAME = "flowmind"
FLOW_KEYS = "agent,inputifindex,outputifindex,ipsource,ipdestination,ipprotocol"
COUNTER_METRICS = "ifindex,ifname,ifspeed,ifinoctets,ifoutoctets,ifinerrors,ifouterrors"


def read_collector(rt: httpx.Client, window: int) -> dict:
    """sFlow-RT reports per-second rates; the API stores bytes per window."""
    rt.put(f"/flow/{FLOW_NAME}/json", json={"keys": FLOW_KEYS, "value": "bytes", "log": False})
    now = datetime.now(timezone.utc).isoformat()
    flows = []
    for row in rt.get(f"/activeflows/ALL/{FLOW_NAME}/json", params={"maxFlows": 500, "minValue": 0}).json():
        agent, in_if, out_if, src, dst, proto = (row["key"].split(",") + [""] * 6)[:6]
        flows.append({"agent": row.get("agent") or agent, "input_if_index": int(in_if or 0), "output_if_index": int(out_if or 0),
                      "src_ip": src or "0.0.0.0", "dst_ip": dst or "0.0.0.0", "protocol": int(proto or 0),
                      "bytes": int(float(row.get("value", 0)) * window), "packets": 0, "sampling_rate": 1, "timestamp": now})
    counters = []
    for row in rt.get(f"/table/ALL/{COUNTER_METRICS}/json").json():
        if not isinstance(row, list):
            continue
        m = {c["metricName"]: c.get("metricValue") for c in row if isinstance(c, dict)}
        if m.get("ifindex") is None:
            continue
        agent = next((c.get("agent") for c in row if isinstance(c, dict)), "unknown")
        num = lambda k: float(m.get(k) or 0)
        counters.append({"agent": agent, "if_index": int(float(m["ifindex"])), "if_name": str(m.get("ifname") or f"if{m['ifindex']}"),
                         "if_speed": int(num("ifspeed") or 1_000_000_000), "if_in_octets": int(num("ifinoctets") * window),
                         "if_out_octets": int(num("ifoutoctets") * window), "if_in_errors": int(num("ifinerrors") * window),
                         "if_out_errors": int(num("ifouterrors") * window), "timestamp": now})
    return {"flows": flows, "counters": counters}


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    api, key = os.getenv("FLOWMIND_API_URL", "").rstrip("/"), os.getenv("FLOWMIND_API_KEY", "")
    if not api or not key:
        sys.exit("Set FLOWMIND_API_URL and FLOWMIND_API_KEY")
    window = int(os.getenv("INTERVAL_SECONDS", "30"))
    collector = os.getenv("COLLECTOR_NAME", os.uname().nodename)
    rt = httpx.Client(base_url=os.getenv("SFLOW_RT_URL", "http://localhost:8008"), timeout=10)
    out = httpx.Client(base_url=api, timeout=30, headers={"X-API-Key": key})
    log.info("forwarding %s -> %s every %ss", rt.base_url, api, window)
    backoff = window
    while True:
        start = time.monotonic()
        try:
            batch = read_collector(rt, window) | {"collector": collector}
            r = out.post("/ingest/sflow", json=batch)
            r.raise_for_status()
            log.info("pushed %s flows, %s counters", r.json().get("accepted_flows"), r.json().get("accepted_counters"))
            backoff = window
        except httpx.HTTPStatusError as e:
            log.error("API refused the batch: %s %s", e.response.status_code, e.response.text[:200])
            backoff = min(backoff * 2, 600)
        except Exception as e:   # collector down, network blip, hosted API asleep: keep going
            log.warning("push failed: %s", e)
            backoff = min(backoff * 2, 600)
        time.sleep(max(1, (window if backoff == window else backoff) - (time.monotonic() - start)))


if __name__ == "__main__":
    main()
