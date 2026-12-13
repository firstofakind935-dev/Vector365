"""Discord bot that reads the flight-plan channel (spec section 9).

Needs the Message Content privileged intent turned on for the bot in the Discord
developer portal, and permission to read the flight-plan channel.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from vector365.shared.flightplan import FlightPlan, parse_flight_plan

if TYPE_CHECKING:
    from .app import Hub
    from .config import Settings

log = logging.getLogger("vector365.fpbot")


def plan_from_message(content: str, mentions: list) -> tuple[FlightPlan, str | None, str | None] | None:
    """Parse a post. Returns (plan, pilot display name, pilot username) or None if it isn't a flight plan.
    `mentions` are objects with .id, .display_name and .name (discord.py Members/Users)."""
    plan = parse_flight_plan(content)
    if plan is None:
        if "callsign" in content.lower():
            log.info("post mentions a callsign but couldn't be read as a flight plan: %r", content[:200])
        return None
    pilot = next((m for m in mentions if plan.discord_id and str(m.id) == plan.discord_id), None)
    return plan, (pilot.display_name if pilot else None), (pilot.name if pilot else None)


async def run_fp_bot(settings: Settings, hub: Hub) -> None:
    import discord  # imported here so the rest of the relay works without the bot configured

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)
    channel_id = int(settings.fp_channel_id)

    async def handle(message) -> None:
        if message.channel.id != channel_id or message.author == client.user:
            return
        parsed = plan_from_message(message.content, list(message.mentions))
        if parsed:
            await hub.run(hub.state.upsert_flight_plan, *parsed)

    @client.event
    async def on_ready():
        channel = client.get_channel(channel_id)
        if channel is None:
            log.error("flight-plan bot %s is online but can't see channel %s: invite it to the server and "
                      "let it read that channel", client.user, channel_id)
        else:
            log.info("flight-plan bot %s is online, reading #%s", client.user, channel)

    @client.event
    async def on_message(message):
        await handle(message)

    @client.event
    async def on_message_edit(before, after):
        await handle(after)

    try:
        await client.start(settings.bot_token)
    except discord.PrivilegedIntentsRequired:
        log.error("flight-plan bot can't start: turn on MESSAGE CONTENT INTENT "
                  "under Bot in the Discord developer portal, then restart the relay")
    except discord.LoginFailure:
        log.error("flight-plan bot can't log in: DISCORD_BOT_TOKEN is wrong (reset it under Bot)")
    except Exception:
        log.exception("flight-plan bot stopped")
