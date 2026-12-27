# OKX 策略监控 & 模拟交易系统

14币种 DMI+StochRSI 多空评分 + 1H SuperTrend 入场 + 四维关键区间止盈，PushPlus 推送 + 自动模拟交易。

## 项目结构

```
okx-monitor/
├── strategy_engine.py           # 🆕 策略执行引擎（扫描+信号+下单+推送）
├── KEY_ZONE_THEORY.md           # 🆕 关键区间识别理论文档
├── monitor/                     # 实时监控提醒
│   └── okx_monitor.py           #   每15min扫描 → 微信推送
├── analysis/                    # 历史数据分析
│   ├── backtest.py              #   回测引擎
│   ├── analyze_trades.py        #   交易记录分析
│   └── build_viewer.py          #   数据查看器
├── strategy/                    # 策略脚本
│   ├── strategy_a_srsi_cci.pine #   策略A: 精准狙击
│   ├── strategy_b_bb.pine       #   策略B: 趋势跟踪
│   └── strategy_c_ema.pine      #   策略C: EMA趋势
├── shared/                      # 共享函数库
│   └── indicators.py            #   DMI/ADX · StochRSI · ATR · 评分
├── .github/workflows/           # CI: 每15分钟自动扫描
├── okx_data/                    # 数据文件（gitignored）
└── SYMBOLS.txt                  # 监控品种列表
```

## 策略执行引擎

### 评分规则

```
方向分: 1H=1, 4H=2, 1D=3        （权重递增，日线最重）
满分: DMI 1+2+3=6 + SRSI 1+2+3=6 = 12分
预警阈值: ≥9分（12分的75%）
```

| 层级 | 规则 | 分值 |
|------|------|------|
| DMI方向 | 1H=多 | +1多 |
| | 4H=多 | +2多 |
| | 1D=多 | +3多 |
| StochRSI超卖(多信号) | 1H/4H < 20 | +1/+2多 |
| | 1D < 20 | +3多 |
| | 1D 20~30 | +1多 |
| StochRSI超买(空信号) | 1H/4H > 80 | +1/+2空 |
| | 1D > 80 | +3空 |
| | 1D 70~80 | +1空 |

### 入场规则

```
高分预警（多/空 ≥9分）
  + 价格在1H SuperTrend(10,1)线 ±0.5%内 → 入场
```

### 止损止盈

| 项目 | 规则 |
|------|------|
| 止损 | 2× 1H ATR(14) |
| 仓位 | 固定止损 = 总权益 2%（仓位大小动态计算） |
| 止盈 | 四维关键阻力/支撑区间 |

### 关键区间识别（四维评估）

| 维度 | 权重 | 说明 |
|------|------|------|
| 触及次数 | 40% | 历史摆动点在此区间反复出现 |
| 触及质量 | 25% | 每次触及后反转幅度 / ATR |
| 时间跨度 | 20% | 区间跨越K线数量 |
| 价格戏剧性 | 15% | 大K线/长影线→有战斗痕迹 |

自适应聚类半径：低价币 ATR×1.5，高价币 ATR×0.8

### 止盈重扫决策

到达止盈目标后重新扫描评分：

| 重扫结果 | 操作 |
|---------|------|
| 入场分 < 反向分 | 全部平仓 |
| 强势（ratio > 1.5） | 止损移至保本 + 移动止盈 |
| 多空均衡 | 平仓一半，剩余移保本 |

## 推送通知

每次扫描后通过 **PushPlus** 推送 HTML 报表到微信：

```
📊 OKX 策略扫描
├── 高分预警（≥9分） — 价格/ATR/SRSI/ST位/入场条件详情
├── 多空评分表 — 14币种 DMI1H/4H/1D + SRSI + 多/空分
└── 关键区间表 — 阻力/支撑中心价 + 触及次数 + 强度评分
```

去重规则：同币种+同方向 2 小时内不重复推送预警。

## 监控品种

见 `SYMBOLS.txt`（14币种 U本位永续合约）

## 快速开始

```bash
# 安装依赖
pip install requests

# 配置 PushPlus Token（可选，不配也能本地跑）
echo "your_token" > .pushplus_token

# 干跑扫描（仅查看，不交易）
python strategy_engine.py --dry-run

# 实际执行（会通过 OKX CLI 下单）
python strategy_engine.py

# 持续监控模式
python strategy_engine.py --loop --interval 900
```

## 部署

### GitHub Actions（主力 24/7）

- 仓库: `YYYcjj/okx-monitor`
- Cron: `*/15 * * * *` UTC（每15分钟）
- Secrets: `PUSHPLUS_TOKEN`

## 通知渠道

- **PushPlus**: [pushplus.plus](https://www.pushplus.plus) — 微信扫码，免费200条/天


## 消息面雷达（2026-12-25 新增）

- 页面：<https://yyycjj.github.io/okx-monitor/intel.html>
- 代码：`intel.html` / `intel.js` / `intel.css` / `intel-base.css`
- 数据：`build_news_data.py` → `intel_data.json`（7个RSS源 + Alternative.me FNG + Forex Factory本周日历）
- 更新：已接入 `trend-watch.yml` 的 charts job；每次TrendWatch跑完会重新构建并发布到 gh-pages
- gh-pages 发布时保留原 `index.html` 与 `charts.html`；其他两个也保留 `intel.*` 文件，避免互相覆盖
- 页面在GitHub Pages读 `intel_data.json`；在本机 `127.0.0.1:8765/intel.html` 读动态 `/api/intel`
- 关键词标注只是粗筛，不核验真伪；本页只做消息面推荐
- 新增“新闻候选榜”：按新鲜度、催化类别、标题极性、来源多样性打分；风险/黑客扣分；单来源或只有1条新闻不构成候选。分数只是新闻证据强度，不是收益预测。
- 情绪指数越低，页面自动背景越偏防守；当前显示为“防守”。

### 推荐优先改版（2026-12-25 晚）

- 页面顶部只显示 **3 条今日推荐**，每条两项新闻理由和新闻强度分
- 新闻流列表、筛选、搜索已隐藏（数据仍在 `intel_data.json` 里，页面不再展开）
- 保留大环境：恐惧贪婪指数、自动背景（防守/中性/偏进攻）、宏观日历
- 新闻流已隐藏；本页不再显示技术面提醒（技术面另做一个页面）

### 技术面页只显示前5（2026-12-25）

- `charts.html` 仍按旧七门排序，但列表最多显示前5张卡，页头改为「技术面推荐·前5」。
- 目标、指标门等计算口径未改；只是界面只展示排名前5。

### 技术面切换 v2（2026-12-25）

- `charts.html` 改为 v2 技术面 Top5：方向门（1d HH/HL + 1d收盘>MA50 + 4h HH/HL）、4h 多swing区、1h回踩/确认。
- 分数=方向门50+1h同向20+离4h区≤2%15+1h确认15；只显示前5。旧七门的 ADX/SRSI 不参与。
- `build_chart_data.py` 为4h区取500根4h（OKX API单页300根，已加after游标分页）；只保留最近90根用于画图体积。
- 旧七门页备份在 `charts/charts_legacy.html`，不发布。新增 `v2_metrics.py`。

- 新闻页顶部「数据查看器」入口已换成「技术面 Top5 →」；技术面页顶部保留「消息面雷达 →」。两页互通，不再从新闻页跳到旧数据查看器。

### 推荐币 → 回放/模拟 深链（2026-12-26）

- 消息面 Top3、技术面 Top5 的币名/卡片下方可点「回放模拟」，打开本机 `MTF REPLAY` 并自动切到该币。
- URL 约定：`http://127.0.0.1:8765/?symbol=ENAUSDT&sim=1`。`symbol` 可写 `ENA` / `ENAUSDT` / `ENA-USDT-SWAP`。
- 回放页载入后提示“点底部 做多/做空 开始模拟，按 X 平仓”，不自动开仓。
- GitHub Pages 端内嵌本地回放币种白名单（178个）判断是否可点；未收录的币显示“本地回放未收录”而不是坏链。
- 为了让技术面 Top5 全可回放，本地 `mtf/` 补齐了 OKX 合约历史（原有107个Binance现货 + 71个OKX合约，共178个；15m/1h/4h/1d各1000根，15m从2026-12-15起）。脚本 `mtf-replay/sync_okx_missing.py`。


### 2026-12-26：技术面改为前3，页面精简

- `charts.html` 只显示 v2 技术面排名前3（不再5个）；页面宽度和卡片间距收紧。
- 推荐卡片中的回放按钮改成小号「回放模拟 →」；币名仍是可点链接。
- 消息面页的链接文字同步改成「技术面 Top3 →」。

### 2026-12-26：消息面/技术面互相显示判断

- 消息面候选卡：每条理由加 `利好/利空/中性 · 长期/短期/未定` 标签；卡片汇总利好/利空数与长期/短期数。
- 消息面候选卡同时读取 `charts_data.json`，显示该币的 v2 方向、阶段、分数、1d/4h/1h 和距4h区。
- 技术面 Top3 卡读取 `intel_data.json`，显示该币消息面是偏利好/偏利空、多少条新闻及长期/短期分布；没有覆盖则标「消息面：未覆盖」。
- 利好/利空仍来自标题关键词，长期/短期按事件性关键词粗分，均不等于确定结论。

### 2026-12-26：统一总览页（根路径）

- 新增根 `index.html`：「消息面 Top3」和「v2 技术面 Top3」两个板块在同一页，各自通过 iframe 嵌入，仍可单独打开 `intel.html` / `charts.html`。
- 顶部跳转到两个板块；子页加 `?embed=1` 时隐藏自身顶部栏。
- `trend-watch` 发布时改为把 main 的 `index.html` 复制到 gh-pages；`refresh-viewer` / `monitor-schedule` 不再覆盖 root，旧数据查看器仅另存 `viewer.html`。

### 2026-12-26 21:00：两个独立分页面，去掉大标题

- 根 `index.html` 改回极简入口：只放「消息面 Top3」和「v2 技术面 Top3」两个页面入口，不再同页 iframe 合并。
- `intel.html` 删除顶部的大标题 hero；新闻源数量移到顶部状态行；筛选与分数说明折叠。
- `charts.html` 删除顶部大标题 hero 和规则胶囊条；扫描范围收成一行；评分/状态说明折叠。
- 本地回放补齐 GRT/IRYS（15m/1h/4h/1d），当前 180 个本地回放品种；静态页的白名单同步更新。


### 2026-12-26 21:30：主页改为消息面

- 根 `index.html` 直接使用消息面页面，不再是入口选择页。
- 消息面顶部只保留：刷新、技术面 Top3 →；不再有「总览」。
- 技术面页顶部只保留一个「消息面雷达 →」链接到首页。


### 2026-12-26 21:45：技术面只看热门币种前50

- `build_chart_data.py` 的 `SCAN_TOP` 改为50。严格取 OKX USDT永续加密币（`instCategory=1`）按24h USDT成交额(volCcy24h×last)排序的前50；剔除代币化股票/商品/法币，不再自动加入固定监控/当日已推送的场外币。
- `charts_data.json` 加 `universe` 元数据；页面扫描范围显示「热门Top50 · N个通过」，说明里写明口径。


### 2026-12-27：技术面剔除价格小数位超过6位的币

- 在热门前50里再剔除 last 价格小数位 >6 的币（当前如 PEPE 0.0000038783）。
- `build_chart_data.py` 增加 `MAX_PRICE_DECIMALS=6`；`universe` 元数据标明 max_price_decimals。

### 2026-12-27：回放数据改用 OKX 热门Top50

- 回放本地数据采用与 v2 技术面相同的 OKX USDT永续数据：热门Top50（价格小数位>6剔除后48个）的15m/1h/4h/1d全部重拉；15m 9000根、1h 2500根、4h 700根、1d 150根。
- 原有 Binance 文件备份在工作区 `mtf_binance_backup_20261227/`；回放品种数187。
- `REPLAY_SYMBOLS` 白名单同步更新到187，LIT/ONDO/TAO 等当前Top3现在都可从技术面/消息面直接进入回放。

### 2026-12-27 14：推荐输出优化

- 技术面同分不再按字母顺序假装第1/2/3：改为显示「并列 #1」，同分顺序不代表优先级。
- 技术面顶部新增「今日共振」结论：只有消息面Top3与技术面已确认信号且方向一致才算共振；当前无共振会写「今日无共振 · v2确认信号0 · 下方Top3仅为观察候选」。
- 技术面顶部新增已确认信号条（有信号才显示）；消息面页也显示同一条共振结论。
- 当前消息面/技术面都明确提示：未确认者只是观察，不是可执行推荐。
