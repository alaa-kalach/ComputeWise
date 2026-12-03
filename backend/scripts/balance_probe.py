"""Account balance probe (Fix 5, Person 3): record the REAL shape of the two balance calls.

Run from backend/ with OPENROUTER_MANAGEMENT_KEY and RUNPOD_API_KEY in the repo's .env:
    python -m scripts.balance_probe

It only READS and costs nothing:
  * OpenRouter:  GET /api/v1/credits       (management key)  -> total_credits, total_usage
  * RunPod:      GET /v2/billing/balance   (needs the API key scope "billing:read")
                                           -> balanceAmount, billingMode
Each call is also tried with a bad key, to record the error shape.

The real amounts are printed here in your terminal only. What is saved to
docs/notes/balance_samples/ keeps the field names and drops every amount ("<number>"),
and no key is ever written anywhere.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
from dotenv import dotenv_values

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
OUT_DIR = REPO / "docs" / "notes" / "balance_samples"

OPENROUTER_CREDITS = "https://openrouter.ai/api/v1/credits"
RUNPOD_BALANCE = "https://api.runpod.io/v2/billing/balance"
BAD_KEY = "not-a-real-key"


def shape(value: Any) -> Any:
    """Keep field names and types, drop amounts."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(v) for v in value]
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return "<number>"
    return value


def call(client: httpx.Client, step: str, url: str, key: str, *, show: bool) -> tuple[int, Any]:
    r = client.get(url, headers={"Authorization": f"Bearer {key}"})
    try:
        payload = r.json() if r.content else None
    except ValueError:
        payload = r.text[:200]
    sample = {"request": {"method": "GET", "url": url}, "status": r.status_code, "response": shape(payload)}
    (OUT_DIR / f"{step}.json").write_text(json.dumps(sample, indent=2) + "\n")
    print(f"{step:<28} {r.status_code}  {payload if show else '(error shape saved)'}")
    return r.status_code, payload


def main() -> int:
    env = dotenv_values(REPO / ".env")
    openrouter = (env.get("OPENROUTER_MANAGEMENT_KEY") or "").strip()
    runpod = (env.get("RUNPOD_API_KEY") or "").strip()
    if not openrouter and not runpod:
        print("Neither OPENROUTER_MANAGEMENT_KEY nor RUNPOD_API_KEY is set in .env")
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    client = httpx.Client(timeout=30)

    if openrouter:
        call(client, "01_openrouter_credits", OPENROUTER_CREDITS, openrouter, show=True)
        call(client, "02_openrouter_bad_key", OPENROUTER_CREDITS, BAD_KEY, show=False)
    else:
        print("OPENROUTER_MANAGEMENT_KEY missing: skipped OpenRouter")

    if runpod:
        status, _ = call(client, "03_runpod_balance", RUNPOD_BALANCE, runpod, show=True)
        if status == 403:
            print("   RunPod says 403: the API key needs the scope 'billing:read'. "
                  "Create a new key with that scope in the RunPod console and put it in .env.")
        call(client, "04_runpod_bad_key", RUNPOD_BALANCE, BAD_KEY, show=False)
    else:
        print("RUNPOD_API_KEY missing: skipped RunPod")
    return 0


if __name__ == "__main__":
    sys.exit(main())
