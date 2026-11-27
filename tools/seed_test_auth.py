#!/usr/bin/env python3
"""Pre-seed the auth stores of a fresh test HA config directory.

Creates .storage/auth + .storage/auth_provider.homeassistant (HA 2026.x uses the
hidden ".storage" directory) containing:
  * one owner user (username from --user, random password unless --password)
  * one normal refresh token we know the plaintext of, so we can obtain
    an access token via POST /auth/token (grant_type=refresh_token)
    without manual browser onboarding.

The store formats mirror what HA 2026.11 itself serializes
(auth/auth_store.py, auth/providers/homeassistant.py), so the files are
exactly what HA writes back on its first save.

Usage: python3 tools/seed_test_auth.py --config /path/to/config [--user test] [--password ...]
Prints the credentials and the refresh token to stdout.
"""

from __future__ import annotations

import argparse
import base64
import bcrypt
import json
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path

HA_VERSION = "2026.11.3"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, help="config directory")
    parser.add_argument("--user", default="test")
    parser.add_argument("--password", default=None)
    parser.add_argument("--token-client", default="opencode-cli")
    args = parser.parse_args()

    cfg = Path(args.config)
    storage = cfg / ".storage"
    storage.mkdir(parents=True, exist_ok=True)

    password = args.password or secrets.token_urlsafe(18)
    user_id = uuid.uuid4().hex
    cred_id = uuid.uuid4().hex
    token_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    token = secrets.token_hex(64)
    jwt_key = secrets.token_hex(64)

    pass_hash = base64.b64encode(
        bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=12))
    ).decode()

    auth_store = {
        "key": "auth",
        "version": 1,
        "data": {
            "users": [
                {
                    "id": user_id,
                    "group_ids": [],  # loader migrates non-system users into the admin group
                    "is_owner": True,
                    "is_active": True,
                    "name": args.user,
                    "system_generated": False,
                    "local_only": False,
                }
            ],
            "groups": [],  # loader adds the system groups (fixed ids)
            "credentials": [
                {
                    "id": cred_id,
                    "user_id": user_id,
                    "auth_provider_type": "homeassistant",
                    "auth_provider_id": None,
                    "data": {"username": args.user, "password": pass_hash},
                }
            ],
            "refresh_tokens": [
                {
                    "id": token_id,
                    "user_id": user_id,
                    "client_id": None,
                    "client_name": args.token_client,
                    "client_icon": None,
                    "token_type": "normal",
                    "created_at": now,
                    "access_token_expiration": 1800,
                    "token": token,
                    "jwt_key": jwt_key,
                    "last_used_at": None,
                    "last_used_ip": None,
                    "expire_at": None,
                    "credential_id": None,
                    "version": HA_VERSION,
                }
            ],
        },
    }
    (storage / "auth").write_text(json.dumps(auth_store, indent=2))

    provider_store = {
        "key": "auth_provider.homeassistant",
        "version": 1,
        "data": {
            "users": [
                {
                    "username": args.user,
                    "password": pass_hash,
                }
            ]
        },
    }
    (storage / "auth_provider.homeassistant").write_text(
        json.dumps(provider_store, indent=2)
    )

    print(f"user:     {args.user}")
    print(f"password: {password}")
    print(f"refresh_token (for POST /auth/token): {token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
