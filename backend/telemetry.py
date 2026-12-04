"""Optional Azure Application Insights custom events (set APPLICATIONINSIGHTS_CONNECTION_STRING)."""
from __future__ import annotations

import json
import threading
import urllib.request
from datetime import datetime, timezone
from typing import Dict

from .config import env


def track_event(name: str, properties: Dict, measurements: Dict) -> None:
    conn = env("APPLICATIONINSIGHTS_CONNECTION_STRING")
    if not conn:
        return
    parts = dict(p.split("=", 1) for p in conn.split(";") if "=" in p)
    ikey, endpoint = parts.get("InstrumentationKey"), parts.get("IngestionEndpoint", "https://dc.services.visualstudio.com/")
    if not ikey:
        return
    envelope = {
        "name": "Microsoft.ApplicationInsights.Event", "time": datetime.now(timezone.utc).isoformat(), "iKey": ikey,
        "data": {"baseType": "EventData", "baseData": {"ver": 2, "name": name,
                 "properties": {k: str(v) for k, v in properties.items()}, "measurements": measurements}},
    }
    req = urllib.request.Request(endpoint.rstrip("/") + "/v2/track", data=json.dumps([envelope]).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")

    def _send():
        try:
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:  # telemetry must never affect requests
            pass

    t = threading.Thread(target=_send, daemon=True)
    t.start()
    t.join(timeout=1.5)  # serverless freezes after response; give the send a brief chance
