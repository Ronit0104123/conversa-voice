"""
Run the second listen (app/quality/second_pass.py) on recorded calls that
don't have one yet: calls made before it existed, or without a Gemini key.

    uv run python -m scripts.second_listen [--agent ID] [--limit 50] [--redo]

Needs GOOGLE_API_KEY. Sends each call's caller turns to Gemini, then saves
its transcripts and the call's rebuilt flags.
"""
from __future__ import annotations

import argparse
import asyncio

import app.config  # noqa: F401  (loads .env)
from app.agents.repo import AgentRepo
from app.core.store import CallRepo, close_db, init_db
from app.quality import second_pass
from app.quality.flags import summarize


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", help="only this agent's calls")
    parser.add_argument("--limit", type=int, default=50, help="newest calls to look at")
    parser.add_argument("--redo", action="store_true", help="also calls that already have a second listen")
    args = parser.parse_args()
    if not second_pass.api_key():
        raise SystemExit("Set GOOGLE_API_KEY first.")

    await init_db()
    keyterms, failed = {}, 0
    try:
        for call in await CallRepo.recorded_rows(args.agent, limit=args.limit):
            if call.get("asr_check") and not args.redo:
                continue
            agent_id = call.get("agent_id")
            if agent_id not in keyterms:
                agent = await AgentRepo.get(agent_id) if agent_id else None
                keyterms[agent_id] = agent.config.stt.keyterms if agent else []
            try:
                check = await second_pass.check_call(call["id"], call.get("turn_log") or {}, call.get("recording"), keyterms[agent_id])
            except Exception as e:  # Gemini overloaded, a bad answer: the next run picks it up
                print(f"{call['id']}: skipped ({e})")
                failed += 1
                continue
            if check is None:
                print(f"{call['id']}: no recording file")
                continue
            flags = second_pass.all_flags(call.get("turn_log") or {}, check)
            await CallRepo.save(call["id"], asr_check=check, flags=flags, quality=summarize(call.get("turn_log") or {}, flags))
            mismatches = sum(1 for f in flags if f["type"] == "asr_mismatch")
            print(f"{call['id']}: {len(check['turns'])} turns, {mismatches} mismatched")
    finally:
        await close_db()
    if failed:
        raise SystemExit(f"{failed} call(s) skipped; run again later.")


if __name__ == "__main__":
    asyncio.run(main())
