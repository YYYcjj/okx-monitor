#!/usr/bin/env python3
"""PushPlus notifications for the current v2 recommendation layer.

Two triggers (user chose both):
  - daily summary: once per CST date, after 08:00 (first workflow run that meets it)
  - confirmed signal: newly appearing v2 "已确认" signals only once per active episode

State is kept in v2_push_state.json (committed by the workflow).
DRY_RUN=1 prints messages and does not send or write state.
"""
from __future__ import annotations
import json, os, re
from pathlib import Path
from datetime import datetime, timezone, timedelta
import requests

from news_scoring import (
    BACKTEST_POSITIVE as POSITIVE_SYMBOLS,
    adjustment_for,
    analyze_news,
    relation_priority,
)

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get('V2_PUSH_STATE', ROOT / 'v2_push_state.json'))
CHARTS = ROOT / 'charts_data.json'
INTEL = ROOT / 'intel_data.json'
PUSH_URL = 'https://www.pushplus.plus/send'
SUMMARY_HOUR_CST = 8
CST = timezone(timedelta(hours=8))
BACKTEST_POSITIVE = set(POSITIVE_SYMBOLS)


def esc(s):
    return str(s if s is not None else '').replace('&','&amp;').replace('<','&lt;').replace('>','&gt;').replace('"','&quot;')


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {'last_summary_date': None, 'active_signals': []}


def news_analysis(intel):
    """Prefer the analysis embedded by build_news_data.py; recompute if absent."""
    analysis = intel.get('analysis')
    if analysis:
        return analysis
    now = intel.get('generatedAt') or int(datetime.now(timezone.utc).timestamp())
    return analyze_news((intel.get('news') or {}).get('items', []), now)


def news_candidates(intel, analysis=None):
    analysis = analysis or news_analysis(intel)
    return analysis.get('candidates') or []


def replay_symbols():
    try:
        t = (ROOT / 'charts' / 'charts.html').read_text()
        m = re.search(r'const REPLAY_SYMBOLS = new Set\(\[(.*?)\]\);', t)
        return {x.strip('"') for x in m.group(1).split(',')} if m else set()
    except Exception:
        return set()


def tech_ranking(charts, analysis, replay):
    rows = []
    for c in charts.get('coins', []):
        if c.get('name') not in BACKTEST_POSITIVE: continue
        v = c.get('v2') or {}
        if not v: continue
        rp = 5 if (c['name'] + 'USDT') in replay else 0
        c['_news_score'] = adjustment_for(analysis, c['name'], v.get('dir'))
        c['_replay_score'] = rp
        c['_rank_score'] = v.get('score', 0) + c['_news_score'] + rp
        rows.append(c)
    rows.sort(key=lambda c: (-c['_rank_score'],
                             -relation_priority(analysis, c['name'], c.get('v2', {}).get('dir')),
                             -c.get('v2',{}).get('score',0), -int(bool(c.get('v2',{}).get('signal'))), c['name']))
    return rows[:3]


def news_relation_text(name, v2_dir, analysis):
    z = (analysis.get('symbols') or {}).get(name) if analysis else None
    if not z or not z.get('articles'):
        return '未覆盖'
    if not z.get('direction') or not z.get('adjustAbs'):
        return '无明确方向'
    bias = '偏利好' if z['direction'] > 0 else '偏利空'
    strength = f"强度{z.get('strength', 0):.2f}·{z.get('directionSources', 0)}源"
    if not v2_dir:
        return f"{bias}（{strength}）"
    adj = adjustment_for(analysis, name, v2_dir)
    rel = '同向支持' if adj > 0 else '反向削弱'
    return f"{bias}（{strength}）· {rel} {adj:+d}"


def tech_line(c, analysis):
    v = c.get('v2', {})
    relation = news_relation_text(c['name'], v.get('dir'), analysis)
    dir_txt = '多' if v.get('dir')==1 else ('空' if v.get('dir')==-1 else '方向未通过')
    stage_txt = esc(v.get('stage','—')) if v.get('dir') else ''
    return (f"<b>{esc(c['name'])}</b> · 综合 {c['_rank_score']} 分 "
            f"(v2 {v.get('score',0)} + 消息 {c['_news_score']:+d} + 回放 +{c['_replay_score']}) "
            f"· {esc(dir_txt)}" + (' · ' + stage_txt if stage_txt else '') + f" · 消息面：{esc(relation)}")


def upcoming_events(intel, within_hours=36):
    calendar = intel.get('calendar')
    if not isinstance(calendar, list):
        return []
    now = intel.get('generatedAt') or int(datetime.now(timezone.utc).timestamp())
    rows = []
    for e in calendar:
        try:
            delta = float(e.get('time')) - now
        except (TypeError, ValueError):
            continue
        if delta <= 0:
            continue
        impact = str(e.get('impact') or '')
        if impact == 'High' and delta <= within_hours * 3600:
            rows.append((delta, e))
        elif impact == 'Medium' and delta <= 12 * 3600:
            rows.append((delta, e))
    rows.sort(key=lambda x: x[0])
    return [dict(e, hours=round(delta / 3600, 1)) for delta, e in rows]


def events_html(events):
    if not events:
        return ''
    parts = []
    for e in events[:2]:
        try:
            when = datetime.fromtimestamp(int(e['time']), timezone.utc).astimezone(CST).strftime('%m-%d %H:%M')
        except (KeyError, TypeError, ValueError):
            when = '—'
        parts.append(f"{esc(e.get('title', ''))}（{when} CST，约{e.get('hours', 0):g}小时后）")
    return ('<div style="margin:8px 0;padding:7px 9px;border:1px solid #e3c77a;background:#fff8e6;'
            'color:#6b4e00;font-size:11px;border-radius:6px"><b>事件风险</b> ' +
            ' · '.join(parts) + ' · 事件前谨慎</div>')


def daily_html(charts, tech, cands, analysis, new_signals, events):
    lines = ['<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Microsoft YaHei,sans-serif;max-width:620px">',
             '<h3 style="margin:0 0 6px">v2 每日推荐摘要</h3>',
             f'<div style="color:#666;font-size:11px">数据：{esc(charts.get("generated_at","—"))} · 只含逐币回测为正的7币 · 综合分仅用于排序</div>',
             events_html(events),
             '<h4 style="margin:14px 0 5px">技术面 Top3</h4>']
    for i,c in enumerate(tech,1): lines.append(f'<div style="margin:4px 0;font-size:12px">{i}. {tech_line(c,analysis)}</div>')
    lines.append('<div style="color:#666;font-size:11px;margin-top:4px">排序：综合推荐分降序（v2准备度 + 消息±20/±10/0 + 回放5）；同分按消息同向优先 → v2 → 名称</div>')
    lines.append('<h4 style="margin:14px 0 5px">消息面方向候选</h4>')
    if cands:
        for i,z in enumerate(cands,1):
            bias = '偏利好' if z['direction'] > 0 else '偏利空'
            line = (f'{i}. <b>{esc(z["sym"])}</b> · {bias} · 强度 {z["strength"]:.2f} · '
                    f'{z["directionSources"]}源参与/{z["articles"]}条')
            if z.get('drivers'):
                d = z['drivers'][0]
                line += f' · 驱动：{esc(str(d.get("title", ""))[:90])}（{d.get("ageHours", 0):.0f}h前）'
            lines.append(f'<div style="margin:4px 0;font-size:12px">{line}</div>')
    else:
        attention = analysis.get('attention') or []
        names = ' / '.join(a['sym'] for a in attention[:3]) or '—'
        lines.append(f'<div style="font-size:12px">近36小时没有方向性消息候选（已过滤纯价格复盘）· 覆盖率前三：{esc(names)}</div>')
    lines.append('<div style="color:#666;font-size:10.5px;margin-top:5px">消息分只计36小时内、方向明确、非纯价格复盘的新闻；同源最多2条；多源同向才算强，未做历史回测。</div>')
    lines.append(f'<div style="margin-top:14px;border-top:1px solid #ddd;padding-top:8px;font-size:12px"><b>完整 v2 信号：{sum(1 for c in charts.get("coins",[]) if c.get("v2",{}).get("signal") and c.get("name") in BACKTEST_POSITIVE)} 个</b> · 未确认者仅为观察候选</div>')
    if new_signals:
        lines.append('<h4 style="margin:12px 0 5px">新出现的确认信号</h4>')
        lines += ['<div>'+s['line']+'</div>' for s in new_signals]
    lines.append('<div style="margin-top:12px;font-size:11px"><a href="https://yyycjj.github.io/okx-monitor/">消息面主页</a> · <a href="https://yyycjj.github.io/okx-monitor/charts.html">技术面Top3</a></div></div>')
    return ''.join(lines)


def signal_html(signals):
    lines = ['<div style="font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Microsoft YaHei,sans-serif;max-width:620px">',
             '<h3 style="margin:0 0 8px">v2 已确认信号</h3>']
    lines += ['<div style="margin:5px 0">'+s['line']+'</div>' for s in signals]
    lines.append('<div style="color:#666;font-size:11px;margin-top:8px">这是 v2 全部入场条件已确认的信号；请到回放页复核，不是自动下单。</div>')
    lines.append('<div style="margin-top:10px;font-size:11px"><a href="https://yyycjj.github.io/okx-monitor/charts.html">打开技术面Top3</a></div></div>')
    return ''.join(lines)


def push(token, title, html):
    if os.environ.get('DRY_RUN') == '1':
        print('\n=== DRY RUN ===\nTITLE:', title, '\n', html[:6000]); return True
    r = requests.post(PUSH_URL, json={'token': token, 'title': title, 'content': html, 'template': 'html'}, timeout=20)
    print('PushPlus:', r.status_code, r.text[:300])
    try:
        return r.json().get('code') == 200
    except Exception:
        return False


def main():
    charts = json.loads(CHARTS.read_text()); intel = json.loads(INTEL.read_text())
    analysis = news_analysis(intel); cands = news_candidates(intel, analysis); replay = replay_symbols()
    tech = tech_ranking(charts, analysis, replay)
    events = upcoming_events(intel)
    signals = []
    for c in charts.get('coins', []):
        v = c.get('v2') or {}
        if c.get('name') in BACKTEST_POSITIVE and v.get('signal'):
            signals.append({'key': c['name'] + '|' + str(v.get('dir')), 'name': c['name'],
                            'line': tech_line(c, analysis),
                            'time': (c.get('h1') or [[0]])[-1][0] if c.get('h1') else None})
    state = load_state()
    active = set(state.get('active_signals') or [])
    new = [s for s in signals if s['key'] not in active]
    now = datetime.now(CST); date = now.strftime('%Y-%m-%d')
    due = os.environ.get('FORCE_SUMMARY') == '1' or (now.hour >= SUMMARY_HOUR_CST and state.get('last_summary_date') != date)
    token = os.environ.get('PUSHPLUS_TOKEN', '')
    changed = False
    if not (due or new):
        # A signal that disappeared must leave the active set; otherwise a later
        # reappearance would be wrongly treated as already-notified.
        current_keys = sorted(s['key'] for s in signals)
        if current_keys != sorted(active):
            state['active_signals'] = current_keys
            if os.environ.get('DRY_RUN') != '1':
                STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))
                (ROOT / '.v2_push_state_dirty').write_text('1')
            print('active signals cleared/changed; no push')
        else:
            print('no push due; signals=', [(s['name'], s['key']) for s in signals])
        return
    if not token and os.environ.get('DRY_RUN') != '1':
        print('no PUSHPLUS_TOKEN; skip send'); return
    # If summary due, include new signals in the same message; no duplicate alert.
    if due:
        # include only newly-appearing signals in the daily message
        ok = push(token, 'v2 每日推荐摘要 ' + date,
                  daily_html(charts, tech, cands, analysis, new, events))
        if ok:
            state['last_summary_date'] = date
            # if summary included new signals, mark them as active
            if new: state['active_signals'] = sorted(active | {s['key'] for s in new})
            changed = True
    else:
        ok = push(token, 'v2 已确认信号 ' + date, signal_html(new))
        if ok:
            state['active_signals'] = sorted(active | {s['key'] for s in new})
            changed = True
    # Signals that disappeared should no longer be considered active in future checks.
    # (Only do this if we actually had a push and the state is being maintained.)
    if changed:
        # Keep active_set in sync: current signal keys only. This means a stopped/re-appearing signal notifies again.
        # But when summary was sent, new signals were marked only if summary succeeded.
        state['active_signals'] = sorted(s['key'] for s in signals)
        if os.environ.get('DRY_RUN') != '1':
            STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2))
            (ROOT / '.v2_push_state_dirty').write_text('1')
        print('state updated', state)
    if os.environ.get('DRY_RUN') != '1' and not changed:
        print('push failed; state untouched')


if __name__ == '__main__':
    main()
