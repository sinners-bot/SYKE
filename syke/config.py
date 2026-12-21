from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


@dataclass(frozen=True)
class Settings:
    discord_token: str
    dev_guild_id: int | None
    ai_provider: str  # "openai" | "anthropic" | "none"
    openai_api_key: str
    openai_model: str
    anthropic_api_key: str
    anthropic_model: str
    db_path: str
    scan_limit: int
    min_messages: int
    cache_minutes: int
    default_timezone: str
    default_prefix: str
    owner_ids: frozenset[int] = frozenset()
    yap_chance: float = 0.2
    openai_chat_model: str = ""      # model for yaps and replies; empty = openai_model
    anthropic_chat_model: str = ""   # same for Anthropic
    yap_cooldown: int = 75
    ai_daily_usd: float = 5.0        # estimated daily OpenAI/Anthropic spend cap; 0 = no cap
    lastfm_api_key: str = ""         # free key from last.fm/api — turns on the fm commands
    track_presences: bool = False    # Presence intent (vanity roles); needs it enabled in the Developer Portal
    deep_scan_limit: int = 20000
    manage_install: bool = True
    # Owner web dashboard (off unless a client id, secret and session secret are all set).
    web_enabled: bool = False
    web_port: int = 8080
    web_base_url: str = ""
    contact: str = ""                # shown on the privacy and terms pages (email or Discord handle)
    web_client_id: str = ""
    web_client_secret: str = ""
    web_secret: str = ""
    # THE STRIP game API (off unless a secret is set). The game server sends it as a bearer token.
    strip_api_secret: str = ""
    dashboard_url: str = ""          # the public dashboard website (SYKE_DASHBOARD_URL), e.g. https://x.vercel.app
    # THE STRIP game server (for !marry, !divorce, !partner, !gift). Uses the same secret, sent the other way.
    strip_game_url: str = ""

DEFAULT_OWNER_IDS = "1342786189576634398"


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    return float(raw) if raw else default


def _ids(raw: str) -> frozenset[int]:
    return frozenset(int(part) for part in raw.replace(" ", "").split(",") if part.isdigit())


def load_settings() -> Settings:
    load_dotenv()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    anthropic_key = os.getenv("ANTHROPIC_API_KEY", "").strip()

    provider = os.getenv("SYKE_AI_PROVIDER", "auto").strip().lower() or "auto"
    if provider == "auto":
        provider = "openai" if openai_key else "anthropic" if anthropic_key else "none"
    if provider == "openai" and not openai_key or provider == "anthropic" and not anthropic_key:
        provider = "none"

    dev_guild = os.getenv("SYKE_DEV_GUILD_ID", "").strip()
    client_id = os.getenv("DISCORD_CLIENT_ID", "").strip()
    client_secret = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
    web_secret = os.getenv("SYKE_WEB_SECRET", "").strip()
    base_url = os.getenv("SYKE_WEB_BASE_URL", "").strip().rstrip("/")
    want_web = os.getenv("SYKE_WEB", "").strip().lower() not in {"0", "false", "no", "off", ""}
    web_enabled = want_web and bool(client_id and client_secret and web_secret)
    return Settings(
        discord_token=os.getenv("DISCORD_TOKEN", "").strip(),
        dev_guild_id=int(dev_guild) if dev_guild else None,
        ai_provider=provider,
        openai_api_key=openai_key,
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip(),
        anthropic_api_key=anthropic_key,
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip(),
        openai_chat_model=os.getenv("OPENAI_CHAT_MODEL", "").strip(),
        anthropic_chat_model=os.getenv("ANTHROPIC_CHAT_MODEL", "").strip(),
        db_path=os.getenv("SYKE_DB_PATH", "syke.db").strip(),
        scan_limit=_int("SYKE_SCAN_LIMIT", 3000),
        min_messages=_int("SYKE_MIN_MESSAGES", 15),
        cache_minutes=_int("SYKE_CACHE_MINUTES", 15),
        default_timezone=os.getenv("SYKE_DEFAULT_TIMEZONE", "UTC").strip() or "UTC",
        default_prefix=os.getenv("SYKE_DEFAULT_PREFIX", "!").strip() or "!",
        owner_ids=_ids(os.getenv("SYKE_OWNER_IDS", DEFAULT_OWNER_IDS)),
        yap_chance=min(max(_float("SYKE_YAP_CHANCE", 0.2), 0.0), 1.0),
        yap_cooldown=_int("SYKE_YAP_COOLDOWN", 75),
        ai_daily_usd=max(_float("SYKE_AI_DAILY_USD", 5.0), 0.0),
        lastfm_api_key=os.getenv("LASTFM_API_KEY", "").strip(),
        track_presences=os.getenv("SYKE_PRESENCES", "").strip().lower() in ("1", "true", "yes", "on"),
        deep_scan_limit=_int("SYKE_DEEP_SCAN_LIMIT", 20000),
        manage_install=os.getenv("SYKE_MANAGE_INSTALL", "1").strip().lower() not in {"0", "false", "no", "off"},
        web_enabled=web_enabled,
        web_port=_int("PORT", _int("SYKE_WEB_PORT", 8080)),
        web_base_url=base_url,
        contact=os.getenv("SYKE_CONTACT", "").strip(),
        web_client_id=client_id,
        web_client_secret=client_secret,
        web_secret=web_secret,
        strip_api_secret=os.getenv("SYKE_STRIP_API_SECRET", "").strip(),
        strip_game_url=os.getenv("SYKE_STRIP_GAME_URL", "").strip().rstrip("/"),
        dashboard_url=os.getenv("SYKE_DASHBOARD_URL", "").strip().rstrip("/"),
    )
