"""Read-only, opt-in telemetry adapters. Never expose prompt text or tool arguments."""
from pathlib import Path
import json
import sqlite3
import re
from collections import Counter
from source_discovery import Discovered, open_regular, open_verified

MAX_BYTES=12*1024*1024
MAX_LINE=512*1024
VALID_NAME=re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
def name(value, fallback="unknown"):
    return value if isinstance(value,str) and VALID_NAME.fullmatch(value) else fallback
def num(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None
def as_dict(v): return v if isinstance(v,dict) else {}
def parse_file(path):
    with (open_verified(path) if isinstance(path, Discovered) else open_regular(path)) as f:
        length=f.seek(0,2)
        truncated=length>MAX_BYTES
        if truncated:
            start=length-MAX_BYTES
            f.seek(start-1)
            previous=f.read(1)
            if previous!=b"\n":
                skipped = f.readline(MAX_BYTES)
                if not skipped.endswith(b"\n"):
                    yield {},True
                    return
        else: f.seek(0)
        data=f.read(MAX_BYTES)
    if truncated: yield {},True
    for line in data.splitlines():
        if len(line)>MAX_LINE:
            yield {},True
            continue
        try:
            row=json.loads(line)
            if isinstance(row,dict): yield row,truncated
        except (ValueError,RecursionError,UnicodeError): yield {},True
def target(tool, arguments):
    """Expose only safe filenames and executable families, never arguments or raw paths."""
    if isinstance(arguments, str):
        try: arguments=json.loads(arguments)
        except (ValueError,RecursionError): return None
    d=as_dict(arguments)
    if tool.lower() in ("read","write","edit","multiedit","read_file","write_file","apply_patch"):
        value=d.get("file_path") or d.get("path")
        if isinstance(value,str):
            base=value.replace(chr(92),"/").rsplit("/",1)[-1]
            hidden=("secret","credential","token","password","auth","private","key")
            if re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,80}\.(?:py|js|ts|tsx|jsx|html|css|md|rs|go|java|sh|toml|json|yaml|yml|txt)",base) and not any(x in base.lower() for x in hidden):
                return Path(base).suffix+" file"
    if tool.lower() in ("bash","exec_command","shell","terminal"):
        value=d.get("command") or d.get("cmd")
        if isinstance(value,list) and value: value=value[0]
        if isinstance(value,str):
            exe=value.strip().split(maxsplit=1)[0].rsplit("/",1)[-1] if value.strip() else ""
            if exe in {"git","python","python3","npm","node","cargo","make","pytest","ls","rg","cat","sed","bash","zsh","sh","go","rustc","uv","pnpm"}:
                return exe
    return None

def trace_item(tool, stamp, args):
    return {"tool":tool,"at":stamp if isinstance(stamp,str) and re.fullmatch(r"[0-9T:Z+.-]{1,40}",stamp) else None,
            "state":"called","target":target(tool,args)}

def claude(path, label):
    usage={}; tools={}; calls={}; last=None; partial=False
    for row,truncated in parse_file(path):
        partial|=truncated
        msg=as_dict(row.get("message"))
        if row.get("type")=="user":
            for item in msg.get("content",[]) if isinstance(msg.get("content"),list) else []:
                item=as_dict(item)
                key=item.get("tool_use_id")
                if isinstance(key,str) and item.get("type")=="tool_result" and key in calls:
                    calls[key]["state"]="failed" if item.get("is_error") else "returned"
            continue
        if row.get("type")!="assistant": continue
        m=msg.get("id")
        u=as_dict(msg.get("usage"))
        if isinstance(m,str):
            values={k:num(u.get(k)) for k in ("input_tokens","output_tokens","cache_read_input_tokens","cache_creation_input_tokens")}
            previous=usage.get(m,{})
            usage[m]={k: max(x for x in (v,previous.get(k)) if x is not None) if v is not None or previous.get(k) is not None else None for k,v in values.items()}
        for item in msg.get("content",[]) if isinstance(msg.get("content"),list) else []:
            item=as_dict(item)
            if item.get("type")=="tool_use":
                tool=name(item.get("name")); key=item.get("id")
                if isinstance(key,str):
                    tools[key]=tool
                    calls.setdefault(key,trace_item(tool,row.get("timestamp"),item.get("input")))
                last=tool
    def sum_field(k):
        vals=[x[k] for x in usage.values() if x.get(k) is not None]
        return sum(vals) if vals else None
    return {"provider":"claude","session":label,"input":sum_field("input_tokens"),
            "output":sum_field("output_tokens"),"cache_read":sum_field("cache_read_input_tokens"),
            "cache_write":sum_field("cache_creation_input_tokens"),
            "tools":dict(Counter(tools.values())),"last_tool":last,"trace":list(calls.values())[-30:],"partial":partial,
            "usage_complete":{k: bool(usage) and all(v.get(field) is not None for v in usage.values()) for k,field in (("input","input_tokens"),("output","output_tokens"),("cache_read","cache_read_input_tokens"),("cache_write","cache_creation_input_tokens"))},
            "basis":"Observed unique assistant messages; Claude input excludes cache buckets"}
def codex(path,label):
    total={}; tools={}; calls={}; last=None; partial=False
    for row,truncated in parse_file(path):
        partial|=truncated
        p=as_dict(row.get("payload"))
        if row.get("type")=="event_msg" and p.get("type")=="token_count":
            t=as_dict(as_dict(p.get("info")).get("total_token_usage"))
            if t: total=t
        elif row.get("type")=="response_item" and p.get("type") in ("function_call","custom_tool_call"):
            tool=name(p.get("name")); key=p.get("call_id") or p.get("id")
            if isinstance(key,str):
                tools[key]=tool
                calls.setdefault(key,trace_item(tool,row.get("timestamp"),p.get("arguments")))
            last=tool
        elif row.get("type")=="response_item" and p.get("type") in ("function_call_output","custom_tool_call_output"):
            key=p.get("call_id")
            if isinstance(key,str) and key in calls: calls[key]["state"]="returned"
    return {"provider":"codex","session":label,"input":num(total.get("input_tokens")),
            "output":num(total.get("output_tokens")),"cache_read":num(total.get("cached_input_tokens")),
            "cache_write":num(total.get("cache_write_input_tokens")),
            "tools":dict(Counter(tools.values())),"last_tool":last,"trace":list(calls.values())[-30:],"partial":partial,
            "basis":"Latest cumulative session snapshot; cached input is included in input"}
def hermes(path,label):
    p=Path(path).expanduser().resolve(strict=True)
    if not p.is_file(): raise ValueError("Source unavailable")
    db=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=0.5)
    try:
        cols={r[1] for r in db.execute("PRAGMA table_info(sessions)")}
        keys=["input_tokens","output_tokens","cache_read_tokens","cache_write_tokens","tool_call_count"]
        if not {"started_at","input_tokens","output_tokens"}.issubset(cols):
            raise ValueError("Unsupported Hermes schema")
        select=", ".join(k if k in cols else "NULL AS "+k for k in keys)
        rows=db.execute("SELECT "+select+" FROM sessions ORDER BY started_at DESC LIMIT 10").fetchall()
        return [{"provider":"hermes","session":f"{label} / recent {i+1}","input":num(r[0]),
                 "output":num(r[1]),"cache_read":num(r[2]),"cache_write":num(r[3]),
                 "tools":{"reported tool calls":num(r[4])} if num(r[4]) is not None else {},
                 "last_tool":None,"partial":False,"basis":"Read-only session totals; latest 10 sessions"}
                for i,r in enumerate(rows)]
    finally: db.close()
def collect(sources):
    results=[]
    for provider,paths in sources.items():
        for i,path in enumerate(paths[:12],1):
            label=f"Session {i}"
            try:
                rows=hermes(path,label) if provider=="hermes" else [{"claude":claude,"codex":codex}[provider](path,label)]
                results.extend(rows)
            except (OSError,ValueError,sqlite3.Error,RuntimeError,KeyError):
                results.append({"provider":provider,"session":label,"error":"Unavailable or unsupported source"})
    return results
