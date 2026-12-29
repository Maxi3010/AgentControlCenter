# Agent Control Center

[Deutsch](README.de.md)

A local-first engineering observability dashboard for a human-orchestrated multi-agent workflow. Built as an AI-assisted portfolio project with an original interface and independently implemented telemetry adapters, inspired by [CCAM](https://github.com/hoangsonww/Claude-Code-Agent-Monitor).

## Why

One place to see explicit task handoffs between Dot (orchestrator), Claude Code (builder), Codex (independent reviewer), and optional Hermes agents. The dashboard separates reported workflow status from observed provider logs; it does not pretend to trace private cloud-agent internals.

## Run locally (Linux / WSL, Python 3.11+)

```bash
python3 agent-control-center.py serve --port 8766
```

Open the access URL printed in your terminal (the fragment holds a per-run local access token). No API credentials, additional model subscription or third-party web service is needed to display data.

### Opt-in telemetry

```bash
python3 agent-control-center.py serve --port 8766 \
  --claude-log /path/to/selected-claude-session.jsonl \
  --codex-log /path/to/selected-codex-rollout.jsonl \
  --hermes-db /path/to/selected-hermes-state.db
```

Only selected local sources are read; nothing is imported or uploaded. Claude usage is deduplicated by assistant message ID, Codex uses the latest cumulative token snapshot, and Hermes reads recent session totals via a read-only SQLite connection. Cache buckets and input/output are shown separately because providers differ. Log tails are bounded; absence of data is shown as unknown. Tool names/counts and redacted file types or executable families are shown, not prompts, raw arguments, actual file names or command output. Hermes is optional and is not installed by this project.

### Usage and optional USD estimates

The dashboard separates raw reported session usage from comparable buckets. Claude input excludes its read/write cache buckets; Codex includes cached input, so normal input is input minus cached input. Codex does not count cache writes separately, and if a positive write count is reported an estimate is unavailable. Hermes input/cache overlap is not established, so no comparable input total or cost estimate is displayed for Hermes. Missing fields are unknown, not zero. Provider summaries cover only selected rows, not account history; selecting overlapping session exports can inflate totals. Partial log windows are flagged and estimated costs are withheld. No historical time chart is inferred from cumulative snapshots.

Optional rates must be explicitly provided in a local JSON file (USD per million tokens). Example fictional rates, not actual provider prices:

```json
{"claude":{"input_uncached":2,"cache_read":0.2,"cache_write":3,"output":10},
 "codex":{"input_uncached":2,"cache_read":0.2,"output":10}}
```

```bash
python3 agent-control-center.py serve --rates /path/to/local-rates.json
```

No rates are configured by default. Every applicable rate for a configured provider is required; any missing token bucket or uncertain overlap suppresses estimates. Provider estimates are only shown when every selected row has a valid estimate. These are hypothetical API list-rate equivalents for observed usage, **not actual charges, subscription cost, quota, or model-specific billing**. A provider-level rate is only meaningful for sessions to which it applies; mixed models may require separate runs. No network request or API is used to calculate estimates.

### Record or run

```bash
python3 agent-control-center.py record --role dot --task "Prepare review" --status queued --branch feature/example
python3 agent-control-center.py run --role codex --task "Review" --branch feature/example -- codex exec --sandbox read-only "Review current changes"
```

Run only commands you authorize. The wrapper records start, exit status and completion, not output or argv. It does not launch agents automatically. Tokens are reported usage, not subscription quota or actual charges.

## Test

```bash
python3 -m unittest -v
```

## Boundaries

Loopback-only read-only HTTP UI with Host validation and a per-run access token; local event state defaults to `~/.local/state/agent-control-center/events.jsonl`. No raw session exports or secrets belong in Git. Synthetic test fixtures only. Do not expose the HTTP listener via a public tunnel. Dot's cloud internals are not exposed; use explicit workflow events instead. Current adapters target selected JSONL / SQLite formats and may need updates when providers change formats.

## References

- [Claude Code session storage](https://code.claude.com/docs/en/how-claude-code-works)
- [OpenAI Codex](https://github.com/openai/codex)
- [Nous Research Hermes Agent](https://github.com/NousResearch/hermes-agent)
- [CCAM](https://github.com/hoangsonww/Claude-Code-Agent-Monitor), interface inspiration only.

### Automatic workspace discovery (opt-in)

Use `serve --discover-workspace /path/to/workspace` to discover recent Claude and Codex session logs with exactly matching cwd metadata. Optional `--claude-root` and `--codex-root` override the default local roots. Explicit log flags remain available and deduplicated. Scans are capped at 3,000 entries, 1,000 candidate files, 10 levels, 64 KiB / 16 header records, five recent sessions per provider, and refreshed at most every 10 seconds. Only regular files without symlinks are read; metadata is checked again on open. No prompts, raw paths or session data are uploaded.

Within the bounded scan, recent entries are preferred. The authenticated API exposes a per-provider partial flag if a traversal budget is exhausted; results are not exhaustive on very large trees.
