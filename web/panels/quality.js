// Data-quality checklist panel. Usage: QualityPanel.mount(el, snapshot); QualityPanel.update(snapshot)
// Renders snapshot.quality. Needs web/styles.css (.chip, .panel, CSS vars) and web/panels/quality.css.
(function () {
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const D = '—';
  const num = (n, d = 0) => (n == null || isNaN(n) ? D : Number(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const pct = (r) => (r == null || isNaN(r) ? D : (r * 100).toFixed(1) + '%');
  const usd = (n) => (n == null || isNaN(n) ? D : '$' + num(n, 2));
  const tone = (s) => (s == null ? 'dim' : s >= 90 ? 'up' : s >= 75 ? 'warn' : 'down');
  const ICON = { pass: '✓', warn: '⚠', fail: '✗' };
  const STATUS_TONE = { pass: 'up', warn: 'warn', fail: 'down' };
  const SEV_TONE = { critical: 'down', major: 'warn', minor: 'dim' };
  const DIMS = ['completeness', 'validity', 'accuracy', 'consistency', 'timeliness', 'uniqueness', 'integrity', 'plausibility'];

  let root = null, filter = 'all', data = null, chart = null;

  function ring(score, grade) {
    const r = 34, c = 2 * Math.PI * r, f = Math.max(0, Math.min(100, Number(score) || 0)) / 100;
    return `<svg class="q-ring ${tone(score)}" viewBox="0 0 84 84" role="img" aria-label="Overall data quality ${esc(num(score, 1))} of 100, grade ${esc(grade ?? D)}">
      <circle cx="42" cy="42" r="${r}" class="q-ring-bg"/>
      <circle cx="42" cy="42" r="${r}" class="q-ring-fg" stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 42 42)"/>
      <text x="42" y="40" text-anchor="middle" class="q-ring-grade">${esc(grade ?? D)}</text>
      <text x="42" y="56" text-anchor="middle" class="q-ring-score">${esc(num(score, 1))}</text></svg>`;
  }

  function checkRow(c, i) {
    const st = c.status || (c.passed == null ? null : 'pass');
    const total = (c.passed ?? 0) + (c.failed ?? 0);
    const rate = c.pass_rate ?? (total ? c.passed / total : null);
    const ex = Array.isArray(c.examples) ? c.examples.slice(0, 5) : [];
    return `<details class="q-check ${STATUS_TONE[st] || 'dim'}" data-i="${i}">
      <summary>
        <span class="q-ico ${STATUS_TONE[st] || 'dim'}" aria-label="${esc(st || 'unknown')}">${ICON[st] || '·'}</span>
        <span class="q-rule">${esc(c.rule || c.id || D)}</span>
        <span class="q-ds dim">${esc(c.dataset || D)}</span>
        <span class="q-rate">${rate == null || isNaN(rate) ? D : (Math.floor(rate * 10000) / 100).toFixed(2) + '%'} <span class="dim">(${num(c.passed)}/${total ? num(total) : D})</span></span>
        <span class="chip ${SEV_TONE[c.severity] || 'dim'}">${esc((c.severity || D).toUpperCase())}</span>
        <span class="q-used">${(c.used_by || []).map((m) => `<span class="chip q-model">${esc(m)}</span>`).join('')}</span>
      </summary>
      <div class="q-detail">
        <div><span class="dim">ID</span> ${esc(c.id || D)} <span class="dim">· THRESHOLD</span> ${pct(c.threshold)} <span class="dim">· FAILED</span> ${num(c.failed)}</div>
        <div><span class="dim">EXAMPLES</span> ${ex.length ? ex.map((e) => `<code>${esc(e)}</code>`).join(' ') : D}</div>
        <div><span class="dim">FIX</span> ${esc(c.fix_hint || D)}</div>
      </div></details>`;
  }

  function checklist(checks) {
    const shown = checks.map((c, i) => [c, i]).filter(([c]) =>
      filter === 'failing' ? (c.status === 'fail' || c.status === 'warn') : filter === 'critical' ? c.severity === 'critical' : true);
    const groups = {};
    shown.forEach(([c, i]) => (groups[(c.dimension || 'other').toLowerCase()] ||= []).push(checkRow(c, i)));
    const order = [...DIMS, ...Object.keys(groups).filter((k) => !DIMS.includes(k))];
    const html = order.filter((k) => groups[k]).map((k) =>
      `<div class="q-group"><div class="q-group-h">${esc(k.toUpperCase())} <span class="dim">${groups[k].length}</span></div>${groups[k].join('')}</div>`).join('');
    return html || `<div class="dim q-empty">No checks match this filter.</div>`;
  }

  function gatingText(g) {
    const sum = (o) => Object.values(o || {}).reduce((a, b) => a + (Number(b) || 0), 0);
    const list = (o) => Object.entries(o || {}).map(([k, v]) => `${num(v)} ${esc(k)}`).join(', ') || D;
    return `<div class="q-gate-h">MODEL GATING</div>
      <div class="q-gate-big"><b class="down">Excluded ${num(sum(g.excluded))}</b> records from training · <b class="warn">down-weighted ${num(sum(g.downweighted))}</b></div>
      <div><span class="dim">EXCLUDED</span> ${list(g.excluded)}</div>
      <div><span class="dim">DOWN-WEIGHTED</span> ${list(g.downweighted)}</div>
      <div class="dim q-policy">${esc(g.policy || D)}</div>`;
  }

  function refs(r) {
    const fred = Object.entries(r.fred || {}).map(([k, v]) => `<span><span class="dim">${esc(k)}</span> ${esc(v ?? D)}</span>`).join('');
    return `<span><span class="dim">USDA BEEF CHOICE</span> ${usd(r.usda_beef_choice_cwt)}/cwt</span>
      <span><span class="dim">PORK CUTOUT</span> ${usd(r.usda_pork_cutout_cwt)}/cwt</span>
      <span><span class="dim">REPORT</span> ${esc(r.report_date || D)}</span>${fred}`;
  }

  function drawChart(el, bench) {
    if (chart) { chart.dispose(); chart = null; }
    const rows = (bench && bench.rows) || [];
    if (!window.echarts || !rows.length) { el.innerHTML = `<div class="dim q-empty">${rows.length ? 'Chart library unavailable' : 'No benchmark data'}</div>`; return; }
    const xs = [...new Set(rows.map((r) => r.corruption_pct))].sort((a, b) => a - b);
    const metrics = [...new Set(rows.map((r) => r.metric))];
    const series = [];
    [...new Set(rows.map((r) => `${r.model} ${r.metric}`))].forEach((key) => {
      const pick = rows.filter((r) => `${r.model} ${r.metric}` === key);
      const at = (x, f) => { const r = pick.find((p) => p.corruption_pct === x); return r ? r[f] : null; };
      // Separate y-axis per metric so AUC (0-1) and MAPE (%) do not squash each other.
      const metric = metrics.indexOf(pick[0].metric);
      series.push({ name: `${key} · no gating`, type: 'line', yAxisIndex: metric, data: xs.map((x) => at(x, 'no_gating')), lineStyle: { type: 'dashed' }, symbolSize: 4 });
      series.push({ name: `${key} · DQ gated`, type: 'line', yAxisIndex: metric, data: xs.map((x) => at(x, 'with_gating')), symbolSize: 4 });
    });
    const css = getComputedStyle(document.documentElement);
    const v = (n, f) => (css.getPropertyValue(n) || f).trim();
    const axis = { axisLine: { lineStyle: { color: v('--dim', '#7c8a86') } }, splitLine: { lineStyle: { color: 'rgba(245,196,81,.08)' } }, axisLabel: { color: v('--dim', '#7c8a86'), fontSize: 9 } };
    chart = window.echarts.init(el, null, { renderer: 'svg' });
    chart.setOption({
      color: [v('--down', '#ff5f63'), v('--up', '#69f0ae'), v('--warn', '#ffb84c'), v('--accent2', '#44ccff'), v('--purple', '#b388ff'), v('--accent', '#f5c451')],
      grid: { left: 40, right: 12 + 40 * Math.max(0, metrics.length - 1), top: 34, bottom: 28 },
      tooltip: { trigger: 'axis' },
      legend: { type: 'scroll', top: 0, textStyle: { color: v('--text', '#eef2f0'), fontSize: 9 }, itemWidth: 14, itemHeight: 6 },
      xAxis: { type: 'category', data: xs.map((x) => x + '%'), name: 'corruption', nameTextStyle: { color: v('--dim', '#7c8a86'), fontSize: 9 }, ...axis },
      yAxis: metrics.map((m, i) => ({ type: 'value', name: m, scale: true, position: i ? 'right' : 'left', offset: i > 1 ? 40 * (i - 1) : 0, nameTextStyle: { color: v('--dim', '#7c8a86'), fontSize: 9 }, ...axis, splitLine: { show: !i, ...axis.splitLine } })),
      series,
    });
  }

  function render() {
    if (!root) return;
    const q = (data && data.quality) || {};
    const o = q.overall || {};
    const dims = q.dimensions || [];
    const checks = q.checks || [];
    const nFail = checks.filter((c) => c.status === 'fail' || c.status === 'warn').length;
    const nCrit = checks.filter((c) => c.severity === 'critical').length;
    const open = new Set([...root.querySelectorAll('details[open]')].map((d) => d.dataset.i));
    root.innerHTML = `
      <div class="q-top">
        <div class="q-overall">${ring(o.score, o.grade)}
          <div class="q-overall-meta">
            <div class="q-h">DATA QUALITY</div>
            <div><b>${num(o.n_checks)}</b> <span class="dim">checks</span></div>
            <div><b class="${o.n_failed_critical ? 'down' : 'up'}">${num(o.n_failed_critical)}</b> <span class="dim">critical failing</span></div>
          </div></div>
        <div class="q-dims">${dims.length ? dims.map((d) => `<div class="q-dim">
            <span class="q-dim-n">${esc((d.name || D).toUpperCase())}</span>
            <span class="q-bar"><i class="${tone(d.score)}" style="width:${Math.max(0, Math.min(100, Number(d.score) || 0))}%"></i></span>
            <span class="q-dim-s ${tone(d.score)}">${num(d.score, 1)}</span></div>`).join('') : `<div class="dim">${D}</div>`}</div>
        <table class="q-ds-t"><thead><tr><th>DATASET</th><th class="r">ROWS</th><th class="r">SCORE</th><th class="r">CRIT</th></tr></thead>
          <tbody>${(q.datasets || []).map((d) => `<tr><td>${esc(d.name || D)}</td><td class="r">${num(d.rows)}</td>
            <td class="r ${tone(d.score)}">${num(d.score, 1)}</td><td class="r ${d.critical_failures ? 'down' : 'dim'}">${num(d.critical_failures)}</td></tr>`).join('') || `<tr><td colspan="4" class="dim">${D}</td></tr>`}</tbody></table>
      </div>
      <div class="q-mid">
        <div class="q-list">
          <div class="q-list-h"><span class="q-h">CHECKLIST</span>
            <span class="q-filters" role="group" aria-label="Filter checks">
              ${[['all', `ALL ${checks.length}`], ['failing', `FAILING ${nFail}`], ['critical', `CRITICAL ${nCrit}`]].map(([k, l]) =>
                `<button class="btn ghost" data-f="${k}" aria-pressed="${filter === k}">${l}</button>`).join('')}
            </span></div>
          <div class="q-groups">${checklist(checks)}</div>
        </div>
        <div class="q-side">
          <div class="q-gate">${gatingText(q.gating || {})}</div>
          <div class="q-bench"><div class="q-h">BENCHMARK · MODEL METRIC vs DATA CORRUPTION</div>
            <div class="q-chart"></div>
            <div class="q-sum">${esc((q.benchmark && q.benchmark.summary) || D)}</div></div>
        </div>
      </div>
      <div class="q-refs">${refs(q.references || {})}</div>`;
    root.querySelectorAll('details').forEach((d) => { if (open.has(d.dataset.i)) d.open = true; });
    root.querySelectorAll('.q-filters button').forEach((b) => { b.onclick = () => { filter = b.dataset.f; render(); }; });
    drawChart(root.querySelector('.q-chart'), q.benchmark);
  }

  function mount(el, snapshot) {
    root = el;
    el.classList.add('quality');
    data = snapshot || null;
    render();
    if (!mount.bound) { mount.bound = true; window.addEventListener('resize', () => chart && chart.resize()); }
  }
  function update(snapshot) { data = snapshot || null; render(); }

  window.QualityPanel = { mount, update };
})();
