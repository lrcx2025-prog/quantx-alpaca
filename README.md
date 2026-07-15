# QuantX Alpaca — 免費 Serverless Paper Trading 版

這是 `quantx-deployer` 的安全單人版本，針對以下架構調整：

- **Vercel Hobby**：網站、股票回測、資料 API、Alpaca Options Chain
- **GitHub Actions**：每天／每小時執行一次 Alpaca Paper 策略
- **Cloudflare R2**：已授權的歷史 Options Greeks 資料
- **Alpaca Paper**：股票與 Options 模擬下單

不需要 Railway，也不需要讓自己的電腦 24 小時開機。

> 這個架構適合每天／每小時策略，不適合秒級、高頻或永久 WebSocket 策略。

## 已完成

- Alpaca 歷史 SIP／IEX 股票資料 adapter
- Alpaca 股票回測來源選擇
- LongPort、Yahoo、R2 的明確來源選擇
- 「指定來源」與「失敗時備援」模式
- Alpaca Options Indicative／OPRA 最新 Chain API
- Alpaca Options 合約查詢
- Alpaca Paper 股票排程下單
- Alpaca Paper 2～4 腿 MLeg 訂單支援
- `client_order_id` 防止排程重複下單
- Paper／Live 安全鎖與訂單金額上限
- Vercel HTTP Basic 登入保護
- GitHub Actions 每日／每小時排程
- R2 Options 大型回測 GitHub Actions workflow
- 移除原始程式內公開的 R2／LongPort credentials
- R2 EDA 資料品質過濾（IV sentinel、零報價、異常標的價格）

## 資料來源

| 來源 | 用途 | 條件 |
|---|---|---|
| Alpaca SIP | 美股歷史回測 | Basic 可查至少 15 分鐘前；近期即時 SIP 需訂閱 |
| Alpaca IEX | 免費即時美股 | Alpaca Key；只有 IEX 單一市場 |
| LongPort | 股票／部分 Options | 自己的 LongPort credentials 與行情權限 |
| Yahoo | 備援股票資料 | 不需 Key，但可能限流 |
| R2 Cache | 自有快取 | 自己有權使用的 R2 credentials |
| R2 Historical Greeks | Options 歷史回測 | 授權 R2 Bucket；大檔改由 GitHub Actions 執行 |
| Alpaca Indicative | 免費 Options 最新資料 | 衍生報價，不是正式 OPRA |
| Alpaca OPRA | 完整 Options BBO | 需 Alpaca OPRA entitlement |

## 1. 本機測試

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn api.main:app --host 127.0.0.1 --port 8080
```

開啟 `http://127.0.0.1:8080`。

## 2. Vercel 部署

完整步驟請看 [`DEPLOY_VERCEL.md`](DEPLOY_VERCEL.md)。重點：

1. 建立**私人** GitHub repository。
2. 將這個資料夾 push 到私人 repository。
3. Vercel → Add New Project → Import repository。
4. 依 `.env.example` 設定 Environment Variables。
5. Deploy 後先開 `/api/alpaca/test` 和 `/api/data-sources?probe=true`。

必要變數：

```text
APP_USERNAME
APP_PASSWORD
CRON_SECRET
ALPACA_API_KEY_ID
ALPACA_API_SECRET_KEY
ALPACA_PAPER=true
ALPACA_EXECUTION_ENABLED=false
```

若使用 R2 Options：

```text
R2_ENDPOINT
R2_ACCESS_KEY
R2_SECRET_KEY
R2_BUCKET
```

所有 Key 只放 Vercel Environment Variables 或 GitHub Secrets，不能放在程式、截圖或前端。

## 3. GitHub Actions Paper Trading

Workflow：`.github/workflows/alpaca-paper.yml`

GitHub repository → Settings → Secrets and variables → Actions：

### Secrets

```text
ALPACA_API_KEY_ID
ALPACA_API_SECRET_KEY
ALPACA_STRATEGIES_JSON
```

`ALPACA_STRATEGIES_JSON` 格式請參考：

```text
config/alpaca_strategies.example.json
```

### Variables

```text
ALPACA_EXECUTION_ENABLED=false
ALPACA_MAX_ORDER_NOTIONAL=10000
```

先保持 `false`，手動執行 workflow，確認結果是 `preview`。確認 symbol、方向、數量和策略都正確後，才將 repository variable 改成 `true`。即使改成 `true`，程式預設仍鎖定 Alpaca Paper。

## 4. Options 歷史回測

R2 檔案很大。Vercel 只適合短回測／Slim 資料；完整回測使用：

```text
.github/workflows/options-backtest.yml
```

設定 GitHub Secrets：

```text
R2_ENDPOINT
R2_ACCESS_KEY
R2_SECRET_KEY
R2_BUCKET
OPTIONS_BACKTEST_CONFIG_JSON
```

手動執行 workflow，完成後下載 `options-backtest-result` artifact。

範例設定：`config/options_backtest.example.json`。

## 安全設計

- Production 未設定 `APP_PASSWORD` 時，網站直接回傳 503，不會公開裸奔。
- `/api/alpaca/run-once` 需要至少 24 字元的 `CRON_SECRET`。
- Alpaca Live 預設完全鎖住；除非同時改用 Live Key 並明確設定安全解鎖值。
- 真實送單預設關閉：`ALPACA_EXECUTION_ENABLED=false`。
- 每筆訂單使用可重現 `client_order_id`，排程重試不會盲目重複送單。
- R2 Key 不再寫在 source code。

詳見 [`SECURITY.md`](SECURITY.md)。

## Vercel 限制

Vercel 沒有永久本機硬碟，專案在 `/tmp` 建立的 SQLite 只作暫存。因此：

- 回測可以直接使用。
- Paper 排程策略以 `ALPACA_STRATEGIES_JSON` 保存於 GitHub Secrets。
- 訂單狀態與去重以 Alpaca Account／`client_order_id` 為準。
- 原版網站內建立的使用者／策略資料，不保證跨 Vercel cold start 保存。

若未來要多人使用，需要另接正式的 Postgres／Supabase，不能只依賴 Vercel `/tmp`。

## 測試

```bash
python -m unittest discover -s tests -v
python -m compileall -q api worker tests
```

## 重要聲明

- 只應先使用 Alpaca Paper。
- 回測結果不代表未來績效。
- 免費平台、資料方案和 API 限制可能調整。
- 上游 repository 沒有明確 LICENSE；公開或商業使用前請先確認作者授權。
