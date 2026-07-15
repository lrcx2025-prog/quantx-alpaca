# Build Report — QuantX Alpaca 1.3

## Completed

- Alpaca SIP/IEX historical stock adapter with pagination, retries and `.US` normalization
- Explicit data source selection and optional fallback
- Provider-aware cache isolation
- Alpaca Paper account, position, order and idempotency support
- Scheduled stock strategy worker
- Explicit 2–4 leg Alpaca Paper option order support
- Alpaca latest option chain and contract APIs
- R2 Historical Greeks integration retained and credentials removed from code
- QXC EDA quality filters added
- Vercel single-user HTTP Basic security
- Production fail-closed behavior when `APP_PASSWORD` is absent
- GitHub Actions hourly/daily Paper workflow
- GitHub Actions R2 options-backtest workflow
- Vercel subprocess/background work disabled
- Source status/probe API
- Deployment and security documentation

## Verification

- Python compile: passed
- Unit tests: 5/5 passed
- FastAPI startup/import: passed
- Route checks: passed
- HTTP authentication checks: passed
- Frontend JavaScript syntax: passed
- JSON config validation: passed
- Known credential scan: clean

## Deliberate safety defaults

- Paper mode: enabled
- Order execution: disabled (preview only)
- Live mode: locked
- Fallback data source: disabled
- Per-order notional cap: $10,000 default
- Vercel persistent bot process: blocked

## Known limitations

- Vercel local SQLite is ephemeral; GitHub Secrets hold the scheduled single-user strategy config.
- Existing website-created strategies are not guaranteed to survive Vercel cold starts.
- Long full-file R2 option backtests should run in GitHub Actions.
- Alpaca historical options data begins in February 2024 and does not provide historical Greeks in the same form as the R2 dataset.
- Alpaca OPRA and recent stock SIP require the corresponding entitlement.
- GitHub Actions schedules can be delayed and are not suitable for high-frequency trading.
- Multi-user use requires a separate durable database and per-user authorization layer.
