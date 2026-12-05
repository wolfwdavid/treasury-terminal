// ECharts builders. Each takes a DOM id and snapshot-derived data; all degrade to a text note if ECharts failed to load.
const Charts = (() => {
  const C = { gold: '#f5c451', cyan: '#44ccff', up: '#69f0ae', down: '#ff5f63', warn: '#ffb84c', dim: '#7c8a86', text: '#eef2f0', grid: 'rgba(245,196,81,.08)' };
  const inst = {};
  const usdM = v => v == null || isNaN(v) ? '—' : `$${(v / 1e6).toFixed(2)}M`;
  const base = {
    backgroundColor: 'transparent', animationDuration: 600,
    textStyle: { fontFamily: 'IBM Plex Mono, monospace', color: C.dim, fontSize: 10 },
    tooltip: { trigger: 'axis', backgroundColor: '#0b1017', borderColor: 'rgba(245,196,81,.35)', textStyle: { color: C.text, fontSize: 10 } },
    grid: { left: 56, right: 16, top: 30, bottom: 28 },
  };
  const axis = extra => ({ axisLine: { lineStyle: { color: C.grid } }, splitLine: { lineStyle: { color: C.grid } }, axisLabel: { color: C.dim, fontSize: 9 }, ...extra });

  function draw(id, option) {
    const el = document.getElementById(id);
    if (!el) return;
    if (!window.echarts) { el.textContent = el.classList.contains('spark') ? '' : 'Charts unavailable (ECharts CDN not reachable)'; return; }
    if (!el.clientWidth) return; // hidden tab; redrawn when shown
    if (inst[id]?.getDom() !== el) { inst[id]?.dispose(); inst[id] = echarts.init(el, null, { renderer: 'canvas' }); } // el may be re-created by innerHTML
    inst[id].resize();
    inst[id].setOption({ ...base, ...option }, true);
  }

  function forecast(id, fc) {
    const w = fc?.weeks ?? [];
    const x = w.map(r => r.week_start?.slice(5) ?? '—');
    const act = fc?.actuals ?? [];
    const ax = act.map(a => a.week_start?.slice(5) ?? '—');
    const cats = [...ax, ...x];
    const pad = a => [...ax.map(() => null), ...a];
    const lo = pad(w.map(r => r.p5)), band = pad(w.map(r => r.p95 - r.p5));
    draw(id, {
      grid: { left: 56, right: 60, top: 52, bottom: 28 },
      legend: { top: 0, textStyle: { color: C.dim, fontSize: 9 }, data: ['P50', 'P5–P95', 'Wholesale AR', 'Retail POS', 'Vendor AP', 'Payroll + other', 'Held AP', 'Actual', 'Buffer'] },
      tooltip: { ...base.tooltip, valueFormatter: usdM },
      xAxis: axis({ type: 'category', data: cats }),
      yAxis: [axis({ type: 'value', scale: true, axisLabel: { color: C.dim, fontSize: 9, formatter: usdM } }),
               axis({ type: 'value', splitLine: { show: false }, axisLabel: { color: C.dim, fontSize: 9, formatter: usdM } })],
      series: [
        // stacked flows; older snapshots without the split fall back to the totals
        { name: 'Wholesale AR', type: 'bar', stack: 'in', yAxisIndex: 1, data: pad(w.map(r => r.receipts_ar ?? r.receipts)), itemStyle: { color: 'rgba(105,240,174,.28)' }, barGap: '10%' },
        { name: 'Retail POS', type: 'bar', stack: 'in', yAxisIndex: 1, data: pad(w.map(r => r.receipts_pos ?? 0)), itemStyle: { color: 'rgba(68,204,255,.35)' } },
        { name: 'Vendor AP', type: 'bar', stack: 'out', yAxisIndex: 1, data: pad(w.map(r => -(r.disb_vendor ?? 0))), itemStyle: { color: 'rgba(255,95,99,.38)' } },
        { name: 'Payroll + other', type: 'bar', stack: 'out', yAxisIndex: 1, data: pad(w.map(r => -(r.disb_other ?? r.disbursements))), itemStyle: { color: 'rgba(255,184,76,.3)' } },
        { name: 'Held AP', type: 'bar', stack: 'out', yAxisIndex: 1, data: pad(w.map(r => -(r.held_usd ?? 0))), itemStyle: { color: 'transparent', borderColor: C.down, borderType: 'dashed' } },
        { name: 'p5base', type: 'line', data: lo, stack: 'band', lineStyle: { opacity: 0 }, symbol: 'none', tooltip: { show: false } },
        { name: 'P5–P95', type: 'line', data: band, stack: 'band', lineStyle: { opacity: 0 }, symbol: 'none', areaStyle: { color: 'rgba(68,204,255,.16)' }, itemStyle: { color: C.cyan }, tooltip: { show: false } },
        { name: 'P50', type: 'line', data: pad(w.map(r => r.p50)), smooth: true, symbolSize: 4, lineStyle: { color: C.gold, width: 2 }, itemStyle: { color: C.gold } },
        { name: 'Actual', type: 'scatter', data: [...act.map(a => a.end_balance), ...x.map(() => null)], symbolSize: 8, itemStyle: { color: C.text } },
        { name: 'Buffer', type: 'line', data: cats.map(() => fc?.buffer ?? null), symbol: 'none', lineStyle: { color: C.down, type: 'dashed', width: 1.5 }, itemStyle: { color: C.down } },
      ],
    });
  }

  function spark(id, data, color = C.cyan) {
    draw(id, {
      grid: { left: 0, right: 0, top: 2, bottom: 2 }, tooltip: { show: false }, animation: false,
      xAxis: { type: 'category', show: false, data: (data ?? []).map((_, i) => i) },
      yAxis: { type: 'value', show: false, scale: true },
      series: [{ type: 'line', data: data ?? [], symbol: 'none', lineStyle: { color, width: 1.2 }, areaStyle: { color: color + '22' } }],
    });
  }

  function cusum(id, cust) {
    const dl = cust?.days_late ?? [], cs = cust?.cusum ?? [];
    const idx = dl.map((_, i) => i + 1);
    draw(id, { color: [C.down, C.gold],
      legend: { top: 0, textStyle: { color: C.dim, fontSize: 9 } },
      xAxis: axis({ type: 'category', data: idx, name: 'invoice #', nameTextStyle: { color: C.dim, fontSize: 9 } }),
      yAxis: [axis({ type: 'value', name: 'days late', nameTextStyle: { color: C.dim, fontSize: 9 } }), axis({ type: 'value', splitLine: { show: false }, name: 'CUSUM', nameTextStyle: { color: C.dim, fontSize: 9 } })],
      series: [
        { name: 'Days late', type: 'bar', data: dl, itemStyle: { color: p => (p.value > 3 ? 'rgba(255,95,99,.6)' : 'rgba(105,240,174,.45)') } },
        { name: 'CUSUM', type: 'line', yAxisIndex: 1, data: cs, symbol: 'none', lineStyle: { color: C.gold, width: 2 },
          markLine: cust?.alarm_idx == null ? undefined : { symbol: 'none', label: { color: C.down, formatter: 'ALARM' }, lineStyle: { color: C.down, type: 'dashed' }, data: [{ xAxis: cust.alarm_idx }] } },
      ],
    });
  }

  function waterfall(id, items) {
    const it = items ?? [];
    const last = it.length - 1;
    let run = 0;
    const baseS = [], pos = [], neg = [];
    it.forEach((d, i) => {
      const v = d.value ?? 0;
      if (i === 0 || i === last) { baseS.push(0); pos.push(v >= 0 ? v : null); neg.push(v < 0 ? -v : null); run = i === 0 ? v : run; return; }
      const start = run; run += v;
      baseS.push(Math.min(start, run)); pos.push(v >= 0 ? v : null); neg.push(v < 0 ? -v : null);
    });
    // shortcut: assumes running totals stay >= 0; a negative-crossing waterfall would need split bars.
    draw(id, {
      tooltip: { ...base.tooltip, formatter: p => { const d = it[p[0]?.dataIndex]; return `${d?.label ?? '—'}: ${usdM(d?.value)}`; } },
      xAxis: axis({ type: 'category', data: it.map(d => d.label) }),
      yAxis: axis({ type: 'value', axisLabel: { color: C.dim, fontSize: 9, formatter: usdM } }),
      series: [
        { type: 'bar', stack: 'w', data: baseS, itemStyle: { color: 'transparent' } },
        { type: 'bar', stack: 'w', data: pos, itemStyle: { color: p => (p.dataIndex === 0 || p.dataIndex === last ? C.gold : C.up) } },
        { type: 'bar', stack: 'w', data: neg, itemStyle: { color: C.down } },
      ],
    });
  }

  function fxBars(id, exp) {
    const e = exp ?? [];
    draw(id, {
      legend: { top: 0, textStyle: { color: C.dim, fontSize: 9 } },
      tooltip: { ...base.tooltip, valueFormatter: usdM },
      xAxis: axis({ type: 'category', data: e.map(r => r.ccy) }),
      yAxis: axis({ type: 'value', axisLabel: { color: C.dim, fontSize: 9, formatter: usdM } }),
      series: [
        { name: 'AR', type: 'bar', data: e.map(r => r.ar_usd), itemStyle: { color: 'rgba(105,240,174,.55)' } },
        { name: 'AP', type: 'bar', data: e.map(r => -r.ap_usd), itemStyle: { color: 'rgba(255,95,99,.55)' } },
        { name: 'Net', type: 'bar', data: e.map(r => r.net_usd), itemStyle: { color: C.gold } },
      ],
    });
  }

  addEventListener('resize', () => Object.values(inst).forEach(c => c.resize()));
  return { forecast, spark, cusum, waterfall, fxBars, resize: id => inst[id]?.resize(), C };
})();
