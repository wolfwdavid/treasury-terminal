// Data-quality checklist panel. Usage: QualityPanel.mount(el, snapshot); QualityPanel.update(snapshot)
// Renders snapshot.quality. Needs web/styles.css (.chip, .panel, CSS vars) and web/panels/quality.css.
(function () {
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const D = '—';
  const num = (n, d = 0) => (n == null || isNaN(n) ? D : Number(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d }));
  const pct = (r) => (r == null || isNaN(r) ? D : (r * 100).toFixed(1) + '%');
  const usd = (n) => (n == null || isNaN(n) ? D : '$' + num(n, 2));
  const tone = (s) => (s == null ? 'dim' : s >= 90 ? 'up' : s >= 75 ? 'warn' : 'down');
  const ICON = { pass: '✓', warn: '⚠', fail: '✗', 'n/a': '–' };
  const STATUS_TONE = { pass: 'up', warn: 'warn', fail: 'down' };
  const SEV_TONE = { critical: 'down', major: 'warn', minor: 'dim' };
  const DIMS = ['completeness', 'validity', 'accuracy', 'consistency', 'timeliness', 'uniqueness', 'integrity', 'plausibility'];
  // Framework short labels; the engine's free-text name is matched loosely so "ISO/IEC 25012" and "ISO 25012" both land.
  const FW = [['DAMA', /dama/i], ['ISO 25012', /25012/], ['BCBS 239', /239/], ['SOX/IPE', /sox|ipe/i], ['SR 11-7', /11-7/]];
  const fwKey = (name) => (FW.find(([, re]) => re.test(name || '')) || [name || D])[0];
  const fws = (c) => (Array.isArray(c.frameworks) ? c.frameworks : []).map((f) => ({ key: fwKey(f.name), ref: f.ref || '' }));
  const packOf = (c) => String(c.pack || 'core').toLowerCase();
  const packLabel = (p) => (p === 'core' ? 'CORE' : `${p.toUpperCase()} PACK`);

  let root = null, filter = 'all', fwFilter = 'all', data = null, charts = [], disabledPacks = new Set();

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
    const na = st === 'n/a';
    const reason = c.reason || c.na_reason || (na && packOf(c) !== 'core' && disabledPacks.has(packOf(c)) ? 'pack disabled' : na ? 'input data unavailable' : '');
    const tags = (packOf(c) !== 'core' ? `<span class="chip q-pack">${esc(packLabel(packOf(c)))}</span>` : '')
      + fws(c).map((f) => `<span class="chip q-fw" title="${esc(f.key)}${f.ref ? ': ' + esc(f.ref) : ''}">${esc(f.key)}</span>`).join('');
    return `<details class="q-check ${na ? 'q-na' : STATUS_TONE[st] || 'dim'}" data-i="${i}">
      <summary>
        <span class="q-ico ${STATUS_TONE[st] || 'dim'}" aria-label="${esc(st || 'unknown')}${reason ? ': ' + esc(reason) : ''}"${reason ? ` title="${esc(reason)}"` : ''}>${ICON[st] || '·'}</span>
        <span class="q-rule">${esc(c.rule || c.id || D)}</span>
        <span class="q-meta">
          <span class="q-ds dim">${esc(c.dataset || D)}</span>
          <span class="q-rate"${na ? ` title="${esc(reason)}"` : ''}>${na ? `<span class="dim">n/a · ${esc(reason)}</span>` : `${rate == null || isNaN(rate) ? D : (Math.floor(rate * 10000) / 100).toFixed(2) + '%'} <span class="dim">(${num(c.passed)}/${total ? num(total) : D})</span>`}</span>
          <span class="chip ${SEV_TONE[c.severity] || 'dim'}">${esc((c.severity || D).toUpperCase())}</span>
          ${(c.used_by || []).map((m) => `<span class="chip q-model">${esc(m)}</span>`).join('')}
        </span>
        ${tags ? `<span class="q-tags">${tags}</span>` : ''}
      </summary>
      <div class="q-detail">
        <div><span class="dim">ID</span> ${esc(c.id || D)} <span class="dim">· THRESHOLD</span> ${pct(c.threshold)} <span class="dim">· FAILED</span> ${num(c.failed)}</div>
        ${fws(c).length ? `<div><span class="dim">FRAMEWORKS</span> ${fws(c).map((f) => `${esc(f.key)}${f.ref ? ' <span class="dim">(' + esc(f.ref) + ')</span>' : ''}`).join(' · ')}</div>` : ''}
        <div><span class="dim">EXAMPLES</span> ${ex.length ? ex.map((e) => `<code>${esc(e)}</code>`).join(' ') : D}</div>
        <div><span class="dim">FIX</span> ${esc(c.fix_hint || D)}</div>
      </div></details>`;
  }

  function checklist(checks) {
    const shown = checks.map((c, i) => [c, i]).filter(([c]) =>
      (filter === 'failing' ? (c.status === 'fail' || c.status === 'warn') : filter === 'critical' ? c.severity === 'critical' : true)
      && (fwFilter === 'all' || fws(c).some((f) => f.key === fwFilter)));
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
    return `<span><span class="dim">USDA BEEF CHOICE (meat pack)</span> ${usd(r.usda_beef_choice_cwt)}/cwt</span>
      <span><span class="dim">PORK CUTOUT (meat pack)</span> ${usd(r.usda_pork_cutout_cwt)}/cwt</span>
      <span><span class="dim">REPORT</span> ${esc(r.report_date || D)}</span>${fred}`;
  }

  // One small multiple per headline metric: AR model AUC (higher is better), POS forecast MAPE (lower is better).
  const MODEL_NAME = { ar_ontime_lr: 'AR on-time model', pos_sales: 'POS sales forecast', LR: 'AR late-payment model', POS: 'POS sales forecast' };
  function benchPanels(rows) {
    return [['AUC', 'higher is better'], ['MAPE', 'lower is better']].map(([metric, hint]) => {
      const model = (rows.find((r) => r.metric === metric) || {}).model;
      const pick = rows.filter((r) => r.model === model && r.metric === metric).sort((a, b) => a.corruption_pct - b.corruption_pct);
      // MAPE arrives as a fraction from the engine and as percent in older fixtures; show percent either way.
      const k = metric === 'MAPE' && pick.every((r) => Math.abs(r.no_gating ?? 0) <= 1.5 && Math.abs(r.with_gating ?? 0) <= 1.5) ? 100 : 1;
      return { metric, hint, model, k, pick };
    }).filter((p) => p.pick.length);
  }
  function headline(panels, summary) {
    if (summary) return summary;
    const parts = panels.map((p) => { const r = p.pick[p.pick.length - 1], d = p.metric === 'AUC' ? 3 : 1;
      return `${p.metric} ${num(r.no_gating * p.k, d)} ungated vs ${num(r.with_gating * p.k, d)} gated`; });
    return parts.length ? `At ${num(panels[0].pick[panels[0].pick.length - 1].corruption_pct)}% corrupted records: ${parts.join('; ')}.` : D;
  }

  function drawCharts(el, panels) {
    charts.forEach((c) => c.dispose()); charts = [];
    if (!window.echarts || !panels.length) { el.innerHTML = `<div class="dim q-empty">${panels.length ? 'Chart library unavailable' : 'No benchmark data'}</div>`; return; }
    const css = getComputedStyle(document.documentElement);
    const v = (n, f) => (css.getPropertyValue(n) || f).trim();
    const dim = v('--dim', '#7c8a86');
    const axis = { axisLine: { lineStyle: { color: dim } }, splitLine: { lineStyle: { color: 'rgba(245,196,81,.08)' } }, axisLabel: { color: dim, fontSize: 9 }, nameTextStyle: { color: dim, fontSize: 9 } };
    el.innerHTML = panels.map((p) => `<div class="q-sm"><div class="q-sm-h">${esc(MODEL_NAME[p.model] || p.model)} · ${esc(p.metric)}${p.metric === 'MAPE' ? ' %' : ''} <span class="dim">(${p.hint})</span></div><div class="q-sm-c"></div></div>`).join('');
    el.querySelectorAll('.q-sm-c').forEach((box, i) => {
      const p = panels[i], d = p.metric === 'AUC' ? 3 : 1;
      const c = window.echarts.init(box, null, { renderer: 'svg' });
      c.setOption({
        grid: { left: 40, right: 10, top: 8, bottom: 34 },
        tooltip: { trigger: 'axis', valueFormatter: (x) => num(x, d) },
        xAxis: { type: 'category', data: p.pick.map((r) => r.corruption_pct + '%'), name: 'records corrupted', nameLocation: 'middle', nameGap: 20, ...axis },
        yAxis: { type: 'value', scale: true, ...axis, axisLabel: { ...axis.axisLabel, formatter: (x) => num(x, p.metric === 'AUC' ? 2 : 1) } },
        series: [
          { name: 'no gating', type: 'line', data: p.pick.map((r) => r.no_gating * p.k), color: v('--down', '#ff5f63'), lineStyle: { type: 'dashed' }, symbolSize: 4 },
          { name: 'with DQ gating', type: 'line', data: p.pick.map((r) => r.with_gating * p.k), color: v('--up', '#69f0ae'), symbolSize: 4 },
        ],
      });
      charts.push(c);
    });
  }

  function packs(q, checks) {
    // Prefer the engine's packs list; fall back to counting check.pack (old snapshots have no packs: everything is core).
    const list = Array.isArray(q.packs) && q.packs.length ? q.packs
      : [...new Set(checks.map(packOf))].map((name) => ({ name, enabled: true, n_checks: checks.filter((c) => packOf(c) === name).length }));
    return list.map((p) => { const name = String(p.name || 'core').toLowerCase();
      return `<span class="q-packi ${p.enabled === false ? 'dim' : ''}"><b>${esc(packLabel(name))}</b> ${num(p.n_checks)} checks${name === 'core' ? '' : ` — ${p.enabled === false ? 'disabled' : 'enabled'}`}</span>`; }).join('<span class="dim"> · </span>');
  }

  function render() {
    if (!root) return;
    const q = (data && data.quality) || {};
    const o = q.overall || {};
    const dims = q.dimensions || [];
    const checks = q.checks || [];
    const nFail = checks.filter((c) => c.status === 'fail' || c.status === 'warn').length;
    const nCrit = checks.filter((c) => c.severity === 'critical').length;
    disabledPacks = new Set((q.packs || []).filter((p) => p.enabled === false).map((p) => String(p.name).toLowerCase()));
    const fwCount = (k) => checks.filter((c) => fws(c).some((f) => f.key === k)).length;
    const panels = benchPanels((q.benchmark && q.benchmark.rows) || []);
    const open = new Set([...root.querySelectorAll('details[open]')].map((d) => d.dataset.i));
    root.innerHTML = `
      <div class="q-top">
        <div class="q-overall">${ring(o.score, o.grade)}
          <div class="q-overall-meta">
            <div class="q-h">DATA QUALITY</div>
            <div><b>${num(o.n_checks)}</b> <span class="dim">checks</span></div>
            <div><b class="${o.n_failed_critical ? 'down' : 'up'}">${num(o.n_failed_critical)}</b> <span class="dim">critical failing</span></div>
            ${o.grade_note ? `<div class="dim" title="Scorecard rule: open critical issues cap the grade at C regardless of pass rate">${esc(o.grade_note)}</div>` : ''}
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
          <div class="q-packs">${packs(q, checks)}</div>
          <div class="q-filters q-fwf" role="group" aria-label="Filter by framework"><span class="dim">FRAMEWORK</span>
            ${[['all', 'ALL'], ...FW.map(([k]) => [k, `${k === 'SOX/IPE' ? 'SOX-IPE' : k} ${fwCount(k)}`])].map(([k, l]) =>
              `<button class="btn ghost" data-fw="${esc(k)}" aria-pressed="${fwFilter === k}">${esc(l)}</button>`).join('')}
          </div>
          <div class="q-groups">${checklist(checks)}</div>
        </div>
        <div class="q-side">
          <div class="q-gate">${gatingText(q.gating || {})}</div>
          <div class="q-bench"><div class="q-h">BENCHMARK · DOES DQ GATING PROTECT THE MODELS?</div>
            <div class="q-sum">${esc(headline(panels, q.benchmark && q.benchmark.summary))}</div>
            <div class="q-legend"><span><i class="q-l-no"></i>no gating</span><span><i class="q-l-gt"></i>with DQ gating</span></div>
            <div class="q-chart"></div></div>
        </div>
      </div>
      <div class="q-refs">${refs(q.references || {})}</div>`;
    root.querySelectorAll('details').forEach((d) => { if (open.has(d.dataset.i)) d.open = true; });
    root.querySelectorAll('[data-f]').forEach((b) => { b.onclick = () => { filter = b.dataset.f; render(); }; });
    root.querySelectorAll('[data-fw]').forEach((b) => { b.onclick = () => { fwFilter = b.dataset.fw; render(); }; });
    drawCharts(root.querySelector('.q-chart'), panels);
  }

  function mount(el, snapshot) {
    root = el;
    el.classList.add('quality');
    data = snapshot || null;
    render();
    if (!mount.bound) { mount.bound = true; window.addEventListener('resize', () => charts.forEach((c) => c.resize())); }
  }
  function update(snapshot) { data = snapshot || null; render(); }

  window.QualityPanel = { mount, update };
})();
