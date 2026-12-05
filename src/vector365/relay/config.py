"""Relay settings, read from environment variables.

  RELAY_SESSION_SECRET          long random string used to sign login tokens (required)
  RELAY_PUBLIC_URL              e.g. https://vector365-relay.up.railway.app (no trailing slash)
  DISCORD_CLIENT_ID             Discord application's OAuth2 client id
  DISCORD_CLIENT_SECRET         Discord application's OAuth2 client secret
  DISCORD_GUILD_ID              your community server's id
  DISCORD_CONTROLLER_ROLE_IDS   comma-separated role ids that count as Controller
  DISCORD_SUPERVISOR_ROLE_IDS   comma-separated role ids that count as Supervisor
  DISCORD_BOT_TOKEN             bot token (flight-plan reader + role refresh); optional
  DISCORD_FP_CHANNEL_ID         flight-plan channel id; optional
  RELAY_DEV_AUTH                "1" to enable /auth/dev-token for local testing (never in production)
"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _ids(value: str) -> frozenset[str]:
    return frozenset(v.strip() for v in value.split(",") if v.strip())


@dataclass(frozen=True)
class Settings:
    session_secret: str
    public_url: str
    discord_client_id: str
    discord_client_secret: str
    discord_guild_id: str
    controller_role_ids: frozenset[str]
    supervisor_role_ids: frozenset[str]
    bot_token: str
    fp_channel_id: str
    dev_auth: bool

    @property
    def redirect_uri(self) -> str:
        return self.public_url.rstrip("/") + "/auth/callback"

    @classmethod
    def from_env(cls, env: dict | None = None) -> Settings:
        env = os.environ if env is None else env
        dev = env.get("RELAY_DEV_AUTH", "") == "1"
        secret = env.get("RELAY_SESSION_SECRET", "")
        if not secret:
            if not dev:
                raise RuntimeError("RELAY_SESSION_SECRET must be set")
            secret = "dev-only-secret"
        return cls(
            session_secret=secret,
            public_url=env.get("RELAY_PUBLIC_URL", "http://127.0.0.1:8000"),
            discord_client_id=env.get("DISCORD_CLIENT_ID", ""),
            discord_client_secret=env.get("DISCORD_CLIENT_SECRET", ""),
            discord_guild_id=env.get("DISCORD_GUILD_ID", ""),
            controller_role_ids=_ids(env.get("DISCORD_CONTROLLER_ROLE_IDS", "")),
            supervisor_role_ids=_ids(env.get("DISCORD_SUPERVISOR_ROLE_IDS", "")),
            bot_token=env.get("DISCORD_BOT_TOKEN", ""),
            fp_channel_id=env.get("DISCORD_FP_CHANNEL_ID", ""),
            dev_auth=dev,
        )
