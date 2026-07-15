# Vercel＋GitHub Actions 免費部署

## 開始前

1. 重新產生已出現在截圖／PDF 的 Alpaca 與 R2 Key。
2. Alpaca 使用 **Paper Key**。
3. R2 使用只能讀取指定 Bucket 的 **Read-only Key**。
4. 建立私人 GitHub repository。

不要把任何 Key 貼到 README、程式碼、Issue、Actions log 或聊天內容。

---

## A. 部署網站到 Vercel

### 1. Push 到私人 GitHub repository

```bash
git init
git add .
git commit -m "QuantX Alpaca paper"
git branch -M main
git remote add origin <你的私人 repository URL>
git push -u origin main
```

### 2. 匯入 Vercel

1. 登入 Vercel。
2. `Add New` → `Project`。
3. 選擇私人 repository。
4. Framework 讓 Vercel 自動偵測 FastAPI。
5. 不需要 Build Command。

### 3. Environment Variables

Vercel Project → Settings → Environment Variables：

```text
APP_USERNAME=admin
APP_PASSWORD=<長隨機密碼>
CRON_SECRET=<至少32字元隨機字串>

ALPACA_API_KEY_ID=<新的Paper Key>
ALPACA_API_SECRET_KEY=<新的Paper Secret>
ALPACA_PAPER=true
ALPACA_DATA_URL=https://data.alpaca.markets
ALPACA_TRADING_BASE_URL=https://paper-api.alpaca.markets
ALPACA_DATA_FEED=sip
ALPACA_SIP_REALTIME=false
ALPACA_OPTION_FEED=indicative
ALPACA_EXECUTION_ENABLED=false
ALPACA_MAX_ORDER_NOTIONAL=10000
```

密碼可以在自己電腦產生：

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

R2 Options（選用）：

```text
R2_ENDPOINT=<新的Endpoint>
R2_ACCESS_KEY=<新的Read-only Access Key>
R2_SECRET_KEY=<新的Read-only Secret>
R2_BUCKET=<Bucket Name>
OPTIONS_USE_SLIM_DATA=true
OPTIONS_DAY_CACHE_MAX=1
```

LongPort（選用）：

```text
LONGPORT_APP_KEY=
LONGPORT_APP_SECRET=
LONGPORT_ACCESS_TOKEN=
```

### 4. Deploy 與測試

部署完成後：

1. 開啟網站，瀏覽器會要求 `APP_USERNAME`／`APP_PASSWORD`。
2. 開啟 `/api/health`。
3. 開啟 `/api/alpaca/status`。
4. 開啟 `/api/alpaca/test`。
5. 開啟 `/api/data-sources?probe=true`。
6. 用 Backtest 頁選 `Alpaca → SIP` 跑一次 AAPL／SPY 日線回測。

遇到 recent SIP 權限錯誤時，確認：

```text
ALPACA_SIP_REALTIME=false
```

系統會把歷史 SIP 的結束時間保持在至少 16 分鐘以前。

---

## B. 設定 GitHub Actions Paper 排程

Repository → Settings → Secrets and variables → Actions。

### Secrets

```text
ALPACA_API_KEY_ID
ALPACA_API_SECRET_KEY
ALPACA_STRATEGIES_JSON
```

策略 JSON 參考 `config/alpaca_strategies.example.json`。請只放啟用的 Paper 策略。

### Variables

```text
ALPACA_EXECUTION_ENABLED=false
ALPACA_MAX_ORDER_NOTIONAL=10000
```

### 第一次測試

1. Actions → `Alpaca Paper strategy check`。
2. `Run workflow`。
3. Logs 裡每個動作應顯示 `preview`，不能是 `submitted`。
4. 確認 symbol、side、qty/notional、時間框架和策略。
5. 至少手動測試數次後，才把 `ALPACA_EXECUTION_ENABLED` 改成 `true`。

Workflow 預設每個美股交易日 10:10～15:10（America/New_York）每小時執行。若只要每天一次，修改 `.github/workflows/alpaca-paper.yml` 的 cron。

排程可能延遲幾分鐘，不適合精確到秒的策略。

---

## C. R2 Options Backtest

Repository Actions Secrets：

```text
R2_ENDPOINT
R2_ACCESS_KEY
R2_SECRET_KEY
R2_BUCKET
OPTIONS_BACKTEST_CONFIG_JSON
```

Actions → `R2 options backtest` → Run workflow。

完成後在 workflow 頁面下載：

```text
options-backtest-result
```

不要一次測整個 6 年；先測一個月，確認策略與資料品質後逐步加長。

---

## 不應該做的事

- 不要把 Key 寫進 `.env.example`。
- 不要提交本機 `.env`。
- 不要使用附在舊 PDF／公開 repository 的舊 R2 Key。
- 不要把 `ALPACA_PAPER` 改成 `false`。
- 不要在 preview 尚未確認時啟用 execution。
- 不要使用外部 keep-alive 方式假裝 Vercel 是 24/7 daemon。
