# Security

## Credentials

Only store secrets in:

- Vercel Environment Variables
- GitHub Actions Secrets
- A local untracked `.env`

Never store them in frontend JavaScript, JSON committed to Git, screenshots, PDFs, Issues, workflow inputs, or logs.

Credentials previously present in the upstream repository and supplied PDF must be treated as exposed and rotated by their owner. R2 credentials should be read-only and scoped to one bucket.

## Production authentication

The application uses HTTP Basic protection in single-user mode:

```text
APP_USERNAME
APP_PASSWORD
```

A deployed Vercel instance without `APP_PASSWORD` fails closed with HTTP 503. `/api/health` remains public for health checking. The scheduled route has a separate `CRON_SECRET` and uses constant-time comparison.

## Order safety

- Paper is the default and expected mode.
- `ALPACA_EXECUTION_ENABLED=false` means all scheduled orders are previews.
- Live mode requires a separate explicit unlock and must not be used during initial testing.
- `ALPACA_MAX_ORDER_NOTIONAL` caps stock entry size.
- Deterministic `client_order_id` values make retries idempotent.
- If an order-status lookup fails, the worker fails safely instead of blindly resubmitting.
- Multi-leg option orders require 2–4 valid legs and explicit position intents.

## Data isolation

Data-source selection is strict by default. Cached bars are checked against their originating provider, preventing an Alpaca backtest from silently using Yahoo or LongPort data. Fallback must be enabled explicitly.

## Vercel

Vercel's filesystem is ephemeral. Never rely on local SQLite for durable order state. The scheduled worker reconciles against Alpaca positions and orders on every run. Multi-user deployments require a real external database and per-user authorization, which this single-user deployment does not claim to provide.

## Reporting

If a credential appears in source control or logs:

1. Revoke it immediately.
2. Generate a replacement with the smallest required permissions.
3. Remove the value from current files and Git history.
4. Review provider access logs and recent orders.
