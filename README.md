# bronto — a CLI for the Bronto observability data platform

> [!NOTE]
> This is an inofficial experimantal implementation. It works as outlined below.

`bronto` is a small, friendly command-line client for [Bronto](https://docs.bronto.io).
It wraps the Bronto REST API (`https://api.eu.bronto.io` / `https://api.us.bronto.io`)
and gives you quick access to the endpoints you reach for most often:

- `bronto search run` — execute one-shot queries (event / aggregate / group-by)
- `bronto search tail` — follow a query like `tail -f`
- `bronto traces services|operations|aggregate|list|show|shape` — CLI-native trace explorer
  (aggregations, span lookup, and an ASCII-waterfall view of any `trace_id`)
- `bronto logs list` / `logs datasets` / `logs collections`
- `bronto top-keys` — discover field names on a dataset
- `bronto context` — get events around a specific log event
- `bronto usage` — ingestion / search usage
- `bronto monitors list|get|delete`
- `bronto keys list|create|delete`
- `bronto exports list|get|create|delete`
- `bronto ping`, `bronto config`

It reads your credentials from (in order): CLI flags, environment variables,
a `.env` file **in the current working directory** (no parent walking), and
finally `~/.config/bronto/config.toml`.

## Install

From the `CLI/` folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

That registers a `bronto` entry point on your `PATH`. Alternatively you can
install it globally with [`pipx`](https://pipx.pypa.io/):

```bash
pipx install -e .
```

Python 3.9+ is required.

## Configure

### API keys: ingestion vs. management

Bronto has two flavours of API keys:

- **Ingestion keys** (used by OpenTelemetry / Fluent-Bit / Vector etc. to *send*
  logs) — these can write, but **cannot** call read endpoints like `/logs`,
  `/search`, `/top-keys`, `/usage`. Hitting them returns `403 Forbidden`.
- **Management keys** (Admin / Standard / ReadOnly roles) — these can read
  and/or mutate resources via the REST API. Create one in the Bronto UI
  (Settings → API Keys). See the
  [API Keys docs](https://docs.bronto.io/api-reference/api-keys/overview).

This CLI needs a **management key**. To keep it separate from an ingestion key
that already lives in your project's `.env`, the CLI checks
`BRONTO_CLI_API_KEY` first, so you can leave `BRONTO_API_KEY` alone for your
otel collector / docker-compose stack.

### Precedence

The CLI resolves the API key in this order (first non-empty wins):

1. `--api-key` CLI flag
2. `BRONTO_CLI_API_KEY` environment variable *(preferred — avoids colliding
   with an ingestion `BRONTO_API_KEY` in your `.env`)*
3. `api_key` in `~/.config/bronto/config.toml`
4. `BRONTO_API_KEY` environment variable

### Examples

Ad-hoc — pass the management key directly:

```bash
bronto --api-key "<management-key>" logs list
```

Project-level — add a second line to your `.env`:

```bash
# ingestion key used by docker-compose / otel-collector
BRONTO_API_KEY=...ingestion-key...

# management key used by the CLI
BRONTO_CLI_API_KEY=...management-key...

BRONTO_API_BASE=https://api.eu.bronto.io   # optional, EU is the default
BRONTO_FROM_EXPR=log_id = 'your-dataset-uuid'  # optional default for searches
```

User-level — a TOML config at `~/.config/bronto/config.toml`:

```toml
[default]
api_key = "your-management-key-here"
base_url = "https://api.eu.bronto.io"
default_from_expr = "log_id = 'your-dataset-uuid'"
timeout = 60
```

Check what the CLI resolved with:

```bash
bronto config
bronto ping
```

### Troubleshooting 403 Forbidden

If you see `Bronto API error 403: Forbidden`, you're almost certainly using an
ingestion key. Create a management key in the UI and set it via
`BRONTO_CLI_API_KEY` (or `--api-key`).

## Usage highlights

### Search

```bash
# Simple 15-minute tail of a dataset (uses BRONTO_FROM_EXPR from your .env)
bronto search run

# Scope, select specific fields, raw output
bronto search run \
  --from-expr "log_id = '550e8400-e29b-41d4-a716-446655440000'" \
  --where "http.response.status_code='500'" \
  --select @time --select @raw --select http.url.path \
  --time-range "Last 1 hour" \
  --limit 50 \
  --output raw

# Aggregate: events per minute × severity
bronto search run \
  --select "count(*)" \
  --group-by "@status" \
  --slices 60 \
  --time-range "Last 1 hour"

# Just the cost estimate for a time range
bronto search run --time-range "Last 1 day" --explain-only

# Live tail — polls every 3 seconds, de-duplicates by sequence
bronto search tail --where "@status='error'" --window "Last 30 seconds"
```

### Logs / fields / context

```bash
bronto logs list
bronto top-keys --log-id 550e8400-e29b-41d4-a716-446655440000 --time-range "Last 1 hour"
bronto context --sequence 111721913 \
  --from 550e8400-e29b-41d4-a716-446655440000 \
  --timestamp 1711535140632 \
  --direction both --limit 20
```

### Traces (CLI-native trace view)

Bronto stores OpenTelemetry spans in the `.traces` logset (one dataset per
service). The CLI queries them through `/search` — no separate trace endpoint
required.

```bash
# Aggregate: spans + latency per service
bronto traces services --time-range "Last 15 minutes"

# Operation breakdown for one service
bronto traces operations --service cart --time-range "Last 15 minutes"

# Group by any span attribute — classic "endpoints" view
bronto traces aggregate --by http.target --time-range "Last 1 hour"
bronto traces aggregate --by http.method --by http.target --errors
bronto traces aggregate --by rpc.method --service product-catalog \
  --all-spans --kind server

# Find slow (or failing) spans
bronto traces list --service frontend --min-duration-ms 200 --limit 20
bronto traces list --errors --time-range "Last 1 hour"

# Waterfall: reconstruct a full trace across every service
bronto traces show <trace_id> --bar-width 60

# Aggregated waterfall: the "typical shape" of many traces merged into one
bronto traces shape --service cart --operation "POST /oteldemo.CartService/AddItem"
bronto traces shape --service product-catalog \
  --operation "oteldemo.ProductCatalogService/GetProduct" --sample 50
```

#### Aggregating by attribute (`traces aggregate`)

`traces aggregate --by <attr>` groups spans by one or more OTel attributes
(repeat `--by` for composite keys). By default only **root spans** (spans with
no parent) are counted, which matches questions like "top `http.route`s hitting
my system". Flags:

| flag | meaning |
|---|---|
| `--by <attr>` | group key; repeat to group by multiple (leading `$` optional) |
| `--root-only` / `--all-spans` | scope; default `--root-only` |
| `--service <name>` | filter by `$service.name` |
| `--kind <SERVER\|CLIENT\|INTERNAL\|…>` | filter by `$span.kind` |
| `--errors` | only error spans (drops the `errors` column since it's redundant) |
| `--where "…"` | extra raw clause, AND'd in |
| `--include-empty` | keep rows where the attribute is missing (shown as `<missing>`) |
| `--time-range`, `--limit`, `--output` | usual suspects |

Output columns: the grouping attribute(s), `spans`, `errors`, `err%`, `avg`,
`max`. Durations come from `$span.duration_nano` (formatted µs/ms/s).

**Note:** root spans often live on ingress/proxy services (e.g. `frontend-proxy`)
that don't carry app-level attributes like `http.route`. For "per-endpoint view
of one service" use the **entry-span** pattern instead:

```bash
bronto traces aggregate --by http.target --service frontend \
  --all-spans --kind server --time-range "Last 30 minutes"
```

This aggregates over every `SPAN_KIND_SERVER` span in the given service — i.e.
"incoming requests to this service, grouped by route" — which is usually the
actual APM-style endpoint view you want.

#### Aggregated waterfall (`traces shape`)

`traces shape` is like `traces show <trace_id>`, but across *many* matching
traces at once. It:

1. Finds up to `--sample N` traces whose **entry span** matches your filter
   (`--service`, `--operation`, `--where`, `--errors`, `--min-duration-ms`).
2. Fetches every span in those traces.
3. Re-roots each trace at the matched entry span so the waterfall shows the
   subtree *below* it (not the upstream callers).
4. Groups spans by their `(service, span.name)` path from the entry and
   aggregates offset + duration statistics across samples.
5. Renders one merged waterfall: `█` is the average position/duration,
   `▒` is the min/max spread across samples, `·` is before/after.

```text
span                     waterfall                                avg    @offset    n
cart/POST .../AddItem    ████████████▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒  9.82ms          —   10
  cart/HGET              ·▒▒████▒▒▒▒▒▒▒▒▒▒▒▒▒▒·············  3.05ms     2.20ms   10
  cart/HMSET             ·▒▒▒▒▒███▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒  2.41ms     5.46ms   10
  cart/EXPIRE            ·▒▒▒▒▒▒▒▒██▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒▒  1.51ms     7.99ms   10
```

The `n` column shows `k/N` when a span appears in only some sampled traces
(useful for spotting conditional code paths like cache hits). Flags:

| flag | meaning |
|---|---|
| `--service`, `--operation`, `--where`, `--errors`, `--min-duration-ms` | select matching entry span |
| `--entry` / `--any-span` | restrict entry match to `SPAN_KIND_SERVER` (default) |
| `--sample N` | how many traces to aggregate (default 30) |
| `--min-traces K` | hide nodes present in fewer than K sampled traces |
| `--bar-width`, `--time-range`, `--output` | usual |

Shape uses `show`'s approach but with aggregated statistics — effectively the
CLI equivalent of APM "latency breakdown" views.

The waterfall is rendered with ASCII bars, indented by parent/child
relationship, coloured red for error spans. Useful loop:

```bash
trace=$(bronto traces list --service frontend --min-duration-ms 200 \
        --limit 1 --output json \
      | jq -r '.result[0]."$span.trace_id"')
bronto traces show "$trace"
```

### Monitors, keys, usage, exports

```bash
bronto monitors list
bronto keys list
bronto usage --log-id 550e8400-e29b-41d4-a716-446655440000 --time-range "Last 7 days" --slices 7
bronto exports create --where "@status='error'" --time-range "Last 1 hour" --wait
```

## Output formats

All commands accept `--output {table,json,raw,ndjson}`:

- `table` — human-friendly rich tables (default)
- `json` — pretty JSON, suitable for tools like `jq`
- `raw` — for search results, prints only the `@raw` line per event
- `ndjson` — one JSON object per line (great for piping)

Piping automatically disables colors and rich formatting where appropriate.

## Error handling and exit codes

| Exit code | Meaning                                     |
| --------- | ------------------------------------------- |
| `0`       | success                                     |
| `1`       | API returned a non-2xx response             |
| `2`       | configuration / invalid flags               |

Use `-V` / `--version` to print the CLI version.
