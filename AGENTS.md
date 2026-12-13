# AGENTS.md

## Project

`agent-obs` — Python 3.11+ async observability SDK for LLM agents. Instruments agent loops, LLM calls, and tool calls with traces, cost tracking, PII guardrails, and content sampling.

## Commands

```bash
# Install (editable)
pip install -e ".[dev]"

# Fast full suite (~90s, 1344 tests) — the default verification run
python -m pytest --ignore=tests/ha --ignore=tests/load -q --tb=short 2>&1

# Single test file / class / method
python -m pytest tests/test_span.py -q
python -m pytest tests/test_guardrail_engine.py::TestScenarioBlock -q
python -m pytest tests/test_guardrail_engine.py::TestScenarioBlock::test_injection_blocked -q

# Chaos tests (tests/ha): 30 tests, bring up docker-compose.ha.yml and
# time.sleep(60..120) per fixture — never run without the HA stack.
python -m pytest tests/ha/

# Load / performance tests (tests/load): slow p99 overhead tests
python -m pytest tests/load/

# Start/stop infra stack (PowerShell)
./scripts/start-all.ps1
./scripts/stop-all.ps1
```

**Do not run bare `pytest`:** `testpaths = ["tests"]` collects `tests/ha`
(Docker chaos + minute-long sleeps) and `tests/load`. Collection alone takes
~25–30s (torch/spacy imports) — that is normal, not a hang. In PowerShell
always append `2>&1` or stderr output is lost. `pytest-timeout` is **not
installed** — `--timeout=N` fails with "unrecognized arguments".

## Test conventions

- Framework: pytest + pytest-asyncio. `asyncio_mode = "auto"` in `pyproject.toml` means async tests run without `@pytest.mark.asyncio` — but many existing tests still have it. Either works.
- Tests mock heavy ML components (Presidio, DeBERTa) via `unittest.mock.MagicMock`. Do not import real models in unit tests.
- Tests that read the wall clock (day/night sampling modes) must pin time via `detect_mode(now=...)` or mock `detect_mode` — see `test_eval_adaptive_sampler.py`.
- Tests patching names that `scripts/cron/scheduler.py` binds via `from ... import ...` must patch `scripts.cron.scheduler.<name>`, not the source module.
- `tests/fixtures/ca.pem` is a self-signed CA for TLS tests.

## New test suites

- `tests/test_langfuse_event_mapping.py`: Unit tests for PP10 Langfuse event mapping functionality
- `tests/test_trace_viewer.py`: TestClient tests for trace viewer UI (requires ClickHouse mocking for full functionality)
- `tests/e2e/test_trace_viewer_e2e.py`: Playwright e2e tests for trace viewer (requires `playwright install chromium` once)
- `tests/test_compressed_expand_api.py`: Unit tests for PP19 compressed node expand API with RBAC/MFA support
- `tests/test_slo_dashboard.py`: PP28 config tests for the Grafana SLO dashboard (`infra/grafana/dashboards/slo.json`) — syncs gauge thresholds/windows with `SLO_CATALOG`
- `tests/test_canary_deploy.py`: PP29 tests — SLO canary gate exit codes, per-version SLI counts, `canary_rollback` audit rows, Slack/Telegram rollback notifications, and the `canary.yml` workflow shape
- `tests/test_rbac_roles.py`: PP30 role model tests — 6 canonical roles in `agent_obs/rbac/roles.py`, no-overlap (identical permission sets), `RBAC.check()` fail-closed behaviour, `AGENT_OBS_RBAC_ROLES` env parsing, `PostgresRoleStore` with mocked asyncpg
- `tests/test_policy_engine.py`: PP31 OPA policy engine — cross-tenant deny, MFA gating for `pii:recover`, Redis 60s decision cache (sha256 key), fail-closed OPA errors; includes `TestRegoPolicy` which runs `opa eval` against `infra/rbac/policies/observability.rego` and skips when the opa binary is not installed
- `tests/test_hot_store_failover.py`: PP35 SDK failover unit tests — `CLICKHOUSE_HOSTS` parsing, failover on NetworkError with sticky active replica + 30s cooldown, all-replicas-down raise, ServerException never fails over, injected-client compatibility
- `tests/test_proxy_server.py`: PP40 LLMProxyServer — non-streaming/streaming (SSE) proxying, `llm.proxy.call` span per request, X-OryaObs-* header propagation, 504/502/500 error mapping, log_bodies policy, real-socket uvicorn lifecycle (`_UpstreamStub` stdlib server; respx-passthrough is broken — do not use `respx.mock(assert_all_mocked=False)` for inbound socket traffic)
- `tests/ha/test_pp35_clickhouse_replication.py`: PP35 integration — Keeper quorum survives one node loss, ReplicatedMergeTree DDL on all 4 nodes, SDK writes continue after `stop clickhouse1` (<10s) and resync after restart; requires the HA stack (Docker), auto-skips without it
- `tests/test_circuit_breaker.py`: PP38 `CircuitBreaker` state machine — closed→open at threshold, recovery-window gate, half-open single-flight probe, env thresholds (`AGENT_OBS_CB_*`), gauge 0/1/2 encoding, registry singleton/reset, thread-safety smoke
- `tests/test_health_checks.py`: PP38 `HealthChecker` — all 6 probes with mocked httpx/HotStore/asyncpg/redis/boto3 (vault 200/429 healthy, 501/503 not), unconfigured deps skipped by `targets()`, `dependency_health` gauges after `check_all`, one `run_forever` cycle
- `tests/test_pp38_degradation.py`: PP38 graceful degradation per dependency — open breaker skips driver/HTTP entirely (HotStore/Vault/Langfuse/PG writer/Redis fallback), guardrail masking survives a vault outage, compliance buffer preserved on PG outage, `DependencyUnhealthy` alert + Alertmanager `component=ha` route shape
- `tests/test_proxy_config.py`: PP39 proxy mode config — `ProxyConfig` env load for on/off/auto, §0.4 compat table (Mode A/B, `off`+shared=on raises `ConfigError`), default auto failover probe off PP38 breaker registry, SDK wiring (`_proxy` only constructed when enabled, `start()`/`shutdown()` propagate, ImportError from missing PP40 `server.py` degrades to warning)
- `tests/test_obs_pipeline.py`: PP41 `ObsPipeline` span enrichment — `Timing` (ttft/latency, non-streaming `ttft_ms=0`), SSE parsing (`parse_sse_chunk`/`iter_sse_json`, events split across chunks), request/response attribute extraction (model/temperature/messages/finish_reason), streaming usage aggregation from the final chunk, cost via `compute_cost` with injected price book (unknown model / `price_book=None` → tokens without cost), content-sampling (rate 0/100, `log_bodies=false`, truncation)
- `tests/test_cost_attribution.py`: PP42 tenant-aware cost attribution — `attribution_from_headers` defaults (`default`/`unknown`/`anonymous`), span `cost.attribution.*` + `context.tenant_id` stamping, `CostAttributionTracker.record/spend_today/flush_once` (in-memory + mocked CH recompute + warm upsert + gauge + `CostAttributionAuditEvent`), `BudgetEnforcer` 80%/100% bands with env + `tenant_config` override, proxy 429/403 budget gate end-to-end (respx stub, blocked span exported, `TENANT_BUDGET_USD_DEFAULT<=0` disables)
- `tests/conftest.py`: autouse fixture resetting the process-wide circuit-breaker registry around every test (prevents shared-breaker failure counts leaking across tests)
- `tests/test_version_consistency.py`: guards `agent_obs.__version__ == pyproject.toml [project].version` (the release workflow in `.github/workflows/release.yml` fails when the two drift, which would tag a version the package does not report)

## Lint / typecheck

```bash
python -m ruff check agent_obs tests   # baseline: ~830 errors, ~565 autofixable
python -m mypy agent_obs               # baseline: ~116 errors
```

The baseline is dirty by design — fix only findings in files you touched; do
not mass-refactor. There is no ruff/mypy config; both run with defaults.

## Architecture — key invariants

- **SDK is the only in-process component.** Exporters ship spans out-of-process. Observability must never block business logic.
- **Fire-and-forget export.** `asyncio.Queue(maxsize=100_000)` ring buffer between instrumentation and exporters. Full buffer = drop span + increment `dropped_spans_total`. Never block.
- **PII masking happens in-process before export.** `_apply_guardrail()` runs in `_enqueue()`, not in the collector. Plaintext PII must never leave the process boundary (architectural anti-pattern §8.3).
- **Guardrail is fail-closed for masking, fail-open for classification.** If PII masking fails, text is replaced with `[REDACTED:guardrail_unavailable]`. If injection classifier is unavailable, it returns `benign` (score 0.0).
- **Content sampling is deterministic by `trace_id`.** All spans sharing a trace agree on whether to store full text or just sha256 + char count. Rate controlled by `AGENT_OBS_CONTENT_RATE` (default 10%).
- **Guardrail verdicts are cached on spans** (`span.guardrail_verdicts`) so pre-call hooks and `_enqueue` don't re-detect the same text. The `guardrail_verdicts` dict is excluded from `to_dict()` serialization.
- **`agent.reasoning` spans are aggregated in-process (PP09).** `_enqueue` routes them through `SpanAggregator` (buffer 50 spans / 1s window) instead of the ring buffer; flushed aggregates re-enter normal export. Aggregation is enabled by default (`AGENT_OBS_AGGREGATION_ENABLED=true`).
- **Compliance catalog is a free side-product of masking (PC33).** `GuardrailEngine.check_input()` calls `ComplianceCatalog.record()` (sync dict increment, no I/O) for every `redacted_fields` entry. Persistence is a background `asyncio` task batching UPSERTs to Postgres `compliance_catalog` once per minute (`flush_interval`). On flush failure the buffer is kept and retried; `asyncpg` stays optional via `AGENT_OBS_COMPLIANCE_PG` (NullCatalogWriter fallback). `tool_name` for catalog rows comes from `SpanContext.tool_name`, set only in `tool_call`.

## Span types (6 in MVP after PP40)

| Type | Value |
|---|---|
| Root loop | `agent.loop` |
| LLM call | `llm.call` |
| LLM proxy call | `llm.proxy.call` (PP40: emitted by `LLMProxyServer` for every proxied request) |
| Tool call | `tool.call` |
| Reasoning micro-span | `agent.reasoning` (PP09: routed through SpanAggregator when aggregation is enabled) |
| Compressed reasoning | `agent.reasoning.compressed` (PP17: tree compression summary nodes, tree-only, never exported) |

Level-2 types (`tool.input`, `llm.output`, etc.) are placeholders — do not use.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `AGENT_OBS_ENABLED` | `true` | Master on/off. When false, decorators are no-op. |
| `AGENT_OBS_CONTENT_RATE` | `10` | Percent of traces keeping full prompt/response text. |
| `AGENT_OBS_GUARDRAIL_ENABLED` | `true` | Enable guardrail when engine is supplied. |
| `AGENT_OBS_PII_DETECTORS` | `email,phone,inn,passport,payment` | Comma-separated PII detector types. |
| `AGENT_OBS_PII_ML_ENABLED` | `false` | Enable ML-based PII detection. Currently uses MockAnalyzer (keyword stub) for ФИО/addresses/medical conditions. Real Presidio integration deferred. |
| `AGENT_OBS_INJECTION_MODEL` | `deepset/deberta-v3-base-prompt-injection` | HuggingFace model for injection classification. |
| `AGENT_OBS_FAIL_ON_CONFIG` | `1` | 1 = fail fast on missing Langfuse config; 0 = degrade to stdout exporter. |
| `TAIL_SAMPLER_COST_THRESHOLD` | `0.05` | USD threshold for keeping traces 100%. |
| `TAIL_SAMPLER_NORMAL_RATE` | `10` | Percent of normal traces kept by tail sampler. |
| `AGENT_OBS_COMPLIANCE_PG` | `auto` | Compliance catalog Postgres writer: `on`/`off`/`auto`. `auto` = Postgres only if asyncpg importable **and** `COMPLIANCE_PG_DSN` set, else in-memory no-op. |
| `COMPLIANCE_PG_DSN` | — | DSN for compliance catalog Postgres writes. Default when `AGENT_OBS_COMPLIANCE_PG=on`: warm-tier DSN (`postgresql://warm:warm@localhost:5433/warm_store`). |
| `AGENT_OBS_AGGREGATION_AUDIT` | `false` | Enable writing span aggregation flush audit events to ClickHouse audit_events_hot table (PP11). Best-effort: never blocks business logic. |
| `AGENT_OBS_AGGREGATION_ENABLED` | `true` | Route `agent.reasoning` spans through SpanAggregator (PP09). Priority: config > env > default. |
| `AGENT_OBS_AGGREGATION_MAX_COUNT` | `50` | Micro-spans buffered before an aggregate flush. |
| `AGENT_OBS_AGGREGATION_WINDOW_SECONDS` | `1.0` | Max age of buffered micro-spans before flush. |
| `AGENT_OBS_COMPLIANCE_TIER` | `dual` | `dual`/`warm_only`/`hot_only` — which catalog tiers `build_compliance_catalog()` wires (PC34). |
| `AGENT_OBS_INJECTION_THRESHOLD_LOW` / `_HIGH` | `0.5` / `0.85` | Injection classifier verdict bands: below low = benign, at-or-above high = block. |
| `AGENT_OBS_LOG_LEVEL` | `INFO` | Root logging level for SDK and cron scheduler. |
| `AGENT_OBS_SLO_REFRESH_SECONDS` | `300` | PP25: SLO refresher cadence — how often `slo_actual_sli`/`slo_burn_rate` gauges are recomputed from ClickHouse. |
| `AGENT_OBS_ERROR_BUDGET_SOFT_THRESHOLD` | `0.2` | PP27: remaining error-budget ratio below which soft actions fire (sampler → 5%, eval budget × 0.5). Hard threshold is fixed at 0. |
| `AGENT_OBS_DEPLOY_VERSION` | `""` | PP29: deploy version stamped by `_enqueue` as the `agent_version` span attribute (falls back to the span context's `agent_version`). `canary_check.py` scopes SLI counts by it. |
| `AGENT_OBS_CANARY_WINDOW` | `30m` | PP29: observation window spec `canary_check.py` measures burn rate over (workflow passes `--window <observation_minutes>m`). |
| `AGENT_OBS_CANARY_BURN_THRESHOLD` | — (per-SLO) | PP29: single burn-rate threshold for every SLO. Default = the SLO's fast-pair alert threshold from `SLO_CATALOG` (14.4 availability/latency, 6.0 quality/cost). |
| `AGENT_OBS_CANARY_FAIL_OPEN` | `false` | PP29: `1` = allow the ramp when the gate is undeterminable (no telemetry / ClickHouse down). Default fail-closed → rollback. |
| `CANARY_RAMP_CMD` / `CANARY_ROLLBACK_CMD` / `CANARY_DEPLOY_CMD` | — | PP29: pluggable shell commands executed by `scripts/canary.py` and `.github/workflows/canary.yml` (repo ships no deploy tooling). `CANARY_CMD_TIMEOUT` = 600s. |
| `SLACK_WEBHOOK_URL` | — | Rollback (PP29) + drift (PC27) + Alertmanager notifications. Empty = notifications skipped, never fail. |
| `AGENT_OBS_TELEGRAM_BOT_TOKEN` / `AGENT_OBS_TELEGRAM_CHAT_ID` | — | PP29: optional Telegram channel for rollback notifications. Both must be set, otherwise skipped silently. |
| `AGENT_OBS_USER_HASH_SALT` | `""` | Salt for user hashing (empty = no salt). |
| `AGENT_OBS_TLS_CA` / `_CERT` / `_KEY` | — | mTLS material for exporters (PP02). |
| `AGENT_OBS_EVAL_ADAPTIVE_SAMPLER` | `false` | Enable adaptive eval sampler in LLM judge when a judge is supplied. PP14. |
| `TREE_COMPRESSION_THRESHOLD` | `20` | PP17: Max subtree size before compression to summary node (tree compression). |
| `TREE_EMBEDDED_SIZE` | `10` | PP20: Max leaf-children embedded into parent events (matreshka). |
| `AGENT_OBS_TREE_SUMMARY_ENABLED` | `true` | Enable async LLM summary generation for compressed nodes (PP18). |
| `AGENT_OBS_TREE_SUMMARY_CACHE_TTL` | `604800` | Redis TTL for tree summary cache in seconds (PP18). |
| `AGENT_OBS_EVAL_INCIDENT_RATE_LIMIT` | `100` | Max incident eval jobs per minute (Redis-based rate limiter). PP14. |
| `AGENT_OBS_RBAC_ROLES` | — | PP19: User→role mapping for compressed expand API (e.g., "alice:admin,bob:developer"). Unknown users fail-closed. |
| `X-OryaObs-User` | — | PP19: HTTP header with user login for RBAC in compressed expand API. |
| `X-OryaObs-MFA` | — | PP19: HTTP header with MFA token for PII field requests in compressed expand API. |
| `AGENT_OBS_TENANT_ID` | — | PP32: Optional tenant ID for multi-tenant deployments. When set, all traces are stamped with this tenant_id and access is restricted to same tenant only. Required for tenant isolation features. |
| `AGENT_OBS_OPA_URL` | `http://localhost:8181` | PP31: OPA server base URL for `PolicyEngine` decisions (`POST <url>/v1/data/observability/rbac/allow`). In-network: `http://opa:8181`. |
| `AGENT_OBS_POLICY_CACHE_URL` | — (empty = cache off) | PP31: Redis URL for the 60s policy decision cache. Best-effort: Redis down skips the cache, never blocks a decision. |
| `AGENT_OBS_POLICY_CACHE_TTL` | `60` | PP31: Policy decision cache TTL in seconds. |
| `DRILL_DOWN_RATE_LIMIT` | `10` | PP21: Max drill-down requests per minute per user. |
| `DRILL_DOWN_CACHE_TTL` | `600` | PP21: Redis cache TTL in seconds for drill-down results. |
| `ATHENA_ENABLED` | `false` | PP22: Wire AthenaClient into DrillDownService cold-tier hook (`get_drill_down_service`). Off = PP21 direct-Parquet fallback. |
| `ATHENA_DATABASE` | `observability` | PP22: Glue database for the `cold_traces` external table. |
| `ATHENA_OUTPUT_LOCATION` | `s3://cold-traces/athena-results/` | PP22: S3 prefix for Athena query result dumps. |
| `ATHENA_QUERY_TIMEOUT` | `60` | PP22: Max seconds per Athena query before `stop_query_execution`. |
| `ATHENA_MAX_SCAN_BYTES` | `1073741824` | PP22: Cost guard — stop query + raise `AthenaCostGuardError` above 1 GiB scanned. |
| `ATHENA_POLL_INTERVAL` | `0.5` | PP22: Seconds between `get_query_execution` polls. |
| `VAULT_TENANTS` | `tenant_a,tenant_b` | PP33: Comma-separated list of tenant IDs for per-tenant policy and key creation. |
| `VAULT_JWT` | — | PP33: Optional JWT token for SDK authentication instead of static token. |
| `VAULT_JWT_OIDC_DISCOVERY_URL` | — | PP33: OIDC discovery URL for JWT authentication (required to enable JWT auth). |
| `VAULT_JWT_OIDC_ISSUER` | — | PP33: Optional OIDC issuer claim (defaults to discovery URL hostname). |
| `VAULT_JWT_OIDC_AUDIENCE` | — | PP33: Optional OIDC audience claim (defaults to "vault"). |
| `VAULT_JWT_USER_CLAIM` | `sub` | PP33: User claim field in JWT token (e.g., "sub", "email"). |
| `AGENT_OBS_VAULT_TRANSIT_ENABLED` | `1` | PP33: Enable transit encryption for per-tenant PII originals (default: enabled when tenant present). |
| `CLICKHOUSE_HOSTS` | — (single-host fallback) | PP35: Comma-separated replica list for `HotStore` failover (`host[:port]` specs, e.g. `clickhouse1:9000,clickhouse2:9000`). Connection-level errors move the client to the next replica (30s cooldown per dead replica); query errors never fail over. Unset = pre-PP35 single host from `CLICKHOUSE_HOST`/`CLICKHOUSE_PORT`. |
| `VAULT_ADDRS` | — (single-host fallback) | PP37: Comma-separated Vault address list for `VaultClient` failover (full URLs, e.g. `https://vault-1:8200,https://vault-2:8200,https://vault-3:8200`). Connection-level errors move the client to the next address (30s cooldown per dead address); server-side errors (`InvalidRequest`/`Forbidden`/`InternalServerError`) never fail over. Unset = `VAULT_ADDR` or the `addr` argument. |
| `VAULT_CLIENT_CERT` / `VAULT_CLIENT_KEY` | — | PP37: mTLS client certificate + key for `VaultClient` (both must be set). Point to `infra/ha/certs/vault/vault.pem` and `vault-key.pem` for the HA stack. |
| `VAULT_TLS_CA` / `VAULT_CACERT` | — | PP37: CA bundle for `VaultClient` TLS verification (`VAULT_TLS_CA` wins). Point to `infra/ha/certs/internal-ca/ca.pem`. |
| `AGENT_OBS_HEALTH_PROBES_ENABLED` | `false` | PP38: opt-in background health probes. When `true` (and the SDK has a running event loop), `ObservabilitySDK` starts `HealthChecker.run_forever()` which probes only *configured* dependencies and publishes `agent_obs_dependency_health` (feeds the `DependencyUnhealthy` alert). |
| `AGENT_OBS_HEALTH_PROBE_INTERVAL` | `30` | PP38: health-probe cadence in seconds. |
| `AGENT_OBS_HEALTH_PROBE_TIMEOUT` | `5` | PP38: per-probe timeout in seconds. |
| `AGENT_OBS_CB_FAILURE_THRESHOLD` | `5` | PP38: consecutive operation failures before a dependency's circuit breaker opens (all 6 breakers share the setting). |
| `AGENT_OBS_CB_RECOVERY_SECONDS` | `60` | PP38: seconds an open breaker waits before admitting a single half-open probe request. |
| `AGENT_OBS_PROXY_MODE` | `off` | PP39: `off` (in-process SDK) / `on` (Mode A: proxy LLM traffic) / `auto` (proxy only when an SDK dependency's circuit breaker is open — failover). Invalid with `SHARED_PROXY_ENABLED=on` when `off` → `ConfigError` at SDK construction. |
| `AGENT_OBS_PROXY_HOST` | `127.0.0.1` | PP39: proxy listen host. |
| `AGENT_OBS_PROXY_PORT` | `8765` | PP39: proxy listen port. |
| `AGENT_OBS_PROXY_UPSTREAM_PROVIDER` | `openai` | PP39: upstream provider — `openai` / `anthropic` / `azure_openai` / `custom`. Anything else fails fast. |
| `AGENT_OBS_PROXY_UPSTREAM_BASE_URL` | `https://api.openai.com/v1` | PP39: upstream base URL the proxy forwards to. |
| `AGENT_OBS_PROXY_UPSTREAM_API_KEY_ENV` | `OPENAI_API_KEY` | PP39: name of the env var holding the real upstream key. The proxy injects it; the agent passes `api_key="dummy"`. Missing/empty when the proxy resolves to enabled → `ConfigError`. |
| `AGENT_OBS_PROXY_REQUEST_TIMEOUT_SECONDS` | `120` | PP39: per-request upstream timeout. |
| `AGENT_OBS_PROXY_UPSTREAM_TIMEOUT_SECONDS` | `5` | PP43: per-attempt timeout for non-streaming upstream calls (fallback to cache or 503). |
| `AGENT_OBS_PROXY_STREAM_TIMEOUT_SECONDS` | `10` | PP43: timeout for streaming response headers phase (fallback to cache or 503). |
| `AGENT_OBS_PROXY_STREAMING_ENABLED` | `true` | PP39: forward SSE streaming responses (PP40 uses it). |
| `AGENT_OBS_PROXY_LOG_BODIES` | `true` | PP39: capture request/response bodies into the span (subject to content-sampling). |
| `AGENT_OBS_PROXY_LOG_BODIES_MAX_BYTES` | `100000` | PP39: cap on body bytes stored per span. |
| `AGENT_OBS_PROXY_CACHE_ENABLED` | `false` | PP43: enable exact-match response cache for upstream failover (preview, PP54 extends to semantic). |
| `AGENT_OBS_PROXY_CACHE_TTL_SECONDS` | `300` | PP43: TTL for cached responses in seconds. |
| `AGENT_OBS_PRICE_BOOK_PATH` | `price_book.yaml` | PP41: price book `ObsPipeline` lazily loads for proxy-span cost enrichment. Missing/invalid file → warning + tokens without cost (never blocks). |
| `TENANT_BUDGET_USD_DEFAULT` | `10.0` | PP42: per-tenant daily LLM budget (USD) enforced by the proxy. ≥80% → 429 "budget approaching", ≥100% → 403 "budget exhausted". Per-tenant override in warm Postgres `tenant_config.budget_usd_per_day`. `<=0` disables enforcement. |
| `AGENT_OBS_COST_FLUSH_INTERVAL` | `60` | PP42: seconds between cost-attribution flush cycles (ClickHouse recompute → warm `tenant_cost_daily` upsert → `cost_per_tenant_usd` gauge → audit `cost_attribution`). |
| `SHARED_PROXY_ENABLED` | `false` | PP39/PP44: Mode B — shared obs+security proxy. Requires `AGENT_OBS_PROXY_MODE=on`; with `off` it is an invalid combination and fails fast. |

Full list: grep `AGENT_OBS_` under `agent_obs/` and `scripts/`. The
`AGENT_OBS_CRON_*` family (~30 vars: retention days, specs, batch sizes,
dry-run) lives in `scripts/cron/` and `infra/.env.example` — not listed here.

## Code style

- No linter/formatter config exists in `pyproject.toml` beyond `[tool.pytest.ini_options]` — see "Lint / typecheck" above for the commands and dirty baseline.
- Existing code uses `from __future__ import annotations` in most modules.
- Prefer async-first. Guardrail engine methods are `async def` even though current work is CPU-bound (future-proofing for real Vault HTTP calls).
- `PIIMatch` is defined in two places: `pii_detector.py` and `pii_types.py`. The canonical import is `from agent_obs.guardrail.pii_types import PIIMatch`.

## Infrastructure

Docker Compose stack in `infra/` provides: Langfuse v3, OTel Collector, Prometheus, Vault, ClickHouse, Redis, MinIO, Postgres. The stack does **not** expose Postgres/Redis/ClickHouse on host ports (they conflict with local installs). Connect to Langfuse on `:3000` and OTel on `:4317`/`:4318`.

Langfuse v3 requires `CLICKHOUSE_URL`, `ENCRYPTION_KEY`, `NEXTAUTH_SECRET`, and `LANGFUSE_SALT` in `infra/.env`. Copy from `.env.example` and set real values before first boot.

## Test suites

- `tests/test_proxy_failover.py` — PP43 proxy upstream failover with timeout retry circuit breaker and cache fallback. Tests resilient forward, circuit breaker state transitions, retry policy for 429/5xx, semantic cache fallback, and audit events.

## Gotchas

- **PP39/PP40: the LLM proxy.** `ObservabilitySDK.__init__` does `from agent_obs.proxy.server import LLMProxyServer` inside a `try/except ImportError` — fastapi/uvicorn live in the optional `api` extra, so a missing extra degrades to `sdk._proxy is None` (warning, never a crash). The constructor does **not** bind the port; only `await sdk.start()` / `async with sdk:` starts uvicorn (`observability.py:start`). `shutdown()` stops the proxy first. The stub contract in `tests/test_proxy_config.py` (`LLMProxyServer(config, sdk=None)` with `start()`/`stop()`) is superseded by the real module — inject a stub via `sys.modules` only if you need to avoid binding a port.
- **PP43: proxy timeout behavior changed.** Upstream timeout now returns 503 (was 504 before PP43) with `{"error":"upstream_timeout","retry_after":30}` and `Retry-After: 30` header. The `_forward_with_retry` wrapper handles timeout logic internally; the outer `httpx.TimeoutException` catch remains as a safety net. Circuit breaker `allow_request()` both transitions AND admits — call it once per request attempt, not before. `_sleep` is injectable for tests to avoid real delays.
- **PP43: proxy failover with cache.** When upstream is unavailable, the proxy falls back to cache (if enabled) or returns 503. The cache uses exact-match on input text with TTL. Circuit breaker opens after 5 consecutive failures and recovers after 60s. 429 errors are not retried in current implementation; 5xx errors are retried once.
- **PP41: streaming usage lives in the final SSE chunk.** OpenAI reports `usage` only when `stream_options.include_usage=true` (PP40 injects it). The streaming handler keeps raw usage/finish-reason chunks past `log_bodies_max_bytes` (`_MAX_USAGE_CHUNK_BYTES` in `server.py`) so `ObsPipeline` can always parse them — do not "simplify" that retention away. Enrichment goes through `LLMProxyServer._enrich_span`, which swallows every exception: an enrichment bug must never turn a successful proxied call into a 500.
- **PP42: cost attribution is hybrid — memory decides budgets, ClickHouse wins rollups.** `CostAttributionTracker.record()` (sync, from `ObsPipeline.enrich_span`) feeds the in-memory spend that `BudgetEnforcer.check()` reads synchronously at request time; the flush cycle re-asks ClickHouse for `sum(cost_usd)` and takes `max(memory, ch)` per `(tenant, agent, day)` before upserting warm `tenant_cost_daily`. `flush_once` writes audit only on *changed* rows (not every tick). Budget gate defaults are `default`/`unknown`/`anonymous` (from `attribution_from_headers`) — `extract_headers` in `server.py` still returns `""` for the raw span context, so `test_defaults_when_headers_missing` sees `context.tenant_id == "default"` only after enrichment. `TENANT_BUDGET_USD_DEFAULT<=0` disables enforcement per tenant.
- `_atexit_handler` is defined twice in `agent_obs/observability.py` (lines 1635 and 1649) — the second silently overwrites the first.
- `SamplerRateChangeAuditEvent.to_clickhouse_row` had a pre-existing bug (fixed in PP27): it built a merged `resource` dict with the rate numbers but serialized the unmerged `self.resource`, so the numbers never reached ClickHouse. If you see rate-related audit rows without `prev_rate`/`new_rate`, you are on a pre-PP27 ClickHouse snapshot.
- `PilotAgent` in `pilot_agent/agent.py` (line 82) calls `compute_cost(usage, model=config.model, book=self.price_book)` with keyword `book=`, while `llm_call()` in `agent_obs/observability.py` (line 1769) uses positional `price_book=`. These are different call sites — be careful when changing the `compute_cost` signature.
- Tests in `tests/test_guardrail_engine.py` use a `PIIMatch` from `pii_detector.py` (local re-definition), not from `pii_types.py`. The two classes are structurally identical but not the same type — don't mix imports in tests without checking.
- The injection classifier loads the HuggingFace model lazily on first `classify()` call. First call is slow (cold-start). In tests, always mock `InjectionClassifier` — never let it download real weights.
- ML PII detection (when `AGENT_OBS_PII_ML_ENABLED=true`) currently uses MockAnalyzer (keyword stub) with hardcoded ФИО/addresses/medical conditions. Real Presidio integration requires `presidio-analyzer` and `spacy` dependencies (currently declared but unused).
- **PC24: Embedding storage sidecar.** Embeddings are stored in `span_embeddings` table, not `spans_hot.response_embedding`. The queue tuple is 5 elements: `(trace_id, span_id, agent_id, tenant_id, embedding)`. `embeddings_stored_total` increments only on successful ClickHouse writes; `embeddings_storage_failed_total` increments on queue-full or CH failure; `embeddings_redis_fallback_total` increments on Redis fallback. HotStore `get_spans()` returns `response_embedding` from spans_hot for compatibility, but drift/Phoenix query `span_embeddings` directly.

- **PP10: Trace viewer e2e tests.** Run with `python -m pytest tests/e2e/ -q 2>&1`. Requires `playwright install chromium` once. Tests automatically skip if Playwright unavailable.
- **PP31: Rego `in` tests object *values*, not keys.** `input.user.role in role_permissions` never matches (values are permission sets) — `observability.rego` uses the `permissions := role_permissions[input.user.role]` lookup instead, which doubles as the fail-closed unknown-role check. `role_permissions` mirrors `ROLES` in `agent_obs/rbac/roles.py`: change one, change the other (the Python side is guarded by `validate_roles()`, the Rego side by `tests/test_policy_engine.py::TestRegoPolicy`, which needs the `opa` binary or `docker run openpolicyagent/opa check`).
- **PP31: OPA `--watch` hot-reload does not see host-side edits on Docker Desktop (Windows/macOS).** inotify events from bind-mounted files are not forwarded into the Linux VM — a policy change made on the host will not reload until the container restarts (verified: container-side writes reload within seconds). On Linux hosts bind mounts share the kernel inotify and work as expected. `opa run --watch /policies` itself is proven working; do not "debug" the Rego or the flag when you hit this.
- **PP32: Tenant isolation audit writes must never block.** CrossTenantAccessAuditEvent.to_clickhouse_row() failures are silently ignored in drill-down requests to maintain best-effort availability. Audit events use severity=warning in resource JSON to preserve the 10-column ClickHouse DDL contract.
- **PP33: Multi-tenant Vault with per-tenant keys and JWT auth.** Run with `python -m pytest tests/test_multi_tenant_vault_pp33.py -q 2>&1`. Tests cover per-tenant policy rendering, transit encryption/decryption, JWT login, cross-tenant access guards, and audit events with tenant_id/mask.
- **PP35: Keeper `server_id` and `{shard}`/`{replica}` macros are per-node files.** `infra/ha/keeper1.xml`..`keeper3.xml` must each declare a unique raft `server_id` (1/2/3) — a shared config with `server_id=1` on all three nodes prevents the quorum from forming (this was the pre-PP35 bug). `infra/ha/clickhouse-cluster.xml` deliberately contains **no** `<keeper_server>` block: it is mounted into every CH node, and an embedded keeper block there would start a conflicting Keeper with a duplicate id on each server. The `{shard}`/`{replica}` placeholders in the `ReplicatedMergeTree` DDL are expanded from `<macros>` in `clickhouse-macros{1..4}.xml` — the stock image does NOT derive them from `CLICKHOUSE_SHARD_NUM`/`CLICKHOUSE_REPLICA_NUM` env vars. Replica list for SDK failover: `CLICKHOUSE_HOSTS` (unit tests: `tests/test_hot_store_failover.py`; integration: `tests/ha/test_pp35_clickhouse_replication.py`, needs the HA stack).
- **PP36 broke the HA compose YAML; PP37 fixed it.** `dc44e41` (PP36) left `docker-compose.ha.yml` unparseable (bad `deploy:`/service nesting, PGSSL env vars outside `environment:`, stray `}`); `ec2074b` repaired it. Always run `docker compose -f infra/docker-compose.ha.yml config` after touching that file — it validates in ~1s.
- **PP37: 2-node raft is NOT fault-tolerant.** Raft majority of 2 requires 3 nodes to survive losing 1; the PP37 text says "quorum 1" which is only correct for the transit unseal Vault (file storage). The HA stack runs vault-1/2/3 with host ports 8210/8211/8212 and the network alias `vault.observability.local`.
- **PP37: Vault HCL does not expand `${VAR:-default}`.** The pre-PP37 `vault-raft.hcl` relied on env interpolation that silently never happened (`node_id` stayed literal). Each node now has a static config (`vault-raft-{1,2,3}.hcl`). The transit seal token is read from `VAULT_TOKEN` (compose sets it to the fixed-id `vault-transit-token` minted by `unseal-init.sh`) — never put a token in a mounted HCL.
- **PP37: `tests/test_trace_viewer.py` replaces `agent_obs.storage.hot` in `sys.modules` at collection time** (`sys.modules['agent_obs.storage.hot'] = MagicMock()`, module top-level, never restored). Any test module imported afterwards that does `from agent_obs.storage.hot import HotStore` binds the mock — so `test_vault_audit_trail.py::TestHotStoreAuditWrite` fails ("execute called 0 times" / "DID NOT RAISE") in full-suite runs but passes in isolation. Pre-existing; fix would be scoping that mock (fixture + restore), not touching the vault tests. Full-suite failure counts must be compared against baseline — e2e/drill_down/tenant tests also need live infra.
- **PP38: circuit breakers are process-wide singletons.** `circuit_breaker_for(name)` returns one breaker per canonical name (`langfuse|ch|pg|vault|redis|minio`); storage clients and exporters pull it by default (always-on). `tests/conftest.py` resets the registry around every test — a test that needs an open breaker must open the registry instance itself or inject a fresh `CircuitBreaker(...)` via the client's `circuit_breaker=` kwarg. Never assert breaker state across separately constructed clients without injection.
- **PP38: half-open is single-flight and `allow_request()` both transitions AND admits.** Calling `allow_request()` in a test right before an operation that itself gates on the breaker steals the probe slot — the operation then sees `CircuitOpenError`. Let the gated operation make the first `allow_request()` after the recovery window; use the injectable `clock=` argument for time travel (no sleeps).
- **PP38: probes are opt-in and configuration-scoped.** `AGENT_OBS_HEALTH_PROBES_ENABLED` defaults to `false`; only dependencies configured via env (`LANGFUSE_HOST`, `CLICKHOUSE_HOST(S)`, `COMPLIANCE_PG_DSN`, `VAULT_ADDR(S)`, `AGENT_OBS_REDIS_URL`/`REDIS_URL`, `S3_ENDPOINT`) get probed and receive a `dependency_health` series — an unconfigured dependency never fires `DependencyUnhealthy`. MinIO is probe-only (ColdStore is cron-side, outside the SDK hot path).
