#!/usr/bin/env python3
"""Query a Home Assistant instance via the websocket API.

Usage:
  ws_query.py [--host 127.0.0.1] [--port 8124] --user test --password xxx --cmd config_entries
  ws_query.py ... --cmd states --prefix sensor.radiacode
  ws_query.py ... --cmd call --action config_entries/get
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

import aiohttp


async def run(host: str, port: int, user: str, password: str, cmd: str,
              action: str | None = None, prefix: str | None = None) -> None:
    url = f"http://{host}:{port}/api/websocket"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(url, timeout=aiohttp.ClientTimeout(total=30)) as ws:
            # First message: HA auth request
            msg = json.loads(await ws.receive_str())
            if msg.get("type") not in ("auth", "auth_required"):
                print("Unexpected first message:", msg)
                return
            await ws.send_json({"type": "auth", "username": user, "password": password})
            msg = json.loads(await ws.receive_str())
            if msg.get("type") != "auth_ok":
                print("AUTH FAILED:", msg.get("message") or msg.get("requirement"))
                sys.exit(1)
            print("auth ok, ha version:", msg.get("ha_version"))

            mid = 1
            if cmd == "config_entries":
                await ws.send_json({"id": mid, "type": "config_entries/get"})
                msg = json.loads(await ws.receive_str())
                for e in msg.get("result", {}).get("data", []):
                    print(f"- {e.get('title')!r} domain={e.get('domain')} "
                          f"state={e.get('state')} source={e.get('source')} "
                          f"entry_id={e.get('entry_id')}")
            elif cmd == "states":
                await ws.send_json({"id": mid, "type": "get_states"})
                msg = json.loads(await ws.receive_str())
                for s in msg.get("result", []):
                    e = s.get("entity_id", "")
                    if prefix and not e.startswith(prefix):
                        continue
                    attrs = s.get("attributes", {})
                    keep = {k: v for k, v in attrs.items()
                            if k in ("unit_of_measurement", "device_class",
                                     "state_class", "friendly_name", "battery",
                                     "total_counts", "peak_channel", "peak_energy_keV",
                                     "live_time_seconds", "channel", "energy_kev",
                                     "current_device_class")}
                    print(f"{e} = {s.get('state')}  {keep}")
            elif cmd == "call":
                await ws.send_json({"id": mid, "type": action or ""})
                msg = json.loads(await ws.receive_str())
                print(json.dumps(msg, indent=2)[:4000])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8124)
    p.add_argument("--user", default="test")
    p.add_argument("--password", required=True)
    p.add_argument("--cmd", required=True,
                   choices=["config_entries", "states", "call"])
    p.add_argument("--action")
    p.add_argument("--prefix")
    a = p.parse_args()
    asyncio.run(run(a.host, a.port, a.user, a.password, a.cmd,
                    a.action, a.prefix))


if __name__ == "__main__":
    main()
