(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const REFRESH_MS = 5 * 60 * 1000;
  const CAT_LABEL = {
    macro: '宏观', etf: 'ETF', regulation: '监管', exchange: '交易所/上币',
    risk: '黑客/风险', project: '项目/升级', market: '市场价格'
  };
  const BIAS_LABEL = { positive: '利好', negative: '利空', neutral: '中性' };
  function dirText(d) { return d === 1 ? '多' : (d === -1 ? '空' : '—'); }
  const REPLAY_SYMBOLS = new Set(["BTCUSDT","ZECUSDT","ETHUSDT","TAOUSDT","BNBUSDT","OKBUSDT","HYPEUSDT","RIVERUSDT","SOLUSDT","TRUMPUSDT","BCHUSDT","STRKUSDT","FILUSDT","VVVUSDT","AAVEUSDT","BTWUSDT","WLDUSDT","EDENUSDT","UUSDT","MEUSDT","SHELLUSDT","UNIUSDT","TRXUSDT","SUIUSDT","PEPEUSDT","LITUSDT","ALGOUSDT","XLMUSDT","LTCUSDT","INITUSDT","SYNUSDT","WOOUSDT","RWUSDUSDT","BARDUSDT","LINKUSDT","AVAXUSDT","PIEVERSEUSDT","MONUSDT","MOVEUSDT","BABYUSDT","PORTALUSDT","FETUSDT","FFUSDT","DOTUSDT","MMTUSDT","APEUSDT","COREUSDT","UMAUSDT","MARSCOINUSDT","KITEUSDT","HBARUSDT","INJUSDT","BLURUSDT","PIUSDT","ZROUSDT","JTOUSDT","APTUSDT","BREVUSDT","GRAMUSDT","ALLOUSDT","1000CHEEMSUSDT","AEROUSDT","ICPUSDT","QNTUSDT","SKLUSDT","NEARUSDT","NMRUSDT","HEMIUSDT","WLFIUSDT","SENTUSDT","TIAUSDT","SAPIENUSDT","BERAUSDT","HEIUSDT","ACTUSDT","LUMIAUSDT","ASTERUSDT","MEMEUSDT","PENGUUSDT","POLUSDT","ENAUSDT","BIGTIMEUSDT","MOVRUSDT","RENDERUSDT","OPUSDT","JSTUSDT","KAVAUSDT","DASHUSDT","WBTCUSDT","PROMUSDT","API3USDT","NOMUSDT","OPNUSDT","ZAMAUSDT","WETUSDT","IOTXUSDT","ETHFIUSDT","JUPUSDT","ESPUSDT","SAHARAUSDT","CAKEUSDT","USELESSUSDT","SEIUSDT","NXPCUSDT","ONDOUSDT","CRVUSDT","NIGHTUSDT","ATOMUSDT","LUNCUSDT","WUSDT","EULUSDT","NILUSDT","FOGOUSDT","ARBUSDT","XRPUSDT","BIOUSDT","BICOUSDT","ATUSDT","PONSUSDT","HOMEUSDT","BATUSDT","GMTUSDT","OUSDT","XPLUSDT","RECALLUSDT","ORDIUSDT","CCUSDT","GALAUSDT","UPUSDT","HUMAUSDT","LABUSDT","CNPYUSDT","SANDUSDT","SLXUSDT","2ZUSDT","AEONUSDT","PEOPLEUSDT","APRUSDT","RESOLVUSDT","CHZUSDT","ADAUSDT","ORDERUSDT","AIXBTUSDT","GRTUSDT","CAPUSDT","CHIPUSDT","DOGEUSDT","ZILUSDT","ZKUSDT","PIPPINUSDT","PLUMEUSDT","HUSDT","PUMPUSDT","ZORAUSDT","ANIMEUSDT","AKEUSDT","NOTUSDT","RLSUSDT","SPKUSDT","IRYSUSDT","AIUSDT","ONEUSDT","ROBOUSDT","HMSTRUSDT","KATUSDT","BILLUSDT","CPUSDT","AZTECUSDT","OLUSDT","SPACEUSDT","FUSDT","LINEAUSDT","RSRUSDT","TRIAUSDT","OFCUSDT","ATHUSDT","BOMEUSDT","JCTUSDT","DOODUSDT","MEWUSDT","IOSTUSDT","NEIROUSDT","TURBOUSDT","BONKUSDT","SHIBUSDT","FLOKIUSDT","SATSUSDT"]);
  const REPLAY_BASE = 'http://127.0.0.1:8765/';
  function replayUrl(sym) {
    let s = String(sym || '').trim().toUpperCase().replace(/-/g, '');
    if (s.endsWith('SWAP')) s = s.slice(0, -4);
    if (s && !s.endsWith('USDT')) s += 'USDT';
    return REPLAY_SYMBOLS.has(s) ? REPLAY_BASE + '?symbol=' + encodeURIComponent(s) + '&sim=1' : '';
  }
  const STANCE_LABEL = { defense: '防守', neutral: '中性', attack: '进攻' };
  const FILTERS = [
    ['all', '全部'], ['hot', '重要'], ['macro', '宏观'], ['etf', 'ETF'],
    ['regulation', '监管'], ['exchange', '交易所'], ['risk', '风险'],
    ['project', '项目'], ['market', '市场'], ['tickers', '币种']
  ];

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
  const safeUrl = (u) => /^https?:\/\//i.test(String(u || '')) ? u : '#';

  const DATA_URL = ((location.hostname === '127.0.0.1' || location.hostname === 'localhost') && location.port === '8765')
    ? '/api/intel' : './intel_data.json';

  let data = null;
  let techMap = null;
  let activeFilter = 'all';
  let query = '';
  let lastFetch = 0;
  let nextAt = 0;
  let loading = false;
  let noteSaveTimer = 0;

  function localDayKey() {
    const d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }
  const stanceKey = () => 'mtf.intel.stance.v1.' + localDayKey();
  const noteKey = () => 'mtf.intel.note.v1.' + localDayKey();

  function fmtFull(tsSeconds) {
    return new Date(tsSeconds * 1000).toLocaleString('zh-CN', {
      month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false
    });
  }
  function fmtClock(tsMs) {
    return new Date(tsMs).toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' });
  }
  function fmtDateParts(tsSeconds) {
    const d = new Date(tsSeconds * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return { day: p(d.getMonth() + 1) + '/' + p(d.getDate()), time: p(d.getHours()) + ':' + p(d.getMinutes()) };
  }

  function notice(text, isError) {
    const el = $('intelNotice');
    if (!text) { el.hidden = true; el.textContent = ''; return; }
    el.hidden = false;
    el.className = 'intel-notice' + (isError ? ' error' : '');
    el.textContent = text;
  }

  function toneForFng(v) {
    if (v <= 24) return { color: '#75b5d4', text: '极度恐惧' };
    if (v <= 44) return { color: '#8ab0c3', text: '恐惧' };
    if (v <= 55) return { color: '#e8d497', text: '中性' };
    if (v <= 74) return { color: '#eeae68', text: '贪婪' };
    return { color: '#f88792', text: '极度贪婪' };
  }

  function biasText(d) {
    return d === 1 ? '偏利好' : (d === -1 ? '偏利空' : '多空均衡');
  }

  function ageText(hours) {
    const h = Number(hours) || 0;
    if (h < 1) return Math.max(1, Math.round(h * 60)) + '分钟前';
    return Math.round(h) + '小时前';
  }

  function reactionFor(sym, ts, bias) {
    if (!techMap || !ts) return null;
    const c = techMap.get(sym);
    if (!c) return null;
    const h = c.h1 || [];
    if (!h.length) return null;
    const lastRow = h[h.length - 1];
    if (lastRow[0] + 3600 < ts) return null; // hourly price data ends before the news
    let start = null;
    for (const r of h) { if (r[0] >= ts) { start = r; break; } }
    if (!start) { // news is inside the current (not yet closed) hourly candle
      for (const r of h) { if (r[0] <= ts) start = r; else break; }
    }
    if (!start) return null;
    const base = Number(start[1]);
    const lastPrice = Number(c.price) || Number(lastRow[4]);
    if (!base || !lastPrice) return null;
    const ret = (lastPrice / base - 1) * 100;
    const atr = Number(c.v2 && c.v2.atrPct) || 0;
    const threshold = Math.max(1.5, atr * 2);
    let tag = '反应有限';
    if (Math.abs(ret) >= threshold) {
      const same = (bias === 'positive' && ret > 0) || (bias === 'negative' && ret < 0);
      tag = same ? '已明显反应，可能已消化' : '价格反向，未确认';
    }
    return { ret, tag };
  }

  function reactionSpan(sym, ts, bias) {
    const r = reactionFor(sym, ts, bias);
    if (!r) return '';
    const sign = r.ret >= 0 ? '+' : '';
    return '<span class="reason-react">消息后 ' + sign + r.ret.toFixed(2) + '% · ' + esc(r.tag) + '</span>';
  }

  function renderIntelConclusion(rows) {
    const el = $('intelConclusion');
    if (!el) return;
    const names = (rows || []).map((c) => c.sym).join(' / ') || '—';
    if (!techMap) { el.textContent = '今日共振：技术面数据加载中… · 消息面方向候选 ' + names; return; }
    const tv = Array.from(techMap.values()).filter((c) => c.v2);
    const signals = tv.filter((c) => c.v2.signal);
    const res = (rows || []).filter((c) => {
      const t = techMap.get(c.sym);
      return t && t.v2.signal && t.v2.dir === c.direction;
    });
    let text = '<b>今日' + (res.length ? '共振：' + res.length : '无共振') + '</b>';
    text += ' · 消息面方向候选 ' + esc(names);
    text += ' · 技术面确认信号 ' + signals.length + ' 个';
    if (!(rows || []).length) text += ' · 近36小时无明确方向性消息';
    if (!res.length) text += ' · 当前消息面仅作为观察，不等于可执行推荐';
    el.innerHTML = text;
    el.classList.toggle('off', !res.length);
  }

  function renderCandidates() {
    const el = $('candidateBoard');
    const countEl = $('candidateCount');
    const a = data && data.analysis;
    if (!a) {
      el.innerHTML = '<div class="intel-empty">消息面方向分析等待数据…</div>';
      if (countEl) countEl.textContent = '方向性消息候选';
      renderIntelConclusion([]);
      return;
    }
    const rows = a.candidates || [];
    if (countEl) countEl.textContent = rows.length ? rows.length + ' 个方向性候选' : '暂无方向性候选';
    if (!rows.length) {
      const att = (a.attention || []).slice(0, 3)
        .map((x) => esc(x.sym) + ' ' + x.articles + '条').join(' / ');
      el.innerHTML = '<div class="intel-empty">近36小时没有方向性消息候选（已过滤纯价格复盘）。' +
        (att ? '<br>按覆盖量：' + att + '；只作热度参考，不参与消息分。' : '') + '</div>';
      renderIntelConclusion(rows);
      return;
    }
    el.innerHTML = rows.map((c, i) => {
      const bias = biasText(c.direction);
      const reasons = (c.drivers || []).slice(0, 2).map((d) =>
        '<div class="reason-line"><span class="reason-flag">' +
        esc(BIAS_LABEL[d.bias] || '中性') + ' · ' + esc(ageText(d.ageHours)) + '</span> ' +
        esc(d.title || '') + reactionSpan(c.sym, d.time, d.bias) + '</div>'
      ).join('');
      const ru = replayUrl(c.sym);
      const symHtml = ru
        ? '<a class="cand-sym cand-sym-link" href="' + esc(ru) + '" target="_blank" rel="noopener">' + esc(c.sym) + '</a>'
        : '<div class="cand-sym">' + esc(c.sym) + '</div>';
      const tc = techMap && techMap.get(c.sym);
      let techHtml = '<div class="cand-tech dim">技术面：未在扫描列表</div>';
      if (tc && tc.v2) {
        const v = tc.v2;
        techHtml = '<div class="cand-tech"><b>技术面</b> ' + dirText(v.dir) + ' · ' + esc(v.stage || '—') + ' · ' + esc(v.score) + '分<br>' +
          '1d ' + dirText(v.d1hh) + ' · 4h ' + dirText(v.d4) + ' · 1h ' + dirText(v.d1h) +
          (v.zoneGapPct == null ? '' : ' · 距4h区 ' + esc(v.zoneGapPct) + '%') + '</div>';
      }
      return '<article class="candidate">' +
        '<span class="cand-rank">#' + String(i + 1).padStart(2, '0') + '</span>' +
        '<span class="cand-score" title="方向强度">' + Number(c.strength || 0).toFixed(2) + '</span>' +
        symHtml +
        '<div class="cand-meta">' + esc(bias) + ' · ' + (c.directionSources || 0) + '个来源参与 · 共 ' + (c.articles || 0) + ' 条</div>' +
        '<div class="cand-flux">方向驱动 ' + (c.usedArticles || 0) + ' 条 · 已过滤价格复盘 ' + (c.priceTalkIgnored || 0) + ' 条 · 超过36h ' + (c.staleIgnored || 0) + ' 条</div>' +
        '<span class="cand-reasons">' + reasons + '</span>' +
        techHtml +
        (ru ? '<a class="cand-tag replay-link" href="' + esc(ru) + '" target="_blank" rel="noopener">回放模拟 →</a>' : '<span class="cand-tag dim">本地回放未收录</span>') +
        '</article>';
    }).join('');
    renderIntelConclusion(rows);
  }

  function upcomingEvents() {
    if (!data || !Array.isArray(data.calendar)) return [];
    const now = Date.now() / 1000;
    return data.calendar
      .filter((e) => e && e.time > now)
      .map((e) => ({ e, delta: e.time - now }))
      .filter(({ e, delta }) => (e.impact === 'High' && delta <= 36 * 3600) ||
        (e.impact === 'Medium' && delta <= 12 * 3600))
      .sort((a, b) => a.delta - b.delta);
  }

  function fmtCal(ts) {
    const d = new Date(ts * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return p(d.getMonth() + 1) + '/' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  function renderEventRisk() {
    const el = $('intelEventbar');
    if (!el) return;
    const ev = upcomingEvents();
    if (!ev.length) { el.hidden = true; el.innerHTML = ''; return; }
    el.hidden = false;
    el.innerHTML = '<b>事件风险</b> ' + ev.slice(0, 2).map(({ e, delta }) =>
      esc(e.title || '') + '（' + fmtCal(e.time) + '，约' + Math.round(delta / 3600) + '小时后）'
    ).join(' · ') + ' · 事件前谨慎';
  }

  function renderFearGreed() {
    const f = data && data.fearGreed;
    const val = $('fngValue'), cls = $('fngClass'), bars = $('fngBars');
    if (!f || !f.ok || !f.now) {
      val.textContent = '—';
      val.style.color = '#7f8da2';
      cls.textContent = '情绪指数暂不可用';
      $('fngRegime').textContent = '自动背景：等待情绪数据。';
      cls.style.color = '#8b9bb0';
      bars.innerHTML = '';
      $('fngPrev').textContent = '昨日 —';
      return;
    }
    const v = Number(f.now.value);
    const tone = toneForFng(v);
    const regime = $('fngRegime');
    if (v <= 24) regime.textContent = '自动背景：防守。极端恐惧，等结构确认，不追空也不盲目抄底。';
    else if (v <= 44) regime.textContent = '自动背景：偏防守。情绪仍弱，控制仓位。';
    else if (v <= 55) regime.textContent = '自动背景：中性。等待方向确认。';
    else if (v <= 74) regime.textContent = '自动背景：偏进攻。情绪回暖，但仍需价格确认。';
    else regime.textContent = '自动背景：过热。不要追高，防回撤。';
    val.textContent = String(v);
    val.style.color = tone.color;
    cls.textContent = tone.text;
    cls.style.color = tone.color;
    const h = Array.isArray(f.history) ? f.history : [];
    bars.innerHTML = h.map((x) => {
      const xx = Number(x.value);
      const c = xx <= 24 ? 'cold' : (xx >= 56 ? 'warm' : '');
      return '<div class="fng-bar ' + c + '" style="height:' + Math.max(3, Math.min(100, xx)) + '%" title="' +
        esc(String(x.date || fmtFull(x.time))) + ' · ' + xx + '"></div>';
    }).join('');
    if (h.length >= 2) $('fngPrev').textContent = '昨日 ' + h[h.length - 2].value + ' / 今日 ' + v;
  }

  function renderSummary() {
    const s = data.summary || {};
    $('newsTotal').textContent = s.total == null ? '—' : s.total;
    $('posCount').textContent = s.bias ? s.bias.positive : '—';
    $('negCount').textContent = s.bias ? s.bias.negative : '—';
    $('neuCount').textContent = s.bias ? s.bias.neutral : '—';
    const tickers = s.tickers || [];
    $('topTickers').innerHTML = tickers.map(([sym, n]) =>
      '<span class="ticker-chip">' + esc(sym) + '<b>' + esc(n) + '</b></span>'
    ).join('') || '<span class="intel-muted">暂无可识别币种</span>';
    $('sourceList').textContent = (s.sources || []).map(([src, n]) => src + ' ' + n).join(' · ') || '暂无来源';
    $('sourceSummary').textContent = (s.sourceCount || (s.sources || []).length) + ' 个新闻源 · 48小时';
    $('newsShowing').textContent = '· ' + (s.total || 0) + ' 条';
  }

  function buildFilters() {
    const el = $('newsFilters');
    el.innerHTML = FILTERS.map(([key, label]) =>
      '<button type="button" class="intel-filter' + (key === activeFilter ? ' active' : '') + '" data-filter="' + key + '">' + label + '</button>'
    ).join('');
    el.addEventListener('click', (e) => {
      const b = e.target.closest('[data-filter]');
      if (!b) return;
      activeFilter = b.dataset.filter;
      el.querySelectorAll('.intel-filter').forEach((x) => x.classList.toggle('active', x === b));
      renderNews();
    });
  }

  function renderNews() {
    if (!data) return;
    const all = (data.news && data.news.items) || [];
    const q = query.trim().toLowerCase();
    const filtered = all.filter((it) => {
      if (activeFilter === 'hot' && !it.hot) return false;
      if (activeFilter === 'tickers' && !(it.tickers && it.tickers.length)) return false;
      if (activeFilter !== 'all' && activeFilter !== 'hot' && activeFilter !== 'tickers' && !(it.cats || []).includes(activeFilter)) return false;
      if (!q) return true;
      const hay = [it.title || '', it.source || '', ...(it.tickers || [])].join(' ').toLowerCase();
      return hay.includes(q);
    });
    $('newsEmpty').hidden = filtered.length !== 0;
    $('newsList').innerHTML = filtered.map((it) => {
      const tags = [];
      for (const c of it.cats || []) tags.push('<span class="news-tag ' + (['macro', 'etf', 'regulation', 'exchange', 'risk'].includes(c) ? 'hot' : '') + '">' + esc(CAT_LABEL[c] || c) + '</span>');
      for (const t of it.tickers || []) tags.push('<span class="news-tag ticker">' + esc(t) + '</span>');
      if (it.bias && it.bias !== 'neutral') tags.push('<span class="news-tag ' + (it.bias === 'positive' ? 'pos' : 'neg') + '">' + esc(BIAS_LABEL[it.bias]) + '</span>');
      return '<article class="news-item">' +
        '<div><div class="news-time">' + esc(fmtFull(it.time)) + '</div><div class="news-source">' + esc(it.source || '') + '</div></div>' +
        '<div><a class="news-title" href="' + esc(safeUrl(it.url)) + '" target="_blank" rel="noopener noreferrer">' + esc(it.title || '') + '</a>' +
        '<div class="news-tags">' + tags.join('') + '</div></div></article>';
    }).join('');
    $('newsShowing').textContent = '· ' + filtered.length + ' / ' + all.length + ' 条';
  }

  function renderCalendar() {
    ensureCalToggle();
    const c = data && data.calendar;
    const el = $('calendarList');
    if (!c || c.ok === false) {
      el.innerHTML = '<div class="intel-empty">宏观日历暂不可用' + (c && c.error ? '：' + esc(c.error) : '') + '</div>';
      return;
    }
    const now = Date.now() / 1000;
    let rows = Array.isArray(c) ? c : (c.events || c);
    if (!Array.isArray(rows)) rows = [];
    rows = rows.slice().sort((a, b) => a.time - b.time);
    if ($('calHighOnly').checked) rows = rows.filter((e) => e.impact === 'High');
    rows = rows.slice(0, 18);
    if (!rows.length) { el.innerHTML = '<div class="intel-empty">本周没有符合条件的事件。</div>'; return; }
    el.innerHTML = rows.map((e) => {
      const t = fmtDateParts(e.time);
      const extra = [e.forecast ? '预期 ' + e.forecast : '', e.previous ? '前值 ' + e.previous : ''].filter(Boolean).join(' · ');
      return '<div class="cal-row' + (e.time < now ? ' past' : '') + '"><span class="cal-time">' + t.day + ' ' + t.time + '</span><span class="cal-country">' + esc(e.country || '') +
        '</span><span class="cal-title" title="' + esc(e.title || '') + '">' + esc(e.title || '') +
        '</span><span class="cal-impact ' + (e.impact === 'High' ? 'high' : 'medium') + '">' + (e.impact === 'High' ? '高' : '中') + '</span>' +
        '<span class="cal-extra">' + esc(extra) + '</span></div>';
    }).join('');
  }

  let calBound = false;
  function ensureCalToggle() {
    if (calBound) return;
    calBound = true;
    $('calHighOnly').addEventListener('change', renderCalendar);
  }

  function renderAll() {
    renderFearGreed();
    renderSummary();
    renderCandidates();
    renderNews();
    renderCalendar();
    renderEventRisk();
  }

  function updateCountdown() {
    if (!lastFetch) { $('countdown').textContent = '—'; return; }
    const left = Math.max(0, nextAt - Date.now());
    if (left <= 0) {
      $('countdown').textContent = '即将刷新…';
      if (!loading && !document.hidden) fetchIntel(false);
      return;
    }
    const mm = String(Math.floor(left / 60000)).padStart(2, '0');
    const ss = String(Math.floor((left % 60000) / 1000)).padStart(2, '0');
    $('countdown').textContent = '下次刷新 ' + mm + ':' + ss;
  }

  async function fetchIntel(manual) {
    if (loading) return;
    loading = true;
    const btn = $('btnRefresh');
    const oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = '刷新中…';
    notice('');
    const ctrl = new AbortController();
    const timeout = setTimeout(() => ctrl.abort(), 120000);
    try {
      const res = await fetch(DATA_URL, { cache: 'no-store', signal: ctrl.signal });
      const x = await res.json();
      if (!res.ok || !x.ok) throw new Error(x.error || ('HTTP ' + res.status));
      data = x;
      lastFetch = Date.now();
      nextAt = lastFetch + REFRESH_MS;
      const e = data.news && data.news.errors && data.news.errors.length;
      if (e) notice('部分新闻源抓取失败，已显示其余结果。' + data.news.errors.join('；'), false);
      renderAll();
      $('lastUpdated').textContent = '数据生成 ' + fmtClock(data.generatedAt * 1000);
      if (manual) notice('已刷新。下次自动刷新时间已重置。', false);
    } catch (err) {
      const msg = err && err.name === 'AbortError' ? '请求超时（新闻源响应慢）' : String(err && err.message || err);
      notice('抓取失败：' + msg + '。已保留旧数据，稍后会自动重试。', true);
      if (!data) {
        $('newsList').innerHTML = '<div class="intel-empty">暂时没有数据，点击「立即刷新」重试。</div>';
        $('calendarList').innerHTML = '<div class="intel-empty">等待数据…</div>';
      }
    } finally {
      clearTimeout(timeout);
      loading = false;
      btn.disabled = false;
      btn.textContent = oldText;
      updateCountdown();
    }
  }

  async function loadTechCross() {
    try {
      const url = (location.hostname === '127.0.0.1' || location.hostname === 'localhost')
        ? 'https://yyycjj.github.io/okx-monitor/charts_data.json'
        : 'charts_data.json';
      const r = await fetch(url, { cache: 'no-store' });
      if (!r.ok) return;
      const j = await r.json();
      techMap = new Map((j.coins || []).filter((c) => c.v2).map((c) => [c.name, c]));
      if (data) renderCandidates();
    } catch (e) { /* optional cross-data */ }
  }

  function initStance() {
    const buttons = Array.from(document.querySelectorAll('[data-stance]'));
    const saved = localStorage.getItem(stanceKey()) || '';
    const setActive = (v) => {
      buttons.forEach((b) => b.classList.toggle('active', b.dataset.stance === v));
      $('stanceCurrent').textContent = v ? '今日立场：' + STANCE_LABEL[v] : '尚未选择 · 点上方按钮确定';
    };
    setActive(saved);
    buttons.forEach((b) => b.addEventListener('click', () => {
      localStorage.setItem(stanceKey(), b.dataset.stance);
      setActive(b.dataset.stance);
    }));
    const note = $('stanceNote');
    note.value = localStorage.getItem(noteKey()) || '';
    note.addEventListener('input', () => {
      localStorage.setItem(noteKey(), note.value);
      clearTimeout(noteSaveTimer);
      $('noteSave').textContent = '已保存';
      noteSaveTimer = setTimeout(() => { $('noteSave').textContent = '自动保存在这台电脑的浏览器中'; }, 1500);
    });
  }

  function initInteractions() {
    $('btnRefresh').addEventListener('click', () => fetchIntel(true));
    $('newsSearch').addEventListener('input', (e) => { query = e.target.value; renderNews(); });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && lastFetch && Date.now() - lastFetch >= REFRESH_MS && !loading) fetchIntel(false);
    });
  }

  function init() {
    initStance();
    initInteractions();
    buildFilters();
    ensureCalToggle();
    setInterval(updateCountdown, 1000);
    loadTechCross();
    fetchIntel(false);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
