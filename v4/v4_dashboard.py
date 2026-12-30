#!/usr/bin/env python3
"""VPS 端 v4 交易看板：直接读 OKX 账户 + 行情，生成 dashboard.html；若配置了 GH_TOKEN 则推送到
GitHub main 的 dashboard.html（随后 trend-watch 的 gh-pages 发布会带上它：
https://yyycjj.github.io/okx-monitor/dashboard.html）。

配置：在 /opt/v4/v4_keys.env 里加一行  GH_TOKEN=github_pat_xxx （fine-grained，仅 okx-monitor，Contents 读写）
定时：crontab 每小时 :05 跑一次（在整点 :00:08 扫描之后）。
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import v4_exec as X

core = X.core
OUT = Path("/opt/v4/dashboard.html")
REPO = "YYYcjj/okx-monitor"
PATH = "dashboard.html"

TEMPLATE = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>v4 交易看板 · 实盘</title>
<style>
:root{--bg:#0b0f17;--panel:#121826;--panel2:#0f1522;--line:#1f2937;--line2:#243040;--txt:#e5e7eb;--mut:#8b97a8;--dim:#64748b;
--up:#22c55e;--down:#f0435a;--blue:#3b82f6;--amber:#f59e0b;--purple:#a78bfa;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}html,body{margin:0;padding:0;background:var(--bg);color:var(--txt);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Helvetica Neue",Arial,sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--blue);text-decoration:none}
.wrap{max-width:1180px;margin:0 auto;padding:14px 14px 60px}
.top{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:4px 2px 12px}
.brand{display:flex;align-items:center;gap:10px}
.logo{width:30px;height:30px;border-radius:8px;background:linear-gradient(135deg,#3b82f6,#a78bfa);display:flex;align-items:center;justify-content:center;font-weight:800;font-size:13px;color:#fff}
.brand h1{font-size:16px;margin:0;font-weight:700;letter-spacing:.3px}
.brand small{display:block;color:var(--mut);font-weight:500;font-size:11px;margin-top:2px}
.badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--mut);background:var(--panel);border:1px solid var(--line);border-radius:999px;padding:5px 11px}
.dot{width:7px;height:7px;border-radius:50%;background:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.15)}
.dot.gray{background:#64748b;box-shadow:none}
.tabs{display:flex;gap:6px;background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:4px;margin:6px 0 14px;overflow:auto}
.tabs button{flex:1;min-width:86px;white-space:nowrap;background:transparent;border:0;color:var(--mut);font-size:13px;font-weight:600;padding:8px 10px;border-radius:9px;cursor:pointer}
.tabs button.on{background:#1c2740;color:#fff;box-shadow:inset 0 0 0 1px var(--line2)}
.grid{display:grid;gap:10px}
.g4{grid-template-columns:repeat(4,1fr)}
.g3{grid-template-columns:repeat(3,1fr)}
.g2{grid-template-columns:repeat(2,1fr)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:13px 14px}
.card .k{font-size:12px;color:var(--mut)}
.card .v{font-size:22px;font-weight:750;margin-top:5px;font-variant-numeric:tabular-nums;letter-spacing:.2px}
.card .s{font-size:11.5px;color:var(--dim);margin-top:4px}
.up{color:var(--up)!important}.down{color:var(--down)!important}.mut{color:var(--mut)!important}.dim{color:var(--dim)!important}
h2{font-size:13.5px;margin:18px 0 8px;color:#cbd5e1;font-weight:700;display:flex;align-items:center;gap:8px}
h2 .bar{width:3px;height:13px;background:var(--blue);border-radius:2px;display:inline-block}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{color:var(--mut);font-weight:600;text-align:left;padding:8px 6px;border-bottom:1px solid var(--line);white-space:nowrap;font-size:11.5px}
td{padding:9px 6px;border-bottom:1px solid #182131;font-variant-numeric:tabular-nums;white-space:nowrap}
tr:last-child td{border-bottom:0}
.num{text-align:right}
.tag{display:inline-block;font-size:11px;padding:2px 8px;border-radius:6px;font-weight:650;border:1px solid transparent;line-height:1.5}
.tag.long{background:rgba(34,197,94,.12);color:#4ade80;border-color:rgba(34,197,94,.25)}
.tag.short{background:rgba(240,67,90,.12);color:#ff8090;border-color:rgba(240,67,90,.28)}
.tag.off{background:#1a2233;color:#7c8aa0;border-color:#243044}
.tag.warn{background:rgba(245,158,11,.12);color:#fbbf24;border-color:rgba(245,158,11,.25)}
.tag.b{background:rgba(59,130,246,.12);color:#93c5fd;border-color:rgba(59,130,246,.25)}
.coins{display:grid;grid-template-columns:repeat(auto-fill,minmax(255px,1fr));gap:10px}
.coin{background:var(--panel);border:1px solid var(--line);border-radius:13px;padding:12px 12px 10px}
.coin.hot{border-color:rgba(59,130,246,.45);box-shadow:0 0 0 1px rgba(59,130,246,.12) inset}
.coin .hd{display:flex;justify-content:space-between;align-items:baseline}
.coin .sym{font-weight:750;font-size:14.5px}
.coin .px{font-family:var(--mono);font-size:13px}
.coin .chg{font-size:12px;font-weight:650;margin-left:6px}
.coin .meta{display:flex;gap:8px;flex-wrap:wrap;margin-top:6px;font-size:11px;color:var(--mut)}
.cond{display:grid;grid-template-columns:1fr;gap:5px;margin-top:8px;font-size:11.5px;color:var(--mut)}
.cond>div{display:flex;flex-wrap:wrap;gap:4px;align-items:center;line-height:1.6}
.cond b{min-width:30px}
.cond b{color:#cbd5e1}
.chip{font-size:10.5px;padding:1px 6px;border-radius:5px;background:#1a2334;color:#93a4bb;display:inline-block;margin-right:4px}
.chip.ok{background:rgba(34,197,94,.12);color:#86efac}
.chip.no{background:#1a2233;color:#64748b}
.rule{font-size:12.5px;color:#b6c2d2;line-height:1.85}
.rule code{font-family:var(--mono);background:#1a2334;padding:1px 6px;border-radius:5px;color:#cfe0f5;font-size:11.5px}
.kv{display:grid;grid-template-columns:112px 1fr;gap:6px 12px;font-size:12.5px;line-height:1.7}
.kv .k{color:var(--mut)}
.foot{margin-top:22px;color:var(--dim);font-size:11px;line-height:1.8}
.empty{padding:18px;text-align:center;color:var(--dim);font-size:12.5px;border:1px dashed #263247;border-radius:12px}
.log{font-family:var(--mono);font-size:11px;color:#93a4bb;overflow:auto;white-space:pre-wrap;word-break:break-all;line-height:1.7;background:#0d1320;border:1px solid var(--line);border-radius:10px;padding:10px}
.hide{display:none}
@media (max-width:860px){.g4{grid-template-columns:repeat(2,1fr)}.g3{grid-template-columns:repeat(2,1fr)}}
@media (max-width:560px){.wrap{padding:10px 10px 50px}.g4{grid-template-columns:repeat(2,1fr)}.g3,.g2{grid-template-columns:1fr}.card .v{font-size:19px}.brand h1{font-size:14.5px}}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="brand">
      <div class="logo">v4</div>
      <div><h1>v4 交易看板 <span class="mut" style="font-weight:500;font-size:12px">· 实盘 · OKX 永续</span></h1>
      <small id="subline">数据快照 —</small></div>
    </div>
    <div class="badge"><span class="dot"></span>运行中 · 腾讯云轻量（中国香港）</div>
  </div>

  <div class="tabs" id="tabs">
    <button data-t="ov" class="on">概览</button>
    <button data-t="sig">信号面板</button>
    <button data-t="rule">规则与回测</button>
    <button data-t="log">运行日志</button>
  </div>

  <!-- ========== 概览 ========== -->
  <div id="page-ov">
    <div class="grid g4" id="stats"></div>

    <h2><span class="bar"></span>当前持仓</h2>
    <div id="posbox"></div>

    <h2><span class="bar"></span>过方向门的币（最新收盘 1h 状态）</h2>
    <div id="watch" class="grid g3"></div>

    <h2><span class="bar"></span>系统事件 / 今日交易</h2>
    <div id="events"></div>

    <h2><span class="bar"></span>说明</h2>
    <div class="card rule">
      · 本看板显示的是 <b>v4 策略实盘执行账户</b>（你的 OKX 账户，自动下单）；「系统持仓」只算程序开的仓，不包含你手动开的仓。<br/>
      · 扫描：每小时整点后 <code>8 秒</code> 起尝试（最多 4 次兜底），11 币并行拉数据 → 满足条件即在 1h 收盘后约 10–15 秒市价入场。<br/>
      · 入场同时挂交易所条件止损（2×ATR / 最多 2%）；离场为连续 2 根 1h 收盘破结构∓1.5×ATR。<br/>
      · 浮盈达 <code>3.5R</code> 后止损上移至入场价 <code>+0.4R</code>（锁利，只上调一次；前 20 笔实盘验证）。
    </div>
  </div>

  <!-- ========== 信号面板 ========== -->
  <div id="page-sig" class="hide">
    <div class="card" style="margin-bottom:10px">
      <div class="rule">
        <b>信号面板</b>：每币最新已收盘 1h K 线的 v4 状态。方向门 = 1d HH/HL + 1d 收盘>MA50 + 4h HH/HL 三者同向；
        结构（1h 确认K）：收盘破前高 H（或前低 L）+ 实体≥40% + 收盘靠边 1/3；回踩深度 = (H−回调低点)/ATR14(1h)，须在 <code>1.2–2.4</code>；
        量能比 = 确认K成交量 / 前20根1h均量，须 ≥ <code>0.9</code>。四项全过 = 信号。
      </div>
    </div>
    <div class="coins" id="coins"></div>
  </div>

  <!-- ========== 规则与回测 ========== -->
  <div id="page-rule" class="hide">
    <h2><span class="bar"></span>v4 策略规则（当前实盘）</h2>
    <div class="card kv">
      <div class="k">方向门</div><div>1d HH+HL（摆动确认）+ 1d 收盘 &gt; MA50 + 4h HH+HL，三者同向</div>
      <div class="k">位置</div><div>4h 多触及区（近年 500 根 4h、聚类 tol 0.75×ATR、≥2 端点、间隔≥8、缓冲 0.25×ATR）</div>
      <div class="k">时机</div><div>1h 回踩不破前低（≤20 根）后，确认 K 收盘破 H（实体≥40%、收盘在 1/3 边）</div>
      <div class="k">过滤</div><div>回踩深度 <b>1.2–2.4 × ATR14(1h)</b>；确认 K 量能 ≥ <b>0.9×</b> 前 20 根 1h 均量</div>
      <div class="k">入场</div><div>确认 K 收盘后 <b>下一根 1h 开盘</b>市价入场（实盘整点后约 10–15 秒下单）</div>
      <div class="k">止损</div><div>入场价 ∓ min(2×ATR14(1h), <b>2%</b>)；入场时同时挂交易所条件止损单（断线也生效）</div>
      <div class="k">离场</div><div>连续 2 根 1h 收盘破 最近结构位 ∓1.5×ATR → 撤挂单市价平仓（无固定止盈、无时间上限）</div>
      <div class="k">锁利</div><div>已收盘 1h 浮盈达 <b>3.5R</b> → 撤旧条件止损、改挂入场价 <b>+0.4R</b>（只上调一次，前 20 笔实盘验证）</div>
      <div class="k">仓位</div><div>单笔止损目标 = <b>总账户权益 1.5%</b>（宽止损单实际 1.5%、窄止损单被 1.2× 名义上限托住 ≤1.2%）；名义 = 1.5%权益 ÷ 止损距离%；逐仓杠杆 2–6x；每笔保证金 ≤ 总权益/5；同时持仓 ≤ <b>5</b> 单</div>
      <div class="k">标的</div><div>11 币：BTC · ETH · SOL · ZEC · XRP · NEAR · TRX · LINK · SUI · ENA · DOGE（OKX USDT 永续）</div>
    </div>

    <h2><span class="bar"></span>回测参考（样本内，不代表未来）</h2>
    <div class="grid g3">
      <div class="card"><div class="k">v4 · 7 币 · 2022-06→2026-12</div><div class="v">+268.0%</div><div class="s">287 笔 · 胜率 25.4% · PF 2.97 · 最大回撤 −14.36% · 1x 名义逐币复利</div></div>
      <div class="card"><div class="k">11 币 · 现规则（风险1.5% + 2% + 锁利）</div><div class="v">3,754,793 U</div><div class="s">起始 180.86 → 最大回撤 −41.6% · 胜率 27.6% · 2024/2025/2026 均高于 3% 风险</div></div>
      <div class="card"><div class="k">11 币 · 对照（风险3% + 2% + 锁利）</div><div class="v">629,398 U</div><div class="s">起始 180.86 → 最大回撤 −62.3% · 胜率 27.6%（旧配置）</div></div>
      <div class="card"><div class="k">11 币 · 对照（风险3% + 2% 无锁利）</div><div class="v">475,570 U</div><div class="s">起始 180.86 → 最大回撤 −66.0% · 胜率 22.3%</div></div>
    </div>
    <div class="card rule" style="margin-top:10px">
      风险提示：以上全是<b>样本内</b>回测（含极端大单，如单笔 +96.9R），实盘会遇到滑点/手续费/资金费、连亏（25% 胜率下 10 连亏约 −26%）与深回撤（−50%~−70% 量级）。当前实盘刚开始，尚无成交样本，别把回测当收益承诺。
    </div>
  </div>

  <!-- ========== 运行日志 ========== -->
  <div id="page-log" class="hide">
    <h2><span class="bar"></span>运行状态</h2>
    <div id="health" class="grid g4"></div>
    <h2><span class="bar"></span>最近日志（/opt/v4/exec.log）</h2>
    <div class="log" id="logbox"></div>
  </div>

  <div class="foot">
    数据快照：<span id="gen"></span>（北京时间） · 由 <code>dashboard/build_dashboard.py</code> 从腾讯云 VPS 拉取生成 · 页面自包含，可离线打开<br/>
    交易有风险，历史回测不代表未来收益；本页仅展示，不构成投资建议。
  </div>
</div>

<script>
const DATA = __DATA_JSON__;
const $ = (id) => document.getElementById(id);
const fmt = (x, d = 2) => (x === null || x === undefined || !isFinite(x)) ? '—' : Number(x).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const fmtP = (x) => { if (x === null || x === undefined) return '—'; const a = Math.abs(x); const d = a >= 1000 ? 1 : a >= 100 ? 2 : a >= 1 ? 3 : a >= 0.01 ? 4 : 6; return Number(x).toLocaleString('en-US', {maximumFractionDigits: d}); };
const pct = (x) => (x === null || x === undefined) ? '—' : (x >= 0 ? '+' : '') + x.toFixed(2) + '%';
const cls = (x) => x > 0 ? 'up' : x < 0 ? 'down' : 'mut';
const esc = (s) => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

function render(){
  const d = DATA;
  $('gen').textContent = d.generated; $('subline').textContent = '数据快照 ' + d.generated + ' CST · 11 币 · v4 实盘';
  const sysPos = (d.positions || []).length;
  const openSlots = Math.max(0, 5 - sysPos);
  const chg = d.totalEq - 180.86;
  // stats
  $('stats').innerHTML = `
    <div class="card"><div class="k">账户权益 (totalEq)</div><div class="v">${fmt(d.totalEq)} <span style="font-size:12px" class="mut">USDT</span></div><div class="s">初始 180.86 · 变化 <span class="${cls(chg)}">${chg >= 0 ? '+' : ''}${fmt(chg)} (${pct(chg / 180.86 * 100)})</span></div></div>
    <div class="card"><div class="k">可用保证金</div><div class="v">${fmt(d.avail)} <span style="font-size:12px" class="mut">USDT</span></div><div class="s">每笔保证金预算 ≈ ${fmt(d.totalEq / 5)} U（总权益/5）</div></div>
    <div class="card"><div class="k">持仓（系统 / 上限 5）</div><div class="v">${sysPos} <span style="font-size:13px" class="mut">/ 5</span></div><div class="s">${sysPos === 0 ? '空仓 · 5 个仓位额度可用' : '有持仓，见下表'}</div></div>
    <div class="card"><div class="k">系统交易事件</div><div class="v">${(d.events || []).length} <span style="font-size:12px" class="mut">条</span></div><div class="s">${(d.events || []).length === 0 ? '尚未开过仓（等待 v4 确认信号）' : '见下方事件列表'}</div></div>`;
  // positions
  if (!d.positions || !d.positions.length) {
    $('posbox').innerHTML = '<div class="empty">当前账户无任何持仓（程序 0 单；此前手动 ETH 多单也已不在）</div>';
  } else {
    let h = '<div class="card" style="padding:6px 10px"><table><thead><tr><th>合约</th><th>方向</th><th class="num">张数</th><th class="num">开仓价</th><th class="num">杠杆</th><th class="num">保证金</th><th class="num">强平价</th><th class="num">浮盈亏</th></tr></thead><tbody>';
    for (const p of d.positions) h += `<tr><td><b>${esc(p.instId)}</b></td><td>${p.posSide === 'long' ? '<span class="tag long">多</span>' : '<span class="tag short">空</span>'}</td><td class="num">${p.pos}</td><td class="num">${fmtP(p.avgPx)}</td><td class="num">${p.lever}x ${p.mgnMode}</td><td class="num">${fmt(p.margin)}</td><td class="num">${fmtP(p.liqPx)}</td><td class="num ${cls(+p.upl)}">${fmt(p.upl)}</td></tr>`;
    h += '</tbody></table></div>';
    $('posbox').innerHTML = h;
  }
  // watch (gate != 0)
  const keys = Object.keys(d.coins);
  const watchKeys = keys.filter(k => d.coins[k].gate !== 0);
  if (!watchKeys.length) $('watch').innerHTML = '<div class="empty">11 币均未通过方向门</div>';
  else $('watch').innerHTML = watchKeys.map(k => { const c = d.coins[k]; const L = c.long, S = c.short; const g = c.gate === 1 ? 'long' : 'short'; const sd = g === 'long' ? L : S;
      return `<div class="card"><div class="row" style="justify-content:space-between"><b>${k}/USDT</b><span class="tag ${g}">方向门：${g === 'long' ? '多' : '空'}</span></div>
      <div style="margin-top:6px"><span class="mono" style="font-family:var(--mono)">${fmtP(c.price)}</span> <span class="${cls(c.chg24h)}" style="font-size:12px;font-weight:650">${pct(c.chg24h)}</span></div>
      <div class="meta"><span>ATR ${c.atr_pct.toFixed(2)}%</span><span>结构 <span class="chip ${sd.loc ? 'ok' : 'no'}">${sd.loc ? '在区' : '未在区'}</span></span><span>量能 <span class="chip ${(sd.vol_ratio ?? 0) >= 0.9 ? 'ok' : 'no'}">${sd.vol_ratio == null ? '—' : sd.vol_ratio.toFixed(2)}</span></span><span>信号 <span class="chip ${sd.signal ? 'ok' : 'no'}">${sd.signal ? '确认' : '未确认'}</span></span></div></div>`; }).join('');
  // events
  if (!d.events || !d.events.length) {
    $('events').innerHTML = '<div class="empty">今日无开仓/平仓事件 · 系统在等待 v4 的「方向门 + 4h 区 + 1h 确认 + 深度 1.2–2.4×ATR + 量能 ≥0.9×」条件同时满足</div>';
  } else {
    let h = '<div class="card" style="padding:6px 10px"><table><thead><tr><th>时间</th><th>币</th><th>类型</th><th>方向</th><th class="num">价格</th><th class="num">名义</th><th class="num">盈亏</th></tr></thead><tbody>';
    for (const e of d.events.slice().reverse()) h += `<tr><td>${esc(e.ts || '')}</td><td><b>${esc(e.coin || '')}</b></td><td>${e.type === 'entry' ? '<span class="tag b">开仓</span>' : e.type === 'lock' ? '<span class="tag b">锁利</span>' : '<span class="tag warn">平仓</span>'}</td><td>${(e.side === 'long' || e.side === 1) ? '<span class="tag long">多</span>' : '<span class="tag short">空</span>'}</td><td class="num">${fmtP(e.fill_px ?? e.entry_price ?? e.exit_price ?? e.new_stop)}</td><td class="num">${e.notional ? fmt(e.notional) : '—'}</td><td class="num ${e.pnl ? cls(e.pnl) : ''}">${e.pnl ? fmt(e.pnl) : '—'}</td></tr>`;
    h += '</tbody></table></div>'; $('events').innerHTML = h;
  }
  // coins
  $('coins').innerHTML = keys.map(k => { const c = d.coins[k]; const g = c.gate === 1 ? '<span class="tag long">多</span>' : c.gate === -1 ? '<span class="tag short">空</span>' : '<span class="tag off">未过</span>';
    const side = (s, gcol) => { const dpt = s.depth_atr, vr = s.vol_ratio;
      return `<div><b>${gcol}</b> <span class="chip ${s.signal ? 'ok' : 'no'}">${s.signal ? '★ 信号' : '待确认'}</span>
        <span class="chip ${s.loc ? 'ok' : 'no'}">结构 ${s.loc ? '✓' : '×'}</span>
        <span class="chip ${(dpt !== null && dpt >= 1.2 && dpt <= 2.4) ? 'ok' : 'no'}">深度 ${dpt === null || dpt === undefined ? '—' : dpt.toFixed(2)} ATR</span>
        <span class="chip ${(vr !== null && vr >= 0.9) ? 'ok' : 'no'}">量能 ${vr === null || vr === undefined ? '—' : vr.toFixed(2)}</span></div>`; };
    return `<div class="coin ${(c.gate !== 0 || c.long.signal || c.short.signal) ? 'hot' : ''}">
      <div class="hd"><span class="sym">${k} <span class="mut" style="font-weight:500;font-size:11px">/USDT 永续</span></span><span>${g}</span></div>
      <div style="margin-top:5px"><span class="px">${fmtP(c.price)}</span><span class="chg ${cls(c.chg24h)}">${pct(c.chg24h)}</span></div>
      <div class="meta"><span>1h ATR ${c.atr_pct.toFixed(2)}%</span><span>24h 额 ${c.vol24h ? (c.vol24h / 1e6).toFixed(0) + 'M' : '—'}</span></div>
      <div class="cond">${side(c.long, '做多')}${side(c.short, '做空')}</div>
    </div>`; }).join('');
  // log / health
  const lg = d.log || {};
  $('health').innerHTML = `
    <div class="card"><div class="k">最近处理 K 线</div><div class="v" style="font-size:15px">${lg.last_done || '—'}</div><div class="s">state.json 更新 ${d.state_updated || '—'}</div></div>
    <div class="card"><div class="k">累计扫描（done 行）</div><div class="v">${lg.done_bars ?? '—'}</div><div class="s">每小时整点后 8 秒起，多次尝试</div></div>
    <div class="card"><div class="k">日志报错数</div><div class="v ${lg.errors ? 'down' : ''}">${lg.errors ?? 0}</div><div class="s">Traceback / ERROR 计数</div></div>
    <div class="card"><div class="k">数据快照时间</div><div class="v" style="font-size:15px">${d.generated}</div><div class="s">北京时间 · 由 VPS 实时查询</div></div>`;
  $('logbox').textContent = ((lg.last_lines || []).join('\n')) || '(空)';
}
render();
document.querySelectorAll('#tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('#tabs button').forEach(x => x.classList.toggle('on', x === b));
  ['ov', 'sig', 'rule', 'log'].forEach(t => $('page-' + t).classList.toggle('hide', t !== b.dataset.t));
});
</script>
</body>
</html>
'''


def snapshot():
    k = X.load_keys()
    c = X.Okx(k.get("OKX_API_KEY", ""), k.get("OKX_API_SECRET", ""), k.get("OKX_API_PASSPHRASE", ""), False)
    now = time.time()

    def _f(item):
        kk, inst = item
        data, meta = core.build_data(inst, now)
        return kk, core.evaluate(data)

    with ThreadPoolExecutor(max_workers=11) as ex:
        res = dict(ex.map(_f, list(core.SYMS.items())))
    tk = {}
    for t in c.public("/api/v5/market/tickers", {"instType": "SWAP"}):
        if t.get("instId") in core.SYMS.values():
            tk[t["instId"]] = t
    bal = c.balance()
    pos = c.positions()
    det = {d["ccy"]: d for d in (bal.get("details") or []) if d.get("ccy") == "USDT"}
    st = X.load_state()
    out = {"generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "ts": now,
           "totalEq": float(bal.get("totalEq") or 0),
           "avail": float((det.get("USDT") or {}).get("availBal") or 0),
           "positions": [{"instId": p.get("instId"), "posSide": p.get("posSide"), "pos": p.get("pos"), "avgPx": p.get("avgPx"),
                          "lever": p.get("lever"), "mgnMode": p.get("mgnMode"), "margin": p.get("margin"), "liqPx": p.get("liqPx"),
                          "upl": p.get("upl"), "notionalUsd": p.get("notionalUsd")} for p in pos],
           "last_bar": st.get("last_processed_bar"), "state_updated": st.get("updated_at"), "coins": {}, "events": []}
    for kk, inst in core.SYMS.items():
        ev = res[kk]; t = tk.get(inst, {})
        o24 = float(t.get("open24h") or 0); last = float(t.get("last") or ev["price"])
        L = ev["sides"]["long"]; Ss = ev["sides"]["short"]
        out["coins"][kk] = {"inst": inst, "price": ev["price"], "last": last,
            "chg24h": (last / o24 - 1) * 100 if o24 else None,
            "high24h": float(t.get("high24h") or 0), "low24h": float(t.get("low24h") or 0),
            "vol24h": float(t.get("volCcy24h") or 0) * last,
            "gate": ev["gate"], "atr1": ev["atr1"], "atr_pct": ev["atr1"] / ev["price"] * 100,
            "bar_ts": ev["bar_ts"], "zone": ev.get("zone"),
            "long": {"signal": L["signal"], "loc": L["loc"], "depth_atr": L["depth_atr"], "vol_ratio": L["vol_ratio"], "streak": L["exit_streak"]},
            "short": {"signal": Ss["signal"], "loc": Ss["loc"], "depth_atr": Ss["depth_atr"], "vol_ratio": Ss["vol_ratio"], "streak": Ss["exit_streak"]}}
    try:
        evf = open("live_v4/events.jsonl").read().strip().splitlines()
        out["events"] = [json.loads(l) for l in evf[-30:]]
    except Exception:
        out["events"] = []
    try:
        lg = open("/opt/v4/exec.log").read().strip().splitlines()
        out["log"] = {"done_bars": sum(1 for l in lg if l.startswith("done. bar")), "errors": sum(1 for l in lg if ("Traceback" in l or "ERROR" in l)),
                      "last_done": next((l[10:40] for l in reversed(lg) if l.startswith("done. bar")), ""),
                      "last_lines": lg[-3:]}
    except Exception:
        out["log"] = {}
    return out


def push_github(html):
    tok = (X.load_keys().get("GH_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if not tok:
        print("GH_TOKEN 未配置，跳过 GitHub 推送（页面已写到本地 %s）" % OUT)
        return
    import requests
    url = f"https://api.github.com/repos/{REPO}/contents/{PATH}"
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "User-Agent": "v4-dashboard"}
    try:
        r = requests.get(url, headers=h, timeout=15)
        body = {"message": "chore: update v4 dashboard [skip ci]", "content": base64.b64encode(html.encode()).decode(), "branch": "main"}
        if r.status_code == 200:
            body["sha"] = r.json().get("sha")
        r = requests.put(url, headers=h, json=body, timeout=25)
        print("github", r.status_code, (r.text or "")[:150])
    except Exception as e:  # noqa: BLE001
        print("github push error:", e)


def main():
    snap = snapshot()
    html = TEMPLATE.replace("__DATA_JSON__", json.dumps(snap, ensure_ascii=False))
    OUT.write_text(html)
    print("written", OUT, len(html), "generated", snap["generated"], "totalEq", round(snap["totalEq"], 2))
    push_github(html)


if __name__ == "__main__":
    main()
