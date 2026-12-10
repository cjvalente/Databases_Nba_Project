/* Tiny dependency-free SVG charts. Colors come from CSS variables so they follow light/dark mode. */
const Charts = (() => {
  const e = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const nice = (max) => {
    if (!(max > 0)) return 1;
    const p = 10 ** Math.floor(Math.log10(max));
    const n = max / p;
    return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p;
  };
  const short = (s, n = 22) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

  /* items: [{ label, value, text? }] */
  function bar(items, opts = {}) {
    if (!items.length) return `<p class="hint">Nothing to chart yet.</p>`;
    const W = 640, rowH = 28, left = 160, right = 56, top = 6;
    const H = top * 2 + items.length * rowH;
    const max = nice(Math.max(...items.map((i) => i.value)));
    const rows = items.map((it, i) => {
      const y = top + i * rowH;
      const w = Math.max(2, ((W - left - right) * it.value) / max);
      const text = it.text ?? it.value;
      return `<g><text x="${left - 8}" y="${y + 18}" text-anchor="end">${e(short(it.label))}</text>` +
        `<rect class="bar" x="${left}" y="${y + 5}" width="${w.toFixed(1)}" height="${rowH - 10}" rx="4">` +
        `<title>${e(it.label)}: ${e(text)}</title></rect>` +
        `<text class="val" x="${(left + w + 6).toFixed(1)}" y="${y + 18}">${e(text)}</text></g>`;
    }).join("");
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${e(opts.title || "Bar chart")}">${rows}</svg>`;
  }

  /* series: [{ name, values: [number|null] }], labels: ["2018-19", ...] */
  function line(series, labels, opts = {}) {
    const all = series.flatMap((s) => s.values).filter((v) => v != null);
    if (!all.length) return `<p class="hint">Nothing to chart yet.</p>`;
    const W = 640, H = 290, l = 44, r = 18, t = 38, b = 44;
    const max = nice(Math.max(...all));
    const n = labels.length;
    const x = (i) => (n === 1 ? l + (W - l - r) / 2 : l + ((W - l - r) * i) / (n - 1));
    const y = (v) => t + (H - t - b) * (1 - v / max);

    let out = "";
    for (let k = 0; k <= 4; k++) {
      const v = (max * k) / 4, yy = y(v);
      out += `<line class="gridline" x1="${l}" x2="${W - r}" y1="${yy}" y2="${yy}"/>` +
        `<text x="${l - 6}" y="${yy + 4}" text-anchor="end">${Number.isInteger(v) ? v : v.toFixed(1)}</text>`;
    }
    const step = Math.ceil(n / 10);
    labels.forEach((lab, i) => {
      if (i % step === 0) out += `<text x="${x(i)}" y="${H - b + 18}" text-anchor="middle">${e(String(lab).slice(2))}</text>`;
    });
    series.forEach((s, si) => {
      let run = [];
      const flush = () => {
        if (run.length > 1) out += `<polyline class="s${si}" points="${run.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ")}"/>`;
        run = [];
      };
      s.values.forEach((v, i) => (v == null ? flush() : run.push([x(i), y(v)])));
      flush();
      s.values.forEach((v, i) => {
        if (v != null) out += `<circle class="s${si}" cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="3.5"><title>${e(s.name)} ${e(labels[i])}: ${v}</title></circle>`;
      });
      out += `<rect class="s${si}" x="${l + si * 90}" y="10" width="10" height="10" rx="2" stroke="none"/>` +
        `<text x="${l + si * 90 + 15}" y="19">${e(s.name)}</text>`;
    });
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${e(opts.title || "Line chart")}">${out}</svg>`;
  }

  return { bar, line };
})();
