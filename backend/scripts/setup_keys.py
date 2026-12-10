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

REPO = Path(__file__).resolve().parents[2]
ENV = REPO / ".env"
EXAMPLE = REPO / ".env.example"

PROVIDERS = [
    {
        "env": "DEEPGRAM_API_KEY",
        "name": "Deepgram — speech-to-text (Nova-3, Hindi)",
        "url": "https://console.deepgram.com",
        "how": "Sign up → API Keys → Create a New API Key. Free credit on signup.",
        "required": True,
    },
    {
        "env": "OPENAI_API_KEY",
        "name": "OpenAI — language model (gpt-4.1-mini)",
        "url": "https://platform.openai.com/api-keys",
        "how": "Sign in → API keys → Create new secret key.",
        "required": True,
    },
    {
        "env": "AZURE_SPEECH_KEY",
        "name": "Azure AI Speech — voice (Neural TTS, hi-IN)",
        "url": "https://portal.azure.com",
        "how": "Create a Speech resource (free F0 tier) → Keys and Endpoint. "
        "Set AZURE_SPEECH_REGION in .env to its region (default centralindia).",
        "required": True,
    },
]

DEFAULT_AZURE_REGION = "centralindia"


def verify(env: str, key: str, region: str = DEFAULT_AZURE_REGION) -> tuple[bool | None, str]:
    """True = valid, False = rejected, None = couldn't tell (network etc.)."""
    try:
        if env == "DEEPGRAM_API_KEY":
            r = httpx.get("https://api.deepgram.com/v1/projects", headers={"Authorization": f"Token {key}"}, timeout=15)
        elif env == "OPENAI_API_KEY":
            r = httpx.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=15)
        elif env == "AZURE_SPEECH_KEY":
            # Issuing a token costs nothing; a key from another region is rejected.
            r = httpx.post(
                f"https://{region}.api.cognitive.microsoft.com/sts/v1.0/issueToken",
                headers={"Ocp-Apim-Subscription-Key": key},
                timeout=15,
            )
            if r.status_code in (401, 403):
                return False, f"rejected ({r.status_code}) — is AZURE_SPEECH_REGION ({region}) the resource's region?"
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
    region = os.getenv("AZURE_SPEECH_REGION") or current.get("AZURE_SPEECH_REGION") or DEFAULT_AZURE_REGION

    print("\nConversa voice stack — API keys\n" + "─" * 34)
    for p in PROVIDERS:
        key = current.get(p["env"], "")
        status, msg = verify(p["env"], key, region) if key else (False, "not set")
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
            status, msg = verify(p["env"], entered, region)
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
