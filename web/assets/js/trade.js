/* Trade network page: UN Comtrade flows drawn as curved arcs on a world map. */
(() => {
  const el = document.getElementById('trade-map');
  if (!el || typeof L === 'undefined') return;

  // Same CARTO Positron basemap as assets/js/map.js.
  const TILES = 'https://basemaps.cartocdn.com/rastertiles/light_all/{z}/{x}/{y}.png?key=cb1_5f90_1_2200dcf519089dbbd5552a5c';
  const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions" target="_blank" rel="noopener">CARTO</a>';

  // Imports warm, exports cool; both carry a text label in the legend and table.
  const COLORS = { M: '#b26a1f', X: '#1f5f8b' };
  const FLOW_LABEL = { M: 'Import', X: 'Export' };
  const REPORTER_FILL = '#166a4f';

  const statusEl = document.getElementById('trade-status');
  const tbodyEl = document.querySelector('#trade-table tbody');
  const hsEl = document.getElementById('trade-hs');
  const yearEl = document.getElementById('trade-year');
  const flowEls = Array.from(document.querySelectorAll('[data-trade-flow]'));

  const usd = (v) => {
    if (v == null || Number.isNaN(v)) return '–';
    if (v >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
    if (v >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
    if (v >= 1e3) return `$${(v / 1e3).toFixed(0)}k`;
    return `$${v.toFixed(0)}`;
  };
  const kg = (v) => {
    if (v == null || Number.isNaN(v)) return '–';
    if (v >= 1e9) return `${(v / 1e9).toFixed(1)} kt`;
    if (v >= 1e6) return `${(v / 1e6).toFixed(0)} t`;
    if (v >= 1e3) return `${(v / 1e3).toFixed(0)} kg`;
    return `${v.toFixed(0)} kg`;
  };
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[c]);

  const map = L.map(el, {
    minZoom: 2, maxZoom: 7, worldCopyJump: true, attributionControl: false,
  }).setView([12, 100], 2);

  L.tileLayer(TILES, { maxZoom: 7 }).addTo(map);
  L.control.attribution({ position: 'bottomright', prefix: false })
    .addAttribution(ATTRIBUTION).addTo(map);
  L.control.scale({ imperial: false, position: 'bottomright' }).addTo(map);

  const layer = L.layerGroup().addTo(map);

  let nodesByIso = new Map();
  let allLinks = [];

  function selectedFlows() {
    const on = flowEls.filter((c) => c.checked).map((c) => c.value);
    return on.length ? on : ['M', 'X'];
  }

  function visibleLinks() {
    const flows = selectedFlows();
    const hs = hsEl.value;
    const year = yearEl.value;
    return allLinks.filter((l) => flows.includes(l.flow)
      && (!hs || l.cmdCode === hs)
      && (!year || l.period === year));
  }

  // Quadratic curve bowed perpendicular to the chord, so A->B and B->A separate.
  function arcPoints(a, b) {
    const z = map.getZoom();
    const p1 = map.project([a.lat, a.lon], z);
    const p2 = map.project([b.lat, b.lon], z);
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const dist = Math.hypot(dx, dy) || 1;
    const bow = Math.min(110, dist * 0.26);
    const cx = (p1.x + p2.x) / 2 - (dy / dist) * bow;
    const cy = (p1.y + p2.y) / 2 + (dx / dist) * bow;

    const pts = [];
    for (let t = 0; t <= 1.0001; t += 0.05) {
      const u = 1 - t;
      const x = u * u * p1.x + 2 * u * t * cx + t * t * p2.x;
      const y = u * u * p1.y + 2 * u * t * cy + t * t * p2.y;
      pts.push(map.unproject([x, y], z));
    }
    return pts;
  }

  function render() {
    const links = visibleLinks();
    layer.clearLayers();

    const totals = new Map();
    let maxLink = 0;
    let maxNode = 0;

    for (const l of links) {
      const s = nodesByIso.get(l.source);
      const t = nodesByIso.get(l.target);
      if (!s || !t) continue;
      maxLink = Math.max(maxLink, l.value_usd);
      totals.set(l.source, (totals.get(l.source) || 0) + l.value_usd);
      totals.set(l.target, (totals.get(l.target) || 0) + l.value_usd);
    }
    for (const v of totals.values()) maxNode = Math.max(maxNode, v);

    for (const l of links) {
      const s = nodesByIso.get(l.source);
      const t = nodesByIso.get(l.target);
      if (!s || !t) continue;
      const weight = 0.6 + 3.4 * Math.sqrt(l.value_usd / (maxLink || 1));
      const tip = `<strong>${esc(l.material || l.cmdCode)}</strong> · `
        + `${esc(FLOW_LABEL[l.flow] || l.flow)}<br>`
        + `${esc(s.name)} &rarr; ${esc(t.name)}<br>`
        + `${usd(l.value_usd)} · ${kg(l.net_wgt_kg)}`
        + (l.uv_usd_per_kg ? ` · ${l.uv_usd_per_kg.toFixed(2)} USD/kg` : '');
      L.polyline(arcPoints(s, t), {
        color: COLORS[l.flow] || '#666', weight, opacity: 0.45, interactive: true,
      }).bindTooltip(tip, { sticky: true }).addTo(layer);
    }

    for (const [iso, total] of totals) {
      const n = nodesByIso.get(iso);
      const radius = 3 + 15 * Math.sqrt(total / (maxNode || 1));
      const tip = `<strong>${esc(n.name)}</strong><br>${usd(total)}`
        + (n.reporter ? '<br><span class="text-muted">Mekong reporter</span>' : '');
      L.circleMarker([n.lat, n.lon], {
        radius,
        color: n.reporter ? REPORTER_FILL : '#3c3c3c',
        weight: n.reporter ? 2 : 1,
        fillColor: n.reporter ? REPORTER_FILL : '#8a8a8a',
        fillOpacity: n.reporter ? 0.85 : 0.55,
      }).bindTooltip(tip, { sticky: true }).addTo(layer);
    }

    const reporters = new Set(links.map((l) => l.reporter));
    statusEl.textContent = links.length
      ? `${links.length} flows · ${totals.size} countries · ${reporters.size} reporters`
      : 'No flows match the selected filters.';

    renderTable(links);
  }

  function renderTable(links) {
    if (!tbodyEl) return;
    const top = links.slice().sort((a, b) => b.value_usd - a.value_usd).slice(0, 12);
    if (!top.length) {
      tbodyEl.innerHTML = '<tr><td colspan="6" class="text-muted">No flows match the selected filters.</td></tr>';
      return;
    }
    tbodyEl.innerHTML = top.map((l) => {
      const s = nodesByIso.get(l.source);
      const t = nodesByIso.get(l.target);
      const uv = l.uv_usd_per_kg == null ? '–' : l.uv_usd_per_kg.toFixed(2);
      return `<tr><td>${esc(l.material || l.cmdCode)}</td>`
        + `<td>${esc(s ? s.name : l.source)} &rarr; ${esc(t ? t.name : l.target)}</td>`
        + `<td>${esc(FLOW_LABEL[l.flow] || l.flow)}</td>`
        + `<td class="text-end">${usd(l.value_usd)}</td>`
        + `<td class="text-end">${kg(l.net_wgt_kg)}</td>`
        + `<td class="text-end">${uv}</td></tr>`;
    }).join('');
  }

  function fillSelect(select, values, materials) {
    if (!select) return;
    const labels = new Map((materials || []).map((m) => [m.code, m.label]));
    let html = values.map((v) => `<option value="${esc(v)}">${esc(v)}${labels.has(v) ? `: ${esc(labels.get(v))}` : ''}</option>`).join('');
    if (materials) html = '<option value="">All materials</option>' + html;
    select.innerHTML = html;
  }

  fetch('data/comtrade_network.json')
    .then((resp) => {
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      return resp.json();
    })
    .then((data) => {
      nodesByIso = new Map(data.nodes.map((n) => [n.iso3, n]));
      allLinks = data.links || [];

      fillSelect(hsEl, (data.meta && data.meta.hs_codes) || [], ((data.meta && data.meta.materials) || []));
      fillSelect(yearEl, (data.meta && data.meta.periods) || []);
      if (yearEl) yearEl.value = yearEl.options[yearEl.options.length - 1] ? yearEl.options[yearEl.options.length - 1].value : '';

      const bounds = L.latLngBounds(data.nodes.map((n) => [n.lat, n.lon]));
      if (bounds.isValid()) map.fitBounds(bounds.pad(0.15), { maxZoom: 4 });

      [hsEl, yearEl].forEach((s) => s && s.addEventListener('change', render));
      flowEls.forEach((c) => c.addEventListener('change', render));
      map.on('zoomend', render);

      render();
    })
    .catch((err) => {
      if (statusEl) statusEl.textContent = `Trade data unavailable (${err.message}). Run scripts/fetch_comtrade_unit_values.py then scripts/build_trade_network.py.`;
      if (tbodyEl) tbodyEl.innerHTML = '<tr><td colspan="6" class="text-muted">No data loaded.</td></tr>';
    });
})();
