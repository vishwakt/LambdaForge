# Changelog

All notable changes to LambdaForge are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Strategy packs** — a strategy can live outside this repo, in a package
  of your own, and still run like a built-in: in Telegram's list, the
  scheduler and the backtester. The Dockerfile installs every pack in the
  gitignored `packs/` folder, the engine merges their strategies with the
  built-ins, and the image build fails on a reused name.
  `python -m tools.new_pack <name>` writes a pack's packaging and test
  ([#98]).
- **Retiring a bot is one command** — `python scripts/retire_bot.py
  stock-bot-4` is the reverse of `new_bot.py`. Its first run removes the bot
  from `bots.json`; after that merges, a second run deletes the bot's stack,
  bucket, table and its backups, settings and keys, and its tag on the shared
  image. It keeps the log groups, with 180-day retention. It refuses while
  the market is open or the bot's Alpaca account holds positions or open
  orders, never trades, never deletes the shared image repository, and asks
  you to type the bot's name first ([#104]).

### Changed

- **Python 3.14 in Lambda and CI** — the image was built on
  `public.ecr.aws/lambda/python:3.9`, which stopped getting security patches
  when Lambda deprecated it on 2025-12-15, and boto3 no longer releases for
  3.9. The image now builds on `:3.14` and CI tests 3.14, with 3.15 as an
  early warning. pandas moves from 2.3 to 3.1 and numpy from 2.0 to 2.5; all
  eight strategies gave bit-identical signals under both ([#99]).
- **One image for every bot, in one ECR repository** — each bot's deploy
  built its own copy of the same image into its own repository, and each
  repository kept 10–12 images. The image is now built once per push into
  `stock-trading-bot-images`, and every bot deploys that build. After each
  deploy the image a bot runs is tagged with the bot's name, and the
  lifecycle policy never expires a tagged image, so it keeps the 3 newest
  plus whatever a bot still runs. ECR drops from about $0.82 to about
  $0.07 a month for two bots. A fork's per-bot repositories go unused and
  can be deleted once its bots run from the shared one ([#100]).

### Fixed

- **Deploys build again on GitHub's new runner** — `ubuntu-latest` moved to
  Ubuntu 26.04 with Docker 29, whose containerd image store breaks
  `sam build` for the arm64 image ("failed to export image: NotFound:
  content digest ... not found"), so #99's deploy failed before deploying
  anything. The deploy switches the runner back to Docker's classic image
  store first ([#102]).
- **No entry scan past the daily loss limit** — once the limit tripped,
  MonitorStops still fetched daily bars for the whole watchlist every minute,
  and the risk manager then refused every BUY for the same reason. On
  2026-11-05 that fetch slowed past 70 s, runs overlapped and three timed
  out. The scan now asks the risk manager's own daily-loss check once, before
  the bars, and skips with one log line. The first skipped run each day
  still records one rejection row (`WATCHLIST [entry_scan]`) and sends one
  alert, so the trip still shows in the alerts and digests. Stops and exits
  run first, as before ([#103]).
- **The docs count 7 functions and 8 strategies** — README's cost table
  said each bot runs 6 Lambda functions; MigrateFunction makes 7. README and
  ARCHITECTURE listed 7 strategies and left out Pullback in Uptrend, and
  ARCHITECTURE said every strategy sets a take-profit and uses the trailing
  stop, which Pullback in Uptrend doesn't. The deploy diagram now shows the
  stack creating the bot's table ([#109]).
- **The docs no longer say SSM sets the deployed monitor interval** — README
  and ARCHITECTURE listed the `monitor_interval` SSM parameter as
  MonitorStops' interval, and ARCHITECTURE said every String parameter takes
  effect on the next run. Only the local runner (`python -m src.main
  run-daily`) reads it. In AWS, MonitorStops runs on an EventBridge rule whose
  rate is the `MonitorIntervalMinutes` stack parameter, so changing it takes a
  deploy. The docs, SPEC.md and the code comments now say so; nothing runs
  differently ([#107]).
- **SSM errors are no longer swallowed** — a setting that doesn't parse,
  such as `max_daily_loss=5%`, was swallowed along with every setting after
  it in the loop, so a bot whose keys were already loaded could trade with
  the rest of its settings, risk limits included, at `config.json`
  defaults. It now fails the run. A cold start
  that couldn't read SSM at all was logged only at DEBUG and failed later, at
  the broker, for want of the keys; in Lambda it now fails at the read with
  an error naming SSM. Either way the failed run emails the alerts topic once
  Lambda's retries are spent. Local runs still fall back to `config.json`
  when SSM is out of reach. A failed warm refresh still keeps the last good
  values, now with a warning ([#108]).
- **Deploys pass SAM CLI 1.175's new bucket check** — `setup-sam` installs
  the latest SAM CLI, and 1.175.0 checks the `aws-sam-cli-managed-default`
  stack before `--resolve-s3` uses its bucket. That needs
  `cloudformation:DescribeStackResource`, which the deploy policy lacked, so
  the build failed with AccessDenied before pushing anything. The policy
  template now allows it; re-apply it to the GitHub deploy role and the
  deployer user ([#121]).

---

## [0.2.0] — 2026-11-02

Upgrading a fork from 0.1? DynamoDB is now the only trade store, so read
[Upgrading from 0.1](README.md#upgrading-from-01) before you deploy.

### Added

- **DynamoDB is the trade store** — trades.db was downloaded from S3 and
  uploaded back on every run, so two Lambdas running at once erased each
  other's writes. Each bot now has its own DynamoDB table holding the same
  rows item by item. Recording an exit and closing its lot is one
  transaction, and the table refuses a stop lower than the one it holds. A
  run refuses a table nobody started, since a bot with no open lots has no
  stops. The bots moved through a scheduled shadow-and-compare migration
  ([#81]); then SQLite was removed ([#88]).
- **A new bot is one line in `bots.json`** — adding a stack took a template
  mapping, a copied deploy workflow, IAM edits in three places and a code
  change. `bots.json` now lists every bot, and a bot's name gives every other
  name (SSM prefix, stack, ECR repo, bucket, table). The template takes a
  `BotSuffix` parameter instead of a per-environment mapping; existing stacks
  resolve to the names they already have, so nothing is replaced. Build &
  Deploy deploys every bot through one reusable workflow, the IAM templates
  and the Telegram role match bots by name pattern, and `scripts/new_bot.py`
  adds the entry and stores the bot's Alpaca keys after checking them. Bot 3
  (`stock-bot-3`) is the first bot added this way. ([#86], [#88])
- **New stacks start on their table; paper experiments can start over** — a
  stack's first deploy runs the `init` step, which starts its empty table
  and refuses one with rows. `reset` closes out a paper experiment: with the
  market closed and the account flat, it backs the table up, empties it and
  starts the next experiment. It needs the stack's name typed as
  confirmation. Both run in each stack's `MigrateFunction`, through the
  `DynamoDB migration` workflow, alongside `status` and the `health` check
  (the table answers, and every order Alpaca has today has a row). ([#86],
  [#88])
- **Strategies can own their exits (`uses_trailing_stop = False`)** — the
  engine ratchets every position's stop to the tighter of a percentage and an
  ATR stop, without asking the strategy. For a strategy whose exits are fully
  specified that is an extra exit rule it never asked for, and on a
  low-volatility instrument the ATR leg sits within a couple of percent of the
  high-water mark, so it fires first almost every time. Declaring the flag
  skips the ratchet only: the `stop_loss` the strategy set is still enforced
  as a hard floor, so a position is never left unprotected. Undeclared and
  unrecognised strategy names keep the ratchet, so the seven momentum and
  mean-reversion built-ins are unaffected; `pullback_uptrend` from [#63] is
  the only strategy that declares it. ([#64])
- **Pullback in Uptrend strategy (`pullback_uptrend`)** — buy a dip when
  close is above the 50-day SMA and RSI(2) is below 10; exit on RSI(2) above
  60 or a close below the SMA. Evaluated on completed daily bars only, since
  the monitor scans every minute and a partial bar's RSI keeps moving.
  Registered but enabled nowhere, so it changes no running bot.
  A third exit, a 3-trading-day holding cap, was specified and then dropped
  on measurement: it never fired at all on SPY over 2021-2025, and across
  three random 25-symbol cohorts from the watchlist, 1,650 trades, it lowered
  the win rate in all three while leaving profit inside the noise. It was
  also the only rule that could not be expressed through the `Strategy`
  interface, which never sees the entry date. The strategy does rely on the
  `uses_trailing_stop` opt-out from [#64], without which the engine's ratchet
  would close positions before either remaining rule fires. See
  [docs/PULLBACK-UPTREND.md](docs/PULLBACK-UPTREND.md). ([#63])
- **Backtest harness (`tools/backtest.py`)** — daily-bar simulator for any
  registered strategy, outside the Lambda image. Signals from the close of a
  completed bar fill at the *next* open, never at the signal bar's close, so a
  mean-reversion entry is not credited with the down-close that triggered it.
  Reports total return, max drawdown, win rate, trade count, average return
  per trade, average holding period, per-symbol results and the equity curve.
  Slippage, dividends and interest on idle cash are not modelled. This closes
  the "no backtest framework" gap listed under Known limitations in 0.1.0.
  ([#63])

- **ECR lifecycle policy and cost allocation tags** — container images had no
  expiry, so every deploy left two behind permanently: the previous `:latest`,
  orphaned by the new push, and SAM's own tagged image. Across the three
  repositories that had reached 152 images and ~37 GB nominal, which was the
  single largest line on the AWS bill. `ecr-lifecycle-policy.json` now expires
  untagged images after 3 days (matching the `trades.db` version window) and
  caps each repository at the 10 most recent images, roughly the last five
  deploys. Applied idempotently by all three deploy workflows.
  Separately, the workflows now pass stack-level `--tags` to `sam deploy`, which
  CloudFormation propagates to every taggable resource in the stack, and tag the
  ECR repositories explicitly since they are created outside the stack and stack
  tags never reach them. Activating `Project` and `Environment` as cost
  allocation tags in the billing console then gives a real per-stack cost
  breakdown. ([#62])
- **Change a bot's strategies from Telegram** — `/<bot> strategies` shows
  every strategy with a toggle; `/<bot> on <name>` and `/<bot> off <name>`
  rewrite that bot's `strategies` SSM parameter. Each stack can run a
  different set, and a change takes effect on the next scheduled run with no
  redeploy and no restart. Turning them all off is a soft pause: no new
  entries and no signal exits, while trailing stops keep running. ([#61])
- **Two-tap Telegram navigation** — the first screen picks a bot, the second
  picks an action, and every reply carries the keyboard for wherever you are,
  so more bots and more actions can be added without the menu growing
  unusable. ([#61])
- **Richer position detail** — `/<bot> positions` now shows each holding's
  entry date, today's P&L and total P&L, in dollars and percent, marked 🟢 or
  🔴, sorted by total P&L, with portfolio totals on top. ([#61])

- **Kill switch and status from Telegram** — `python -m src.telegram_bot`
  long-polls a Telegram bot and answers `/<bot> status|positions|kill|alive`
  for `stock-bot`, `stock-bot-2`, and `stock-bot-live`. `kill` requires a
  `confirm` reply and invokes the target stack's own KillSwitchFunction, so
  liquidation runs with that stack's credentials. Only allowlisted chat IDs
  get a reply. The bot-scoped actions live in `src/ops.py`, shared by any
  future adapter (webhook Lambda, MCP, REST). ([#59])
- **Telegram bot always on, one tap per command** — the paper stack now
  deploys `TelegramOpsFunction` behind a Lambda Function URL (no API
  Gateway). Telegram's `X-Telegram-Bot-Api-Secret-Token` header is verified
  against `/stock-bot-ops/telegram-webhook-secret`; token and chat allowlist
  live under the same prefix. Every reply carries a button keyboard covering
  all bots and commands, and the `kill` prompt offers a single confirm
  button. The deployer policy template gains the four `lambda:*FunctionUrlConfig`
  actions. ([#60])
- **S3 lifecycle policy on the `trades.db` buckets** — noncurrent versions expire
  a few days after supersession (30 days in [#40], tightened to 3 in [#45]; the
  5 newest are always retained as rollback insurance); incomplete multipart
  uploads abort after 7 days. Bounds the previously unbounded version growth
  from every handler run re-uploading the DB. ([#40], [#45])
- **Audit archive to S3 Glacier Deep Archive** — the first end-of-day run of
  each period exports the full `trades`, `daily_snapshots`, and
  `risk_rejections` tables (write-once, idempotent). Monthly
  `archive/YYYY-MM.json.gz` in [#42]; weekly `archive/YYYY-Www.json.gz` since
  [#45]. A prefix-scoped lifecycle rule transitions archives straight to Deep
  Archive and expires them after 7 years. ([#42], [#45])
- **Deployer IAM read access for lifecycle verification** — the deployer policy
  template now includes `s3:GetLifecycleConfiguration` and
  `s3:ListBucketVersions` so the CLI user can verify lifecycle state and watch
  version cleanup without admin credentials. ([#43])

### Changed

- **Each risk rejection is recorded once a day** — a signal is refused every
  minute while its cause lasts, and every refusal was a row: about 14,800
  rows a trading day on Bot 2 over its last 20 trading days, most of its
  DynamoDB writes. Now one row a day is kept per symbol, strategy, action
  and reason (numbers in the reason ignored, so "12/12" and "12/12 including
  1 pending" are one refusal), which on the same history is about 66 a day.
  Repeats are skipped before any write. The hourly digest and the realtime
  rejection email list each refusal once a day, a repeat is still logged,
  and the weekly digest counts every rejection of the week instead of the
  newest 100. ([#88])
- **The weekly archive streams from the table** — it no longer writes the
  table out as a trades.db first, and reads one page at a time, so its
  memory stays flat. Same `archive/YYYY-Www.json.gz` keys and lifecycle.
  ([#88])
- **One position per symbol by default (`allow_pyramiding`)**: every BUY
  signal on a symbol already held used to buy more, up to the 15%
  concentration cap. A symbol the stack holds, long or short, or has an open
  buy order for is now skipped. Set the `allow_pyramiding` SSM parameter to
  `true` to add to positions again. ([#80])
- **Exits come only from the strategy that opened the position**: the first
  enabled strategy to say SELL used to close any position. Now the strategy
  of a position's open lots decides, even after it is switched off for new
  entries. A position with no lot on record falls back to the enabled
  strategies. Stops and the kill switch are unchanged. ([#80])
- **The 9:30 DailyScan only sends the market-open summary**: it used to
  trade alongside the monitor's 9:30 run, so both bought the same symbols,
  and both uploaded `trades.db`, so the later upload erased the other's
  writes. The monitor's first run of the day now writes the open snapshot.
  DailyScan and the hourly and weekly digests no longer upload `trades.db`.
  The 15:55 EOD snapshot still overlaps one monitor run a day until the
  DynamoDB move. ([#80])
- **A full stack skips the entry scan**: at 12 of 12 positions every BUY
  signal was refused by the position cap and logged, one rejection row per
  signal per minute. That was 63,318 of Bot 2's 63,330 rejections over five
  days in October. When positions plus pending buys reach the cap, the
  monitor now skips the bars fetch and the signals. ([#80])
- **`trades.db` version retention tightened from 30 to 3 days; audit archive
  cadence monthly → weekly** — measured baseline before cleanup was ~225 GB
  across the three buckets (the monitor uploads a 2–12 MB DB up to once a
  minute). The DB is cumulative, so the shorter rollback window plus weekly
  Glacier exports loses nothing; steady state drops to ~7.5 GB. ([#45])
- **CI: paper and Bot 2 deploy workflows skip on docs-only changes** — pushes
  touching only documentation no longer trigger full Docker build/deploy runs.
  ([#37])

### Removed

- **SQLite and trades.db (breaking)** — the SQLite trade log, shadow mode,
  the trades.db download and upload around every run, the `DB_PATH` and
  `TRADES_DB_KEY` variables, and the `verify`, `shadow`, `cutover` and
  `rollback` migration steps. The `store` SSM parameter is ignored and can be
  deleted. The local CLI reads the table named by `TRADES_TABLE`. A bot that
  still runs on trades.db has to move to its table before it deploys this;
  see [Upgrading from 0.1](README.md#upgrading-from-01). ([#88])
- **The live bot and Deploy Live (breaking)** — `stock-bot-live` was a test
  stack and is retired, with the Deploy Live workflow. `bots.json` entries
  no longer take `deploy`: every bot deploys on each push to `main`. The
  template's `Environment` takes `paper` (stack 1, Telegram only) or
  `experimental`. `trading_mode=live` still selects Alpaca's live endpoint;
  how a real-money bot should be guarded is open in [#83]. ([#88])

### Fixed

- **A holding on a new exchange no longer fails every run** — on 2026-11-02
  Alpaca began listing CECO on TXSE, the Texas Stock Exchange. alpaca-py's
  `Position` model rejects any exchange its enum doesn't list, and the release
  that knows TXSE needs Python 3.10. From the open, every bot 3
  `MonitorStops` run failed and emailed, so its stops went unchecked.
  Positions are now read from the API as JSON, keeping only the fields the
  bot uses. ([#94])
- **No buy without a live price** — at the same open, bot 3 bought FIEE,
  which had no trade since Oct 22, and every stop check after the fill
  skipped it for want of a live price. Before a buy, the entry scan now asks
  for the price the stop check uses (the last trade, or the quote midpoint,
  under 15 minutes old) and skips the symbol without one. A thin name with no
  print yet at the open waits for one. ([#95])
- **Stack 1 runs no trading functions** — its Alpaca keys no longer work, and
  its kill switch is engaged, so every run in market hours tried to liquidate
  and failed (584 failed monitor runs on 2026-10-30). With [#85]'s failed-run
  emails that would have been about one email a minute from Monday's open.
  Stack 1 now deploys only the Telegram ops function; its bucket, with
  trades.db, the frozen copy and the weekly archives, stays. `stock-bot` is no
  longer offered as a bot in Telegram. ([#87])
- **The end-of-day run no longer dies on the weekly archive, and a run that
  dies emails you** — the archive built every row of trades, snapshots and
  rejections in memory, several times over. With Bot 2's rejections table near
  80k rows, that ran the 512 MB EOD Lambda out of memory on every run from
  2026-10-19. The archive is written only once it succeeds, so each day
  retried it and died. The trades.db upload came after the archive, and a
  process killed for memory or time runs no `finally`, so Bot 2's trades.db
  has had no end-of-day snapshot since 2026-10-16. Nothing reported it: the
  killed process couldn't, and after Lambda's two retries the event was
  dropped. The export now streams row by row through gzip (on 100k rejections
  the traced peak falls from about 133 MB to under 1 MB), trades.db is
  uploaded before the archive runs, and each scheduled function sends a run
  that still fails after its retries to the alerts topic, which emails it.
  Deploying this needs a new deployer policy,
  `iam-deployer-invoke-config-policy.template.json`. ([#85])
- **Exits can no longer sell short, and stop alerts mean a sale happened** —
  on 2026-09-24 a stop fired for one ARM lot, the exit sold the whole
  39-share position, and the loop moved to the next ARM lot and sold 39 more
  from a positions list fetched before the first sale. Bot 2 ended up short
  UTI, ARM, DDOG and CVX, and live-config short RS. Every run after that
  re-fired the stop on lots that no longer existed, emailed, and failed with
  "qty must be > 0", about five emails a minute for a month. Exits now sell
  the quantity the broker holds at that moment and refuse if it isn't long;
  each symbol gets at most one exit per run; the stop alert is sent only
  after a sell is placed; and lots the broker no longer holds are closed as
  `reconciled`, with no order and no P&L. ([#77])
- **Stops no longer fire on a stale bid, and don't re-buy the same day** —
  stops were checked against the best bid on the free IEX feed, which is
  often far below the market: AXTI's stop fired on a $71.00 bid while it
  traded at $74.92, and the unchanged daily signal bought it straight back,
  130 times on 2026-09-24. Stops now use the last trade price (the quote
  midpoint when there is no fresh trade) and fire only when two consecutive
  runs agree, unless the price has gapped more than 5% through the stop.
  After any exit the symbol can't be bought again that New York trading day.
  ([#72])
- **The position cap counts buys that haven't filled, and buys never use
  margin** — the cap counted only filled positions, so at the open every
  check in a burst saw the same count: 27 symbols bought in one minute,
  peaks of 35 and 48 positions against a cap of 12. It now counts positions,
  open buy orders and buys placed earlier in the run, and places no buys if
  open orders can't be read. Sizing had no cash floor, and live-config ran
  to -$36K cash; a buy is now refused at zero cash, and cash committed
  earlier in the run is subtracted first. `scripts/set_margin_multiplier.py`
  sets Alpaca's `max_margin_multiplier`, an API-only account setting. ([#72])
- **SSM config changes now reach a running bot** — `load_ssm_params` cached
  every parameter at module level and nothing ever cleared it, so a warm
  Lambda container kept whatever configuration it started with. Since the
  monitor runs every minute, containers stay warm for hours, and an edited
  risk limit or strategy list could sit unread that whole time — the
  "zero-redeploy config" in the README was only true on a cold start. Each
  invocation now re-reads the `String` parameters. `SecureString`
  credentials stay cached, so the refresh adds no KMS decrypts and no cost.
  ([#61])
- **Buy fills are now reconciled with the broker** — a market buy was logged
  as `submitted` when Alpaca accepted it and nothing ever looked up the fill.
  Every buy therefore stayed `submitted` forever: hourly digests printed
  `@ $0.00`, the trailing stop guessed the entry price from the stop level,
  and the buy-dedup check (which treats `submitted` as "still pending")
  blocked that symbol+strategy from ever being bought again — Bot 2 had 491
  buys across exactly 491 distinct symbol+strategy pairs. Each monitor cycle
  now looks up pending buys (bounded to 50 per cycle so the backlog drains
  under the rate limit) and records the fill price and filled quantity, or
  retires orders that were canceled, expired, or rejected. ([#58])
- **Holiday-aware market guard, idempotent exits, stale-quote guard** — on
  Labor Day 2026 the weekday/time heuristic let Bot 2 run, act on Friday's
  quotes, queue seven holiday sell orders (Alpaca accepts DAY orders while
  closed), and then re-alert and re-submit every cycle. Handlers now ask
  Alpaca's market clock (holidays, half-days) with the heuristic as fallback;
  the stop-loss check skips quotes older than 15 minutes; and an exit is
  skipped when a sell order for that symbol is already open. ([#52])
- **Per-stack strategy selection via SSM actually works** — `/stock-bot-2/strategies`
  had been set for months, but `apply_ssm_params` had no mapping for it and the
  experimental stack silently ran the baked-in `config.json` set. The parameter
  is now honored as a comma-separated list. ([#47])
- **Schedules no longer drift with daylight-saving time** — classic EventBridge
  rules evaluate cron in UTC, so the 09:30 ET scan had been firing at 10:30 EDT
  all summer. The four cron triggers moved to EventBridge Scheduler with
  `ScheduleExpressionTimezone: America/New_York`. ([#48])

[#37]: https://github.com/vishwakt/LambdaForge/pull/37
[#40]: https://github.com/vishwakt/LambdaForge/pull/40
[#42]: https://github.com/vishwakt/LambdaForge/pull/42
[#43]: https://github.com/vishwakt/LambdaForge/pull/43
[#45]: https://github.com/vishwakt/LambdaForge/pull/45
[#47]: https://github.com/vishwakt/LambdaForge/pull/47
[#48]: https://github.com/vishwakt/LambdaForge/pull/48
[#52]: https://github.com/vishwakt/LambdaForge/pull/52
[#59]: https://github.com/vishwakt/LambdaForge/pull/59
[#60]: https://github.com/vishwakt/LambdaForge/pull/60
[#61]: https://github.com/vishwakt/LambdaForge/pull/61
[#62]: https://github.com/vishwakt/LambdaForge/pull/62
[#63]: https://github.com/vishwakt/LambdaForge/pull/63
[#64]: https://github.com/vishwakt/LambdaForge/pull/64
[#72]: https://github.com/vishwakt/LambdaForge/pull/72
[#77]: https://github.com/vishwakt/LambdaForge/pull/77
[#80]: https://github.com/vishwakt/LambdaForge/pull/80
[#81]: https://github.com/vishwakt/LambdaForge/pull/81
[#85]: https://github.com/vishwakt/LambdaForge/pull/85
[#86]: https://github.com/vishwakt/LambdaForge/pull/86
[#87]: https://github.com/vishwakt/LambdaForge/pull/87
[#88]: https://github.com/vishwakt/LambdaForge/pull/88
[#94]: https://github.com/vishwakt/LambdaForge/pull/94
[#95]: https://github.com/vishwakt/LambdaForge/pull/95
[#98]: https://github.com/vishwakt/LambdaForge/pull/98
[#104]: https://github.com/vishwakt/LambdaForge/pull/104
[#109]: https://github.com/vishwakt/LambdaForge/pull/109
[#83]: https://github.com/vishwakt/LambdaForge/issues/83
[#99]: https://github.com/vishwakt/LambdaForge/pull/99
[#102]: https://github.com/vishwakt/LambdaForge/pull/102
[#100]: https://github.com/vishwakt/LambdaForge/pull/100
[#103]: https://github.com/vishwakt/LambdaForge/pull/103
[#107]: https://github.com/vishwakt/LambdaForge/pull/107
[#108]: https://github.com/vishwakt/LambdaForge/pull/108
[#121]: https://github.com/vishwakt/LambdaForge/pull/121
[#58]: https://github.com/vishwakt/LambdaForge/pull/58

---

## [0.1.0] — 2026-04-19

First public release. LambdaForge is production-grade open-source software from day one:
it is the same codebase that has been running the author's paper-trading account for
~2 months, with every dollar of alpha tracked and every regression caught in tests.

### Highlights

- **Fully serverless:** Runs on AWS Lambda (ARM64 / Graviton2), triggered by EventBridge.
  No always-on server. Sleeps when the market is closed.
- **Dirt cheap:** ~$0.15/month in AWS costs once you exhaust the free tier. $0 for the
  first 12 months on a new AWS account.
- **Paper-trading first:** Alpaca paper account is free forever. No money at risk until
  you explicitly flip `TRADING_MODE=live`.
- **Multi-stack isolation:** Deploy paper, live, and experimental stacks side-by-side
  with fully separated SSM namespaces (`/stock-bot/`, `/stock-bot-live/`,
  `/stock-bot-2/`). One codebase, three independent deployments.
- **Production-grade safety:** SSM-based kill switch, circuit breakers, 6-rule risk
  management, idempotent trade logging, market-hours guard.

### Features

#### Trading strategies (7 built-in)
- **MACD Crossover** — 12/26 EMA + signal-line momentum, tuned for trending markets
- **Bollinger Squeeze** — band compression then breakout, tuned for volatility expansion
- **Z-Score Mean Reversion** — 50-day Z-score oversold entries, tuned for range-bound markets
- **RSI Confluence** — multi-timeframe RSI agreement with uptrend and volume filters
- **EMA Crossover + ADX** — 9/21 EMA cross gated on ADX > 25 to skip whipsaws
- **RSI + MACD Confluence** — two-indicator agreement for high-confidence reversal signals
- **Relative Strength vs SPY** — ride stocks outperforming the market on a rolling basis

Every strategy subclasses the `Strategy` ABC, which defines
`generate_signal(symbol, bars) -> Signal`. Signals carry action, confidence,
stop_loss, take_profit, and a human-readable reason. Adding a new strategy
takes ~50 lines of Python + a test file — see
[CONTRIBUTING.md](CONTRIBUTING.md) for the full contribution guide.

#### Risk management (6 rules)
- Max concurrent positions (default: 12)
- Max concentration per position (default: 15% of equity)
- Max daily portfolio loss (default: 2% — shuts down trading for the day)
- Minimum confidence threshold (default: 0.5)
- Trailing stops (default: 5% below peak)
- Pyramiding rules to prevent over-allocation to winners

All thresholds are SSM parameters — no redeploy needed to adjust. Module-level caching
keeps KMS decrypt calls at ~1 per Lambda cold start.

#### Reporting & notifications
- Real-time trade alerts via SNS (SMS or email)
- Hourly digest emails (configurable to real-time or daily)
- Friday weekly P&L report with per-strategy breakdown
- End-of-day portfolio summary

#### Safety mechanisms
- **Kill switch:** `aws ssm put-parameter --name /stock-bot/kill-switch --value kill`
  halts all new orders within ~60 seconds. Checked on every Lambda invocation
  (bypasses the SSM cache by design).
- **Market hours guard:** Skips runs outside 09:30–16:00 ET on weekdays. (Holiday
  awareness arrived later — see the Fixed entry for [#52] under Unreleased.)
- **Buy deduplication:** Prevents double-buys from overlapping Lambda invocations.
- **Rate-limit backoff:** Automatic retry with exponential backoff on Alpaca 429s.

### Infrastructure

- **Deployment:** AWS SAM (CloudFormation under the hood). `sam deploy --guided`
  gets you running in ~10 minutes on a fresh AWS account.
- **Observability:** All decisions logged to CloudWatch with timestamps and
  reasoning. Log retention is set to 180 days on all log groups (applied via
  the AWS CLI; not managed by the template).
- **Persistence:** SQLite trade log synced to/from S3 on every invocation. Versioned,
  encrypted at rest (SSE-S3).
- **CI/CD:** GitHub Actions pipeline with lint (ruff), test (pytest on Python
  3.9/3.11/3.12), SAM validate, and gitleaks secret scan on every PR.
- **Security:** Scoped IAM policies (`iam-deployer-policy.template.json`,
  `iam-ops-policy.template.json`) — no `*:*` permissions anywhere.

### Documentation

- [README](README.md) — quick-start, cost breakdown, architecture diagram
- [ARCHITECTURE.md](ARCHITECTURE.md) — deep-dive on scheduling, risk flow,
  and SSM hierarchy
- [CONTRIBUTING.md](CONTRIBUTING.md) — including a full guide for adding new
  trading strategies
- [.github/SECURITY.md](.github/SECURITY.md) — vulnerability reporting + operator
  security checklist

### Tested on

- **Paper trading:** ~60 days on the author's Alpaca paper account, 218-symbol
  watchlist, 3 of the 7 built-in strategies enabled (MACD, Bollinger, Z-Score).
- **Python versions:** 3.9 (Lambda prod), 3.11, 3.12 (via CI matrix).
- **Region:** `us-east-1`. Other regions should work — configurable via
  `samconfig.toml` — but untested.

### Known limitations

- No backtest framework yet — strategies are paper-traded forward only.
- Single-broker (Alpaca). Interactive Brokers / others would require a new
  `client.py` abstraction.
- US equities only (Alpaca's supported universe). No options, futures, or crypto.
- `sqlite` + S3 sync is sufficient for a single-bot workload but not suitable
  for multi-bot concurrent writes to the same namespace.

### Roadmap (under discussion)

See [open issues](https://github.com/vishwakt/LambdaForge/issues) and
[GitHub Discussions](https://github.com/vishwakt/LambdaForge/discussions).
High-priority candidates:

- Backtest framework using historical Alpaca bars
- Additional strategies (options-flow-informed, earnings-momentum)
- Web dashboard for real-time P&L tracking
- Multi-broker abstraction (IBKR, Schwab, Fidelity)
- Integration with Claude Code / Claude API for strategy research

### Contributors

Solo-authored by [@vishwakt](https://github.com/vishwakt).
First external contributions welcome! See [CONTRIBUTING.md](CONTRIBUTING.md).

### Acknowledgements

- [Alpaca](https://alpaca.markets) for a genuinely free paper-trading API that
  respects developers
- [AWS SAM](https://aws.amazon.com/serverless/sam/) for making Lambda deployments
  bearable
- The Python quantitative finance ecosystem — `pandas`, `numpy`, `ta-lib`,
  `pandas-ta`
- [Claude Code](https://claude.com/claude-code) for being a patient pair
  programmer through countless refactors

---

[Unreleased]: https://github.com/vishwakt/LambdaForge/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/vishwakt/LambdaForge/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/vishwakt/LambdaForge/releases/tag/v0.1.0
