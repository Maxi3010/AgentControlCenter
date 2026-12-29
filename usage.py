"""Normalize observed usage and estimate optional list-rate equivalents."""
import json
import math
from pathlib import Path

PROVIDERS=("claude","codex","hermes")
BUCKETS=("input_uncached","cache_read","cache_write","output")
RATE_FIELDS={"claude": BUCKETS, "codex": ("input_uncached","cache_read","output")}

def load_rates(path):
    if path is None:
        return {}
    with Path(path).open("r", encoding="utf-8") as stream:
        text = stream.read(16385)
        if len(text)>16384:
            raise ValueError("Rate configuration too large")
        raw = json.loads(text)
    if not isinstance(raw,dict) or set(raw)-set(RATE_FIELDS):
        raise ValueError("Rates must contain only claude/codex provider objects")
    for provider, rates in raw.items():
        if not isinstance(rates,dict) or set(rates)!=set(RATE_FIELDS[provider]):
            raise ValueError("Provide every applicable rate for each configured provider")
        for value in rates.values():
            if type(value) not in (int,float) or not 0 <= value <= 1000000 or not math.isfinite(value):
                raise ValueError("Rates must be finite nonnegative USD per million values")
    return raw

def token(x):
    return x if type(x) is int and 0 <= x <= 10**12 else None

def normalize(row, rates=None):
    provider=row.get("provider")
    raw={k: token(row.get(k)) for k in ("input","output","cache_read","cache_write")}
    completeness=row.get("usage_complete",{})
    known={k:v if completeness.get(k,True) else None for k,v in raw.items()}
    unknown_reason=None
    buckets={k:None for k in BUCKETS}
    if provider=="claude":
        buckets={"input_uncached":known["input"],"cache_read":known["cache_read"],
                 "cache_write":known["cache_write"],"output":known["output"]}
    elif provider=="codex":
        i,c=known["input"],known["cache_read"]
        buckets={"input_uncached":i-c if i is not None and c is not None and i>=c else None,
                 "cache_read":c,"cache_write":None,"output":known["output"]}
        if i is not None and c is not None and c>i:
            buckets["cache_read"]=None
            unknown_reason="Inconsistent cache counts"
        elif raw["cache_write"] not in (None,0):
            unknown_reason="Separate cache-write semantics unverified"
    elif provider=="hermes":
        buckets={"input_uncached":None,"cache_read":known["cache_read"],
                 "cache_write":known["cache_write"],"output":known["output"]}
        unknown_reason="Input/cache overlap unverified"
    fields=RATE_FIELDS.get(provider)
    estimate=None
    if row.get("error"):
        unknown_reason="Source unavailable"
    elif row.get("partial"):
        unknown_reason="Limited log window"
    elif unknown_reason is None and (not fields or any(buckets[k] is None for k in fields)):
        unknown_reason="One or more token buckets unknown"
    if unknown_reason is None and fields and rates:
        estimate=sum(buckets[k]*rates[k]/1_000_000 for k in fields)
    if unknown_reason is None and not rates:
        unknown_reason="No rates configured"
    return {"provider":provider,"session":row.get("session"),"raw":raw,"buckets":buckets,
            "estimate_usd":estimate,"estimate_reason":unknown_reason,"partial":bool(row.get("partial") or row.get("error")),
            "error":bool(row.get("error"))}

def usage_view(rows,rates):
    sessions=[normalize(row,rates.get(row.get("provider"))) for row in rows]
    summaries=[]
    for provider in PROVIDERS:
        selected=[row for row in sessions if row["provider"]==provider]
        if not selected:
            continue
        def total(key):
            values=[r["buckets"][key] for r in selected]
            return sum(values) if all(v is not None for v in values) else None
        estimates=[r["estimate_usd"] for r in selected]
        summaries.append({"provider":provider,"sessions":len(selected),
            "buckets":{k:total(k) for k in BUCKETS},
            "estimate_usd":sum(estimates) if all(v is not None for v in estimates) else None,
            "partial":any(r["partial"] for r in selected),
            "unknown_estimates":sum(v is None for v in estimates)})
    return {"sessions":sessions,"providers":summaries}
