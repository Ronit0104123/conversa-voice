"""
Interactive API-key setup: prompts for each provider key, verifies it against
the provider's API, and writes it to the repo-root .env.

    make keys            # prompt for missing / invalid keys
    make check-keys      # verify what's already in .env (no prompts)

Keys never leave this machine except to the provider they belong to.
"""
from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

import httpx
from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

REPO = Path(__file__).resolve().parents[2]
ENV = REPO / ".env"
EXAMPLE = REPO / ".env.example"

PROVIDERS = [
    {
        "env": "DEEPGRAM_API_KEY",
        "name": "Deepgram — speech-to-text + voice (Flux)",
        "url": "https://console.deepgram.com/signup",
        "how": "Sign up (Google login works) → API Keys → Create Key. $200 free credit, no card.",
        "required": True,
    },
    {
        "env": "GROQ_API_KEY",
        "name": "Groq — optional faster free LLM (set LLM_PROVIDER=groq)",
        "url": "https://console.groq.com/keys",
        "how": "Sign up → API Keys → Create. Free tier, no card.",
        "required": False,
    },
    {
        "env": "SARVAM_API_KEY",
        "name": "Sarvam — optional Hindi/Indian voices (STT_PROVIDER=sarvam TTS_PROVIDER=sarvam)",
        "url": "https://dashboard.sarvam.ai",
        "how": "Sign up → API Keys. Free signup credit.",
        "required": False,
    },
]
OPTIONAL_PAID = [
    {"env": "ANTHROPIC_API_KEY", "name": "Anthropic (paid upgrade)", "required": False},
    {"env": "CARTESIA_API_KEY", "name": "Cartesia (paid upgrade)", "required": False},
]


def verify(env: str, key: str) -> tuple[bool | None, str]:
    """True = valid, False = rejected, None = couldn't tell (network etc.)."""
    try:
        if env == "ANTHROPIC_API_KEY":
            r = httpx.get(
                "https://api.anthropic.com/v1/models",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                timeout=15,
            )
        elif env == "DEEPGRAM_API_KEY":
            r = httpx.get("https://api.deepgram.com/v1/projects", headers={"Authorization": f"Token {key}"}, timeout=15)
        elif env == "GROQ_API_KEY":
            r = httpx.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        elif env == "SARVAM_API_KEY":
            return (True, "saved (verified on first call)") if key else (False, "not set")
        elif env == "CARTESIA_API_KEY":
            r = httpx.get(
                "https://api.cartesia.ai/voices",
                headers={"X-API-Key": key, "Cartesia-Version": "2025-04-16"},
                timeout=15,
            )
        else:
            return None, "no check available"
    except httpx.HTTPError as e:
        return None, f"network error: {e.__class__.__name__}"
    if r.status_code in (401, 403):
        return False, f"rejected ({r.status_code})"
    if r.status_code < 300:
        return True, "verified"
    return None, f"unexpected HTTP {r.status_code}"


def write_env(values: dict[str, str]) -> None:
    lines = (ENV if ENV.exists() else EXAMPLE).read_text().splitlines()
    seen = set()
    out = []
    for line in lines:
        name = line.split("=", 1)[0].strip()
        if name in values and not line.lstrip().startswith("#"):
            out.append(f"{name}={values[name]}")
            seen.add(name)
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in values.items() if k not in seen]
    ENV.write_text("\n".join(out) + "\n")
    os.chmod(ENV, 0o600)


def main() -> int:
    check_only = "--check" in sys.argv
    current = {k: v for k, v in dotenv_values(ENV).items() if v} if ENV.exists() else {}
    updates: dict[str, str] = {}
    all_ok = True

    print("\nConversa voice stack — API keys\n" + "─" * 34)
    from app.config import ollama_available

    print(("✓" if ollama_available() else "✗") + " LLM: gpt-oss-120b via Ollama Cloud (free) — " +
          ("Ollama app running" if ollama_available() else "start the Ollama app and run `ollama signin`"))
    for p in PROVIDERS + [q for q in OPTIONAL_PAID if current.get(q["env"])]:
        key = current.get(p["env"], "")
        status, msg = verify(p["env"], key) if key else (False, "not set")
        mark = {True: "✓", False: "✗", None: "?"}[status]
        print(f"{mark} {p['name']}: {msg}")
        if status is True or check_only:
            all_ok &= status is True or not p["required"]
            continue

        if p.get("url"):
            print(f"  Get one: {p['url']}\n  {p['how']}")
        while True:
            entered = getpass.getpass(f"  Paste {p['env']} (input hidden, Enter to skip): ").strip()
            if not entered:
                all_ok &= not p["required"]
                break
            status, msg = verify(p["env"], entered)
            print(f"  → {msg}")
            if status is not False:
                updates[p["env"]] = entered
                all_ok &= status is True
                break

    if updates:
        write_env(updates)
        print(f"\nSaved {len(updates)} key(s) to {ENV.relative_to(REPO)} (permissions 600).")
    print(
        "\nAll set — restart `make dev` and the demo runs on live models."
        if all_ok
        else "\nMissing keys fall back to demo mode automatically. Run `make keys` again any time."
    )
    return 0 if all_ok or not check_only else 1


if __name__ == "__main__":
    raise SystemExit(main())
