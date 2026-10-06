"""
Conversa Ai — configuration loader.

Reads config/models.yaml, config/app.yaml, config/pricing.yaml, config/clinic.yaml
and .env. Everything else in the app imports from here; no direct yaml/os.getenv
calls outside this module.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# ── Paths ─────────────────────────────────────────────────────────────────────
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
_CONFIG_DIR = BACKEND_DIR / "config"

# .env may live at the repo root (documented) or in backend/ — load both,
# never overriding variables already exported in the shell.
if not os.getenv("CONVERSA_SKIP_DOTENV"):  # tests stay isolated from your real keys
    load_dotenv(dotenv_path=REPO_DIR / ".env", override=False)
    load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)


def _load_yaml(name: str) -> Dict[str, Any]:
    path = _CONFIG_DIR / name
    with open(path, "r") as f:
        return yaml.safe_load(f) or {}


# ── App config ────────────────────────────────────────────────────────────────

class AppConfig(BaseModel):
    """Parsed app.yaml."""

    provider_mode: str = "auto"
    stt_mode: Optional[str] = None
    llm_mode: Optional[str] = None
    tts_mode: Optional[str] = None

    caps: Dict[str, Any] = Field(default_factory=dict)
    pipeline: Dict[str, Any] = Field(default_factory=dict)
    metrics: Dict[str, Any] = Field(default_factory=dict)
    features: Dict[str, Any] = Field(default_factory=dict)
    logging: Dict[str, Any] = Field(default_factory=dict)

    def requested_mode(self, service: str) -> str:
        """The configured mode (mock|live|auto) for a service, before key checks.

        Precedence: <SERVICE>_MODE env → per-service yaml → PROVIDER_MODE env → yaml.
        """
        mode = (
            os.getenv(f"{service.upper()}_MODE")
            or getattr(self, f"{service}_mode", None)
            or os.getenv("PROVIDER_MODE")
            or self.provider_mode
        )
        return (mode or "auto").lower()

    @property
    def db_path(self) -> Path:
        """SQLite file, used only when DATABASE_URL is not set (local fallback)."""
        raw = os.getenv("DB_PATH") or self.metrics.get("db_path", "data/conversa.db")
        p = Path(raw)
        if not p.is_absolute():
            p = BACKEND_DIR / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def vad_stop_secs(self) -> float:
        return float(self.pipeline.get("vad_stop_secs", 0.2))

    @property
    def max_session_minutes(self) -> float:
        return float(self.caps.get("max_session_minutes", 10))

    @property
    def max_tokens_per_turn(self) -> int:
        return int(self.caps.get("max_tokens_per_turn", 400))

    @property
    def user_idle_secs(self) -> float:
        return float(self.caps.get("user_idle_secs", 12))

    def feature(self, name: str, default: bool = False) -> bool:
        return bool(self.features.get(name, default))


# ── Models config ─────────────────────────────────────────────────────────────

class ModelsConfig(BaseModel):
    """Parsed models.yaml."""

    stt: Dict[str, Any] = Field(default_factory=dict)
    llm: Dict[str, Any] = Field(default_factory=dict)
    tts: Dict[str, Any] = Field(default_factory=dict)

    def provider(self, service: str) -> str:
        """Explicit <SERVICE>_PROVIDER wins; otherwise the first of `default` +
        `fallback` (models.yaml) whose key is available, e.g. Groq when a Groq key
        is set, else the free Ollama Cloud model."""
        override = os.getenv(f"{service.upper()}_PROVIDER")
        if override:
            return override
        section: Dict[str, Any] = getattr(self, service)
        candidates = [section.get("default", "mock"), *section.get("fallback", [])]
        secrets = get_secrets()
        return next((c for c in candidates if secrets.has_key(c)), candidates[0])

    def provider_config(self, service: str, provider: Optional[str] = None) -> Dict[str, Any]:
        section: Dict[str, Any] = getattr(self, service)
        return section.get("providers", {}).get(provider or self.provider(service), {})

    # Backwards-compatible accessors
    def stt_provider(self) -> str:
        return self.provider("stt")

    def llm_provider(self) -> str:
        return self.provider("llm")

    def tts_provider(self) -> str:
        return self.provider("tts")


# ── Clinic config ─────────────────────────────────────────────────────────────

class Provider(BaseModel):
    id: str
    name: str
    title: str
    specialties: List[str] = Field(default_factory=list)
    days: List[str] = Field(default_factory=list)


class VisitType(BaseModel):
    label: str
    minutes: int


class ClinicConfig(BaseModel):
    """Parsed clinic.yaml — the practice the agent answers for."""

    name: str
    agent_name: str = "Ava"
    timezone: str = "America/Los_Angeles"
    phone: str = ""
    address: str = ""
    parking: str = ""
    hours: Dict[str, str] = Field(default_factory=dict)
    after_hours: str = ""
    insurance_accepted: List[str] = Field(default_factory=list)
    self_pay: str = ""
    new_patient_notes: str = ""
    providers: List[Provider] = Field(default_factory=list)
    visit_types: Dict[str, VisitType] = Field(default_factory=dict)
    escalation: Dict[str, str] = Field(default_factory=dict)
    # Spoken in emergencies: "911" / "988" (US), "112" / "14416 Tele-MANAS" (India).
    emergency_number: str = "911"
    crisis_line: str = "988"

    def provider_by_id(self, provider_id: str) -> Optional[Provider]:
        return next((p for p in self.providers if p.id == provider_id), None)


class PricingConfig(BaseModel):
    """Parsed pricing.yaml."""

    stt: Dict[str, Any] = Field(default_factory=dict)
    llm: Dict[str, Any] = Field(default_factory=dict)
    tts: Dict[str, Any] = Field(default_factory=dict)


# ── Secrets ───────────────────────────────────────────────────────────────────

# provider name → env var holding its key
_KEY_ENV = {
    "deepgram": "DEEPGRAM_API_KEY",
    "deepgram_flux": "DEEPGRAM_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "anthropic_sonnet": "ANTHROPIC_API_KEY",
    "groq": "GROQ_API_KEY",
    "sarvam": "SARVAM_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GOOGLE_API_KEY",
    "cartesia": "CARTESIA_API_KEY",
    "elevenlabs": "ELEVENLABS_API_KEY",
    "inworld": "INWORLD_API_KEY",
}


def ollama_host() -> str:
    return os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


@lru_cache(maxsize=1)
def ollama_available() -> bool:
    """True when the Ollama app answers (it proxies `-cloud` models to Ollama Cloud)."""
    import httpx

    try:
        return httpx.get(f"{ollama_host()}/api/tags", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


class Secrets:
    """API keys from environment. Never logged, never sent to the browser."""

    def key_for(self, provider: str) -> Optional[str]:
        env = _KEY_ENV.get(provider.lower())
        return os.getenv(env) if env else None

    def has_key(self, provider: str) -> bool:
        p = provider.lower()
        if p == "mock":
            return True
        if p == "ollama":
            return ollama_available()
        return bool(self.key_for(p))


# ── Cached loaders ────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def get_app_config() -> AppConfig:
    return AppConfig(**_load_yaml("app.yaml"))


@lru_cache(maxsize=1)
def get_models_config() -> ModelsConfig:
    return ModelsConfig(**_load_yaml("models.yaml"))


@lru_cache(maxsize=1)
def get_clinic_config() -> ClinicConfig:
    return ClinicConfig(**_load_yaml("clinic.yaml"))


@lru_cache(maxsize=1)
def get_pricing_config() -> PricingConfig:
    return PricingConfig(**_load_yaml("pricing.yaml"))


@lru_cache(maxsize=1)
def get_secrets() -> Secrets:
    return Secrets()


def database_url() -> tuple[str, Dict[str, Any]]:
    """SQLAlchemy async URL + driver connect_args.

    DATABASE_URL accepts the plain URL Neon / Supabase / RDS give you
    (postgres:// or postgresql://, with ?sslmode=require). Without it, the app
    falls back to a local SQLite file so it still starts.
    """
    raw = os.getenv("DATABASE_URL", "").strip()
    if not raw:
        return f"sqlite+aiosqlite:///{get_app_config().db_path}", {}

    from sqlalchemy.engine import make_url

    url = make_url(raw)
    if url.drivername in ("postgres", "postgresql", "postgresql+psycopg2", "postgresql+psycopg"):
        url = url.set(drivername="postgresql+asyncpg")
    query = dict(url.query)
    connect_args: Dict[str, Any] = {}
    # asyncpg doesn't understand libpq's sslmode / channel_binding params.
    sslmode = query.pop("sslmode", None)
    query.pop("channel_binding", None)
    if sslmode in ("require", "verify-ca", "verify-full"):
        connect_args["ssl"] = "require"
    # Neon's "-pooler" (PgBouncer) endpoint is for many short-lived clients. This
    # server is one long-lived process with its own pool, so the direct endpoint
    # is faster: one round trip per query instead of two, and statements can be
    # cached. Set DB_USE_POOLER=1 to keep the pooler (e.g. many serverless instances).
    if url.host and "-pooler." in url.host:
        if os.getenv("DB_USE_POOLER"):
            connect_args["statement_cache_size"] = 0  # PgBouncer can't keep prepared statements
        else:
            url = url.set(host=url.host.replace("-pooler.", ".", 1))
    return url.set(query=query).render_as_string(hide_password=False), connect_args


def database_kind() -> str:
    return "postgresql" if os.getenv("DATABASE_URL", "").strip() else "sqlite"


def effective_mode(service: str) -> str:
    """Resolve mock|live for a service, applying 'auto' against available keys."""
    requested = get_app_config().requested_mode(service)
    provider = get_models_config().provider(service)
    if provider == "mock":
        return "mock"
    if requested == "auto":
        return "live" if get_secrets().has_key(provider) else "mock"
    return requested


def stack_summary() -> Dict[str, Any]:
    """Public, key-free description of the active stack (safe for the browser)."""
    mods = get_models_config()
    out: Dict[str, Any] = {}
    for service in ("stt", "llm", "tts"):
        provider = mods.provider(service)
        mode = effective_mode(service)
        cfg = mods.provider_config(service, provider)
        out[service] = {
            "provider": provider if mode == "live" else "mock",
            "configured_provider": provider,
            "model": cfg.get("model") or cfg.get("voice"),
            "mode": mode,
            "key_present": get_secrets().has_key(provider),
        }
    out["live"] = all(out[s]["mode"] == "live" for s in ("stt", "llm", "tts"))
    out["database"] = database_kind()
    return out
