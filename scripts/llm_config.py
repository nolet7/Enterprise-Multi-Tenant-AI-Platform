"""Merge the lab model route into existing Helm overrides without discarding settings."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "config/models/openrouter.json"

def merge(profile, values, routes):
    alias, route, rate = (profile[k] for k in ("route_id", "route", "rate_card"))
    if route != {"type": "openai", "url": "https://openrouter.ai/api/v1",
                 "model": rate["model"], "key_env": "OPENROUTER_API_KEY"}:
        raise ValueError("Unexpected route or mismatched rate card")
    if rate["provider"] != route["type"] or any(
        type(rate[k]) is not int or rate[k] <= 0
        for k in ("input_micros_per_million", "output_micros_per_million")
    ):
        raise ValueError("Invalid rate card")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", values.get("image", {}).get("digest", "")):
        raise ValueError("Existing release must use an immutable image digest")
    if alias in routes and routes[alias] != route:
        raise ValueError("Existing route differs; review manually")
    routes[alias] = route
    rates = values.setdefault("scale", {}).setdefault("rateCards", {})
    rates["inference:" + alias] = rate
    env = values.setdefault("extraEnvFrom", [])
    for entry in ({"configMapRef": {"name": "lsk-ai-model-routes"}},
                  {"secretRef": {"name": "lsk-ai-provider"}}):
        if entry not in env:
            env.append(entry)
    return values, routes

def main():
    path = Path(sys.argv[1])
    values = json.loads((path / "values.json").read_text(encoding="utf-8"))
    raw = (path / "configmap.json").read_text(encoding="utf-8").strip()
    routes = json.loads(json.loads(raw).get("data", {}).get("MODEL_ROUTES_JSON", "{}")) if raw else {}
    values, routes = merge(json.loads(PROFILE.read_text()), values, routes)
    (path / "merged.json").write_text(json.dumps(values), encoding="utf-8")
    (path / "routes.json").write_text(json.dumps(routes), encoding="utf-8")

if __name__ == "__main__":
    main()
