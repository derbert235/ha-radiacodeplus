#!/usr/bin/env python3
"""E2E monitor for the radiacodeplus 0.5.0 test on the native-Mac HA.

Watches the running HA (default: the ha-mac-test config dir) for the
RC-103 appearing on the Mac's Bluetooth, then drives the full path:

  1. detect the device advertisement (debug log line w/ service UUID)
  2. detect the radiacodeplus discovery flow (config flow manager)
  3. auto-complete the flow (empty data: all fields optional w/ defaults)
  4. watch the config entry come up + entities populate
  5. record everything to <config>/e2e_result.json

Usage:
  .venv/bin/python tools/e2e_monitor.py --config <ha config dir> \
      [--port 8123] [--max-minutes 45] [--no-autocomplete]

The refresh token in <config>/.credentials is used for auth; the rotated
token is written back so the next run works too.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import time

import aiohttp

AD_SERVICE_UUID = "e63215e5-7003-49d8-96b0-b024798fb901"
AD_NAME_RE = re.compile(r"name=RadiaCode", re.IGNORECASE)
DOMAIN = "radiacodeplus"


class Monitor:
    def __init__(self, args: argparse.Namespace) -> None:
        self.base = f"http://127.0.0.1:{args.port}"
        self.cfg = os.path.abspath(args.config)
        self.max_s = args.max_minutes * 60
        self.auto = not args.no_autocomplete
        self.result: dict = {
            "started": time.time(),
            "advertisements_seen": 0,
            "ad_addresses": set(),
            "flows": [],
            "completed": False,
            "entry": None,
            "entities": [],
            "logs": [],
        }
        self._log_offset = -1
        self._tok: str | None = None
        self._tok_at = 0.0
        self._tok_fails = 0

    # -- auth ----------------------------------------------------------
    async def token(self, sess: aiohttp.ClientSession) -> str:
        rt = open(f"{self.cfg}/.credentials").read().strip()
        async with sess.post(
            f"{self.base}/auth/token",
            data={"grant_type": "refresh_token", "refresh_token": rt},
        ) as r:
            d = await r.json()
        if "access_token" not in d:
            raise RuntimeError(f"token exchange failed: {d}")
        if d.get("refresh_token"):
            open(f"{self.cfg}/.credentials", "w").write(d["refresh_token"])
        self._tok = d["access_token"]
        self._tok_at = time.time()
        self._tok_fails = 0
        return self._tok

    async def ensure_token(self, sess: aiohttp.ClientSession) -> str:
        """Re-exchange the JWT before it expires (30 min) so long runs
        keep working; keep the old token if the exchange fails (HA down)."""
        if self._tok is None or time.time() - self._tok_at > 1500:
            try:
                return await self.token(sess)
            except Exception as e:
                self._tok_fails += 1
                if self._tok_fails <= 3 or self._tok_fails % 20 == 0:
                    self.result["logs"].append(f"token re-exchange failed: {e!r}")
        return self._tok or ""

    # -- advertisement detector (debug log lines) ------------------------
    def tail_advertisements(self) -> int:
        """Count new RC-103 advertisement lines in home-assistant.log."""
        path = f"{self.cfg}/home-assistant.log"
        new = 0
        try:
            size = os.path.getsize(path)
            if self._log_offset is None or size < self._log_offset:
                self._log_offset = 0  # rotated
            if size <= self._log_offset:
                return 0
            with open(path, "r", errors="replace") as f:
                f.seek(self._log_offset)
                for line in f:
                    if AD_SERVICE_UUID in line or AD_NAME_RE.search(line):
                        new += 1
                        self.result["advertisements_seen"] += 1
                        m = re.search(r"address=([0-9A-F:]{17})", line)
                        if m:
                            self.result["ad_addresses"].add(m.group(1))
        except FileNotFoundError:
            return 0
        self._log_offset = size
        return new

    # -- flow / entry inspection -----------------------------------------
    async def get_flows(self, sess: aiohttp.ClientSession, tok: str):
        async with sess.ws_connect(f"{self.base}/api/websocket") as ws:
            await ws.receive_str()
            await ws.send_str(
                json.dumps({"type": "auth", "access_token": tok})
            )
            a = json.loads(await ws.receive_str())
            if a.get("type") != "auth_ok":
                return []
            await ws.send_str(
                json.dumps({"id": 1, "type": "config_entries/flow/progress"})
            )
            while True:
                m = json.loads(await ws.receive_str())
                if m.get("id") == 1:
                    return m.get("result") or []

    async def get_entries(self, sess: aiohttp.ClientSession, tok: str):
        """config_entries/get over WS (includes domain/title/state)."""
        async with sess.ws_connect(f"{self.base}/api/websocket") as ws:
            await ws.receive_str()
            await ws.send_str(
                json.dumps({"type": "auth", "access_token": tok})
            )
            a = json.loads(await ws.receive_str())
            if a.get("type") != "auth_ok":
                return None
            await ws.send_str(json.dumps({"id": 1, "type": "config_entries/get"}))
            while True:
                m = json.loads(await ws.receive_str())
                if m.get("id") == 1:
                    res = m.get("result")
                    entries = res if isinstance(res, list) else (res or {}).get("entries", [])
                    return entries

    async def get_states(self, sess: aiohttp.ClientSession, tok: str):
        async with sess.ws_connect(f"{self.base}/api/websocket") as ws:
            await ws.receive_str()
            await ws.send_str(
                json.dumps({"type": "auth", "access_token": tok})
            )
            a = json.loads(await ws.receive_str())
            if a.get("type") != "auth_ok":
                return []
            await ws.send_str(json.dumps({"id": 1, "type": "get_states"}))
            while True:
                m = json.loads(await ws.receive_str())
                if m.get("id") == 1:
                    states = m.get("result") or []
                    return [
                        s
                        for s in states
                        if DOMAIN in s.get("entity_id", "")
                        or "radiacode" in json.dumps(s.get("attributes", {})).lower()
                    ]

    async def complete_flow(self, sess: aiohttp.ClientSession, tok: str, flow_id: str):
        async with sess.post(
            f"{self.base}/api/config/config_entries/flow/{flow_id}",
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            data=json.dumps({}),
        ) as r:
            return r.status, await r.json()

    # -- main loop -------------------------------------------------------
    async def run(self) -> None:
        log = self.result["logs"].append
        log("monitor started")
        async with aiohttp.ClientSession() as sess:
            tok = await self.token(sess)
            log("token exchange OK")
            # radiacodeplus debug logging
            async with sess.ws_connect(f"{self.base}/api/websocket") as ws:
                await ws.receive_str()
                await ws.send_str(json.dumps({"type": "auth", "access_token": tok}))
                a = json.loads(await ws.receive_str())
                if a.get("type") == "auth_ok":
                    await ws.send_str(
                        json.dumps(
                            {
                                "id": 1,
                                "type": "logger/integration_log_level",
                                "integration": DOMAIN,
                                "level": "DEBUG",
                                "persistence": "none",
                            }
                        )
                    )
                    await ws.receive_str()
                    log("radiacodeplus DEBUG logging enabled")
            self._log_offset = os.path.getsize(f"{self.cfg}/home-assistant.log")

            deadline = time.time() + self.max_s
            saw_flow = False
            while time.time() < deadline:
                tok = await self.ensure_token(sess)
                self.tail_advertisements()
                try:
                    flows = await self.get_flows(sess, tok)
                except Exception as e:  # HA restarting?
                    log(f"flow poll error: {e!r}")
                    await asyncio.sleep(5)
                    continue
                rc_flows = [f for f in flows if f.get("handler") == DOMAIN]
                for f in rc_flows:
                    if f.get("flow_id") not in [x.get("flow_id") for x in self.result["flows"]]:
                        self.result["flows"].append(f)
                        log(f"DISCOVERY FLOW: step={f.get('step_id')} title={f.get('title_placeholders')} cur_step={f.get('cur_step')}")
                if rc_flows and self.auto and not self.result["completed"]:
                    f = rc_flows[0]
                    log(f"auto-completing flow {f.get('flow_id')} (step {f.get('step_id')})")
                    status, body = await self.complete_flow(sess, tok, f.get("flow_id"))
                    log(f"complete_flow -> {status} {json.dumps(body)[:300]}")
                    self.result["completed"] = status == 200
                    saw_flow = True
                # entry state + entities once a flow existed
                if saw_flow:
                    try:
                        entries = await self.get_entries(sess, tok)
                    except Exception:
                        entries = None
                    for e in entries or []:
                        if e.get("domain") == DOMAIN:
                            self.result["entry"] = {
                                "title": e.get("title"),
                                "state": e.get("state"),
                                "reason": e.get("reason"),
                                "error_reason_translation_key": e.get("error_reason_translation_key"),
                            }
                            log(f"entry: {self.result['entry']}")
                    try:
                        self.result["entities"] = await self.get_states(sess, tok)
                    except Exception:
                        pass
                    self.save()
                if self.result["advertisements_seen"] or rc_flows:
                    self.save()
                await asyncio.sleep(3)
        # final: collect states one more time
        async with aiohttp.ClientSession() as sess:
            try:
                tok = await self.ensure_token(sess)
                self.result["entities"] = await self.get_states(sess, tok)
            except Exception as e:
                self.result["logs"].append(f"final states failed: {e!r}")
        self.result["finished"] = time.time()
        self.save()
        self.print_summary()

    def save(self) -> None:
        out = dict(self.result)
        out["ad_addresses"] = sorted(out["ad_addresses"])
        out["flows"] = [
            {k: v for k, v in f.items() if k in ("flow_id", "handler", "step_id", "title_placeholders", "cur_step", "context")}
            for f in out["flows"]
        ]
        with open(f"{self.cfg}/e2e_result.json", "w") as f:
            json.dump(out, f, indent=1, default=str)

    def print_summary(self) -> None:
        print("=" * 60)
        print(f"advertisements seen: {self.result['advertisements_seen']}")
        print(f"ad addresses: {sorted(self.result['ad_addresses'])}")
        print(f"flows: {len(self.result['flows'])}")
        for f in self.result["flows"]:
            print(f"  {f}")
        print(f"completed: {self.result['completed']}")
        print(f"entry: {self.result['entry']}")
        for e in self.result["entities"][:20]:
            print(f"  {e.get('entity_id')}: {e.get('state')} {e.get('attributes', {}).get('unit_of_measurement', '')}")
        print("logs:")
        for l in self.result["logs"][-40:]:
            print(f"  {l}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--port", type=int, default=8123)
    ap.add_argument("--max-minutes", type=float, default=45)
    ap.add_argument("--no-autocomplete", action="store_true")
    args = ap.parse_args()
    asyncio.run(Monitor(args).run())


if __name__ == "__main__":
    main()
