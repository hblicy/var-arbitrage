# 跨交易所价差与资金费率监控 (var-arbitrage_v1.6)

此工具用于实时监控多个去中心化交易所（DEX）之间的**价格差异**与**资金费率差异**，帮助发现有利可图的跨所套利机会。

## 🔹 支持的交易所

- **Variational** (`variational`) - 支持基于网页分析的零滑点监控
- **Binance** (`binance`) - 作为流动性最大基准
- **Lighter** (`lighter`)
- **Hyperliquid** (`hyperliquid`) - **NEW in v1.6!** 深度流动性，1h 资金费率结算
- **Aster** (`aster`) - REST API 版，吃单费率按 0.04% 计算
- **Arcus** (`arcus`) - 公开 REST，1h 资金费率、L2 盘口复核
- **RISEx** (`risex`) - 公开 REST，按市场返回的资金费周期、L2 盘口复核
- **TxFlow** (`txflow`) - 公开 REST + 批量资金费订阅，永续与 RWA、L2 盘口复核
- **QFEX** (`qfex`) - 公开 REST + 全市场报价快照，保留 RWA 原币计价及资金费时段
- **PopDEX** (`popdex`) - 完整分页行情与资金费快照，永续与 RWA、L2 盘口复核

*(在 v1.6 中，Paradex 被移除并替换为 Hyperliquid，以获得更大的日均交易量和更好的价差捕捉能力。)*

已移除 Nado、GRVT、OndoPerps、Backpack、Bulk。旧 `exchange_configs.json` 中的这些键会被忽略，旧浏览器偏好也不会恢复已移除的交易所。历史持仓和结算记录不删除，但移除所的行情不再更新，新持仓与盘口复核不再接受这些交易所。

Bulk 遗留持仓的手续费估算继续使用原 `BULK_TAKER_FEE_BPS` 覆盖值，默认 3.5 bps。

### Arcus / RISEx 接入说明

两家均使用公开接口，无需交易 API Key。沿用当前只读监控和人工盘口复核流程，不会自动下单。

| 交易所 | 默认吃单费率 | 资金费率字段 | 24h 成交额字段 |
| --- | --- | --- | --- |
| Arcus | 2.25 bps（0.0225%） | `nextFundingRate`，1h | `volume24hNotional` |
| RISEx | 3.0 bps（0.03%） | `current_funding_rate`，周期由接口给出 | `quote_volume_24h` |

费率按 2026-09-20 的标准账户口径设置，可用 `ARCUS_TAKER_FEE_BPS`、`RISEX_TAKER_FEE_BPS` 覆盖实际账户费用。依据：[Arcus 主网费率表](https://api.arcus.xyz/v1/feeTiers)、[RISEx 官方费率](https://docs.risechain.com/docs/risex/trading/fees)。

- Arcus 缺少预测资金费率时显示缺失，不拿已结算费率替代；RISEx 不使用已废弃的 `predicted_funding_rate`，也不把 `funding_rate_8h` 当成小时费率再次放大。
- RISEx 采集使用 `force_refresh=true` 绕过默认 5 分钟市场缓存。
- 原始币种保留映射到现有 `BTCUSDT` 等统一键；成交额使用 USD/USDC 名义金额，资金费率保留正负号与真实零值。
- Arcus 盘口按源时间戳检查新鲜度；RISEx REST 盘口不返回源时间戳，现有复核按请求完成时间检查时效。空盘口不会用标记价格伪造，接口失败会进入现有交易所错误状态。
- 更新部署后重启后端并重新构建前端。对照 `env.example` 补充两家配置即可；原 `NADO_VARIATIONAL_WECHAT_WEBHOOK` 名称继续保留，避免现有推送配置失效。

### TxFlow / QFEX / PopDEX 接入说明

三家均使用公开行情，无需 API Key，接入现有价差、资金费策略、人工盘口复核、持仓选所和通知流程。

| 交易所 | 数据与费用口径 |
| --- | --- |
| TxFlow | `perpMeta` 解析真实合约 ID；`webData2` 提供名义成交额，WS `allAssetCtxs` 提供资金费和结算时间。节点 `funding` 是百分数，除以 100 后进入内部计算。标准 taker 4.5 bps。 |
| QFEX | `/refdata`、`/md/contracts` 与 WS `market_stats`；使用 `next_funding_rate` 的小数比例、分钟制周期和秒制下一结算时间。普通账户商品/指数 5 bps、股票 10 bps，按实际账户等级覆盖。 |
| PopDEX | `/config/symbols`、分页 ticker、分页 `/market/funding-rate`；使用 `turnover24h` 名义成交额、当前小数费率、小时周期及 `nextUpdate` 毫秒结算时间。标准 taker 3.2 bps。 |

- TxFlow 在主网批量发送 BBO 订阅会遗漏部分报价，因此只订阅一次全量资金费；通过现有成交额门槛的市场使用有限并发 REST 盘口补齐买卖价。采集与人工深度复核共享进程内每秒 20 次请求预算。HTTP 429 按 `Retry-After` 进入共享冷却；缺失或无效时至少等待 1 秒，由后续扫描或复核重试，冷却不会阻塞其他交易所等待。单个盘口限流时保留本轮资金费数据，该盘口不标记为可执行，也不立即重跑整轮采集。低成交额市场仍采集行情和资金费。官方按 IP 汇总限流，同 IP 的其他程序仍可能占用额度，详见 [TxFlow 限流说明](https://docs.txflow.com/api/rate-limits)。
- QFEX 的资金费仅在接口返回的市场时段生效。按 IANA 时区处理夏令时和跨日窗口，休市窗口不计息；部分计息窗口、由休市跨入下一开市且未来费率未知、或缺失时段时，暂停收益预测和自动信号。使用交易所当前提供的时段配置，未来临时休市仍可能变化。
- 原始机会页的 24h 估算也应用资金费时段；受时段限制的路线不显示线性资金费覆盖时间。资金费策略页提供按结算窗口计算的 1/4/8/24h 情景，候选与反转提醒使用对应窗口的有效结算次数；持仓补记跳过休市及无法确认的窗口。
- 全部活跃永续均采集，过滤停牌、下架及非永续市场。仅核实的 QFEX 商品别名 `GOLD → XAU`、`SILVER → XAG` 归一化，不合并含义不同的指数、股票或报价币种。
- USD/USDC/USDT 沿用现有美元口径；CNY/KRW/JPY/SEK 合约保留原币键和标签，只与相同计价币比较，不虚报美元成交额、收益或深度容量。当前持仓账本以美元计价，QFEX 原币合约在缺失行情时也无法进入该账本。
- 空盘口、零数量档位、缺失资金费及真实零费率分别处理。盘口复核保留现有 2 秒源时间门槛，过期报价会被拒绝，不以接收时间刷新源报价。

配置见 `env.example`。升级后重启后端并重新构建前端，无数据库迁移或新增依赖。

依据：[TxFlow API](https://docs.txflow.com/api)、[TxFlow 费用](https://docs.txflow.com/trade/fees)、[QFEX 资金费](https://docs.qfex.com/qfex/funding)、[QFEX 费用](https://docs.qfex.com/qfex/fees)、[QFEX 官方 CLI 费率示例](https://github.com/QFEX-org/cli/blob/main/STRATEGIES.md)、[PopDEX 资金费](https://popdex.xyz/docs/product-docs/trading/funding)、[PopDEX 公开费率](https://api.popdex.xyz/api/v1/public/fee-rate?category=Futures&limit=100)。核实日期：2026-10-24。

## 🔹 核心功能

### 资金费策略视图

面板默认进入资金费策略，可切换回“原始机会 / 价差复核”。持仓管理与退出提醒继续保留，不自动下单。

- 支持 1/4/8/24h 持有情景，按两腿各自的下一结算时间与周期计数，拆分资金费、开仓价差、平仓价差成本和四笔吃单手续费。采用相同基础币数量对冲，收益分母为较大的一腿开仓名义金额，不是保证金。
- 假设资金费率不变，退出使用当前反向盘口；不假设价差必然回归。缺少结算时间时按 UTC 周期推算并标记。
- 分钟历史按报价有效时间加权，展示价差/小时资金费差曲线、均值、波动、正费差占比及覆盖率。断线不补数据，保留 48h；重启恢复历史，但连续达标计时重新开始。
- 默认通知条件：8h 净收益至少 20 bps、4h 历史覆盖至少 80%、连续达标 120s，并且实时深度支持计划金额。首次启动至少约 3.2h 有效历史预热；预热期间可手动复核盘口。原 `NOTIFY_MIN_*` 不再控制这类通知，冷却、时间窗口和选所白名单仍生效。
- 自动复核只检查具备深度接口的前 20 个达标方向，共享同一市场请求、并发上限 5。每条路线拿齐双边盘口后独立校验并通知，不等待其他路线的慢请求；通知仍受原有冷却和报价有效期限制。无深度接口的路线（包括当前 Variational 组合）不发送已核验资金费机会通知。
- Binance/Variational 双向组合保留原始机会推送，标明“原始机会 · 未经深度核验”，不要求资金费策略历史预热或深度达标。沿用原 `NOTIFY_MIN_*` 和 `NOTIFY_MAX_COVER_HOURS`：价差达到门槛，或负价差可在限定时间内由资金费覆盖；两种情况都要求日资金费优势和 24h 理论收益达到各自门槛，并保留做多腿结算周期不大于做空腿的限制。白名单、通知时间窗口和原冷却继续生效，其他交易所组合仍走资金费策略校验。
- 展示 1,000 / 5,000 / 10,000 USD 档位及配置的计划金额，计算开平仓四方向 VWAP 和满足净收益门槛的可见盘口容量。容量受当前返回订单簿限制，并不代表账户可用额度；报价过期后需要重新复核。
- 页面持有期切换仅影响评估与排序；自动信号使用 `FUNDING_HOLDING_HOURS`。采集继续沿用现有 REST 周期，本次未改成全交易所秒级采集。

配置见 `env.example` 的 `FUNDING_*`，计划金额和报价时效沿用 `ENTRY_CHECK_*`。新增历史库 `data/strategy.db` 与用户/持仓库分开，部署时应持久化 `data` 目录；历史预热与存储异常会影响信号可用性。更新后重启后端并重新构建前端。

接口：`GET /api/funding` 获取策略快照；`GET /api/funding/history?symbol=BTCUSDT&long_exchange=arcus&short_exchange=binance&hours=4` 查询历史与事件；`POST /api/funding/check` 接受同名路线参数及 `hours`，执行按需分档复核。接口只读行情，不产生交易。

### 持仓价格与时效

- 持仓窗口打开后立即取数，之后每 5 秒刷新；每秒递增价格年龄。超时、HTTP 错误和断网会显示提示，保留的快照仍按原报价时间过期。切换持仓筛选或手动刷新会取消旧请求，关闭窗口会停止价格轮询。
- 后端各交易所独立采集、完成后立即发布。单个交易所慢请求或策略复核不会阻止其他交易所继续更新持仓报价；请求耗时写入现有日志。每轮记账、分析、策略监控和退出检查使用同一份行情快照；旧分析结果按自身报价时间过期，后续采集不会替旧结果续期。
- Variational 普通加密货币永续持仓优先使用官方网页的公开 `/prices` WebSocket，仅订阅当前未平仓持仓的币种，不需要登录或私钥。使用 `pricing.price` 及其源 `timestamp`，不是可成交盘口复核。订阅格式依据 2026-10-28 的[官方应用脚本](https://omni.variational.io/_app/immutable/chunks/CW_TCkmp.js)核实，属于未版本化的网页协议，可能变化。
- WebSocket 的线协议使用 `funding_interval_s=3600`；这不表示实际资金费每小时结算。资金费率和真实结算周期仍读取原 REST 元数据，抓取回退不会改写已确认的订阅映射。非普通加密货币永续或缺少订阅映射的市场继续显示原行情来源及其时效。
- 尚未收到实时流时，Variational REST 价格仅按 HTTP `Age` / `Date` 估算缓存年龄，并标注“缓存估算”；这不是交易所源报价时间。缺少有效缓存元数据时显示“时效未知”。已收到实时流后，流断开或价格过期不会静默退回旧缓存；连接按退避重试，重复或乱序消息不会刷新报价时间。
- 持仓接口新增 `price_health.long/short`（状态、年龄、源时间、采集时间、时间来源）、`price_max_age_seconds` 和 `prices_available`。价格过期、缺失或时效未知时，对应 `current_price_*` 返回 `null`，`pnl.mtm_pnl` 和 `pnl.total_pnl` 返回 `null`；已累计资金费仍显示。前端有任一持仓估值不可用时，合计浮盈和合计总盈亏也显示不可用，不把缺失值当作零。
- `MARKET_STALE_SECONDS` 继续控制报价过期门槛，默认 30 秒。“策略正常”与价格状态分开显示。不新增数据库字段或依赖；之后部署时需重启后端并重新构建前端。

官方[只读 REST API](https://docs.variational.io/technical-documentation/api)仍是统计接口，其买卖报价可能缓存最多 600 秒，不能直接作为秒级价格源。

### 原有监控能力

1. **多维度价差计算**：不仅仅看最新价，更结合最佳买卖价 (Bid/Ask) 以及各所设定的单边吃单手续费 (Taker Fee) 计算净盈亏空间 (Net Spread)。
2. **资金费率对齐**：各所资金费结算频率不同（1h / 4h / 8h 等），监控器内部自动折算为**统一的年化收益或 8h 基准值**，确保费率对比 100% 数学严谨。
3. **僵尸代币/假同名过滤 (MAX_PRICE_DEVIATION)**：如果两家交易所同名代币价格差异离谱（例如大于 15%），监控器会自动判定它们不是同一个标的（即发错网络或恶意空投的假币），直接跳过预警，防止资金损失。
4. **企业微信告警**：用官方群机器人 Webhook 接收通知，可在配置中调整触发阈值。
5. **监控面板 (Dashboard)**：在浏览器查看套利机会和持仓。修改 `exchange_configs.json` 后重启服务生效。

## 🔹 快速开始

### 1. 配置环境变量

复制 `env.example` 为 `.env`，再修改里面的 webhook、登录密码和阈值：

```bash
cp env.example .env
nano .env

# 如果 .env 是从 Windows 复制到 Linux，先清理 Windows 换行符
sed -i 's/\r$//' .env
```

至少建议修改：

```ini
NADO_VARIATIONAL_WECHAT_WEBHOOK=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key
POSITION_USER=admin
POSITION_PASS=请改成强密码
ARBITRAGE_SCAN_INTERVAL=10
DASHBOARD_MAX_COVER_HOURS=24
NOTIFY_MAX_COVER_HOURS=24
```

### 2. VPS 安装 / 升级 Node.js 和 npm

Web 面板是 Vite 前端，需要 Node.js 20+。如果 VPS 上是 Node 12/14，构建时可能报：

```text
SyntaxError: Unexpected reserved word
```

先查看版本：

```bash
node -v
npm -v
```

推荐安装 Node.js 20：

```bash
sudo apt update
sudo apt install -y curl ca-certificates
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs
```

如果安装时报 `libnode-dev` 或旧版 `nodejs` 文件冲突，先清理旧包：

```bash
sudo apt remove -y libnode-dev nodejs npm
sudo apt autoremove -y
sudo apt --fix-broken install -y

curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash -
sudo apt install -y nodejs
```

如果仍然被 `libnode-dev` 卡住，再强制移除冲突包：

```bash
sudo dpkg -r --force-depends libnode-dev
sudo apt --fix-broken install -y
sudo apt install -y nodejs
```

确认版本：

```bash
node -v
npm -v
```

正常应看到 `node` 为 `v20.x`，并且 `npm` 可以正常输出版本。

### 3. 构建 Web 面板

`dashboard/dist` 是构建产物，不会随 git 仓库提交。首次部署或前端代码更新后，需要构建一次：

```bash
cd /home/ubuntu/var-arbitrage/dashboard
rm -rf node_modules
npm ci
npm run build
```

说明：

- `npm ci` 会按 `package-lock.json` 安装依赖，适合服务器部署。
- `npm audit` 提示可以先忽略，不要直接执行 `npm audit fix`，避免自动改依赖版本。
- 新版 `start.sh` 会在缺少 `dashboard/dist/index.html` 或前端源码更新后自动构建面板。

### 4. 启动服务

```bash
cd /home/ubuntu/var-arbitrage
source .venv/bin/activate
pip install -r requirements.txt
./start.sh
```

默认会在 `http://服务器公网IP:8011` 提供 API 和 Web 面板。

本地开发时，先在 `127.0.0.1:8011` 启动 API，再到 `dashboard/` 运行 `npm run dev`。Vite 会将面板的 `/api` 请求转发到本机后端。

首次启用持仓管理时，在 `.env` 中为 `POSITION_USER` 设置自己的 `POSITION_PASS`。已有管理员如果仍使用旧版默认密码，可配置该管理员的用户名及新密码，再重启服务完成替换。持仓管理使用同源请求，刷新页面后需要重新登录。
如果浏览器只看到 `{"detail":"Not Found"}`，通常是前端还没有构建成功，请检查：

```bash
ls -la dashboard/dist
tail -100 logs/api.log
```

## 🔹 系统参数详解

- **`MAX_PRICE_DEVIATION_PCT` (新增防坑功能)**：如果在 Binance 上某币 10 块，但在另一个小 DEX 上才 1 块，普通监控器会报 900% 极品差价套利。开启它后（默认15%），当两边差价大于 15% 直接判定是同名山寨币而忽略。
- **`HYPERLIQUID_HTTP_TIMEOUT`**：设置对 Hyperliquid REST 节点的请求超时等待。
- **Taker Fee (吃单手续费设为零或不设的情况)**：很多 DEX 以 0 gas 或者限免 Taker 费作为宣传。如果你发现在某所需要付出 Taker 成本，请在 `config.py` 中的 `taker_bps` 进行精准修改（例如 Binance 默认是 5.0 bps）。

## 🔹 目录结构说明

- `api.py`: FastAPI Web 服务入口，承载 Dashboard 的静态资源和 WebSocket 连接。
- `analyzer.py`: **核心套利引擎**。两两枚举各所币种，包含严格的流动性过滤 (`min_volume_usd`) 和防假币碰撞过滤 (`max_price_deviation_pct`)。
- `config.py`: **交易所大全集**。各个交易所独立的数据转换模型（Endpoint 配置、默认费率等），在此可开关。
- `collectors/`: **异构数据抓取层**。比如 `hyperliquid.py`、`binance.py`，全部继承 `MarketCollector` 以抹平各 API 协议差异（REST, GraphQL, 网页抓取解析等）。
- `dashboard/`: WebUI 纯静态前端文件（HTML, JS, CSS）。
- `tests/` 存放后端 Python 测试，新增 `test_*.py` 文件也放在这里。在仓库根目录运行 `python -m unittest discover -s tests`。

## 🔹 免责声明
加密货币衍生品交易具有极大风险。此服务提供的所有 "Spread（差价）" 和 "Funding Rate（资金费）" 均基于当下接口返回快照估算，网络延迟和吃单深度的不足都可能导致真实交易滑点远大于预期。请小资金测试确然后才用。
