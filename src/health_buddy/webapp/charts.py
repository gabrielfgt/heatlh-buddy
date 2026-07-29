"""Gráficos SVG renderizados em Python (self-contained, sem JS nem libs).

As cores usam variáveis CSS (--hb-series-*, bandas), então os gráficos se adaptam
ao tema light/dark automaticamente. Todos retornam uma string SVG inline.
"""

from __future__ import annotations

from html import escape


def _clean(values: list[float | None]) -> list[float]:
    nums = [v for v in values if v is not None]
    fallback = sum(nums) / len(nums) if nums else 0.0
    return [float(v) if v is not None else fallback for v in values]


def _poly(values: list[float], w: float, h: float, m: float, ymin: float, ymax: float) -> str:
    n = len(values)
    if n < 2:
        return ""
    span = (ymax - ymin) or 1.0
    pts = []
    for i, v in enumerate(values):
        x = m + i * (w - 2 * m) / (n - 1)
        y = h - m - (v - ymin) / span * (h - 2 * m)
        pts.append(f"{x:.1f},{y:.1f}")
    return " ".join(pts)


def mini_trend(
    values: list[float | None],
    label: str,
    unit: str,
    ref: tuple[float, float] | None = None,
    color: str = "var(--hb-series-1)",
    width: int = 280,
    height: int = 96,
) -> str:
    vals = _clean(values)
    if not vals:
        return f'<div class="hb-chart-empty">{escape(label)}: sem dados</div>'
    m = 10.0
    lo, hi = min(vals), max(vals)
    if ref:
        lo, hi = min(lo, ref[0]), max(hi, ref[1])
    pad = (hi - lo) * 0.15 or 1.0
    ymin, ymax = lo - pad, hi + pad
    span = (ymax - ymin) or 1.0
    last = vals[-1]

    band = ""
    if ref:
        y_hi = height - m - (ref[1] - ymin) / span * (height - 2 * m)
        y_lo = height - m - (ref[0] - ymin) / span * (height - 2 * m)
        band = (
            f'<rect x="{m}" y="{y_hi:.1f}" width="{width - 2 * m}" height="{abs(y_lo - y_hi):.1f}" '
            f'fill="var(--hb-green-solid)" fill-opacity="0.08"/>'
        )
    poly = _poly(vals, width, height, m, ymin, ymax)
    lx = width - m
    ly = height - m - (last - ymin) / span * (height - 2 * m)
    out_of_range = ref and (last < ref[0] or last > ref[1])
    dot_color = "var(--hb-red-solid)" if out_of_range else color
    val_class = "hb-red-ink" if out_of_range else ""
    return f"""<svg viewBox="0 0 {width} {height}" class="hb-chart" role="img" aria-label="{escape(label)}">
  <text x="{m}" y="14" class="hb-chart-label">{escape(label)}</text>
  <text x="{width - m}" y="14" text-anchor="end" class="hb-chart-value {val_class}">{last:.0f}<tspan class="hb-chart-unit"> {escape(unit)}</tspan></text>
  {band}
  <polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
  <circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.2" fill="{dot_color}"/>
</svg>"""


def news2_line(values: list[int], width: int = 640, height: int = 180) -> str:
    if not values:
        return '<div class="hb-chart-empty">Sem NEWS2</div>'
    m = 24.0
    ymax = max(9, max(values))
    span = ymax or 1
    poly = _poly([float(v) for v in values], width, height, m, 0, ymax)

    def y(v):
        return height - m - v / span * (height - 2 * m)

    thr = ""
    for level, color, lbl in [(5, "var(--hb-amber-solid)", "5 · atenção"), (7, "var(--hb-red-solid)", "7 · emergência")]:
        yy = y(level)
        thr += (
            f'<line x1="{m}" y1="{yy:.1f}" x2="{width - m}" y2="{yy:.1f}" stroke="{color}" '
            f'stroke-width="1" stroke-dasharray="4 4" opacity="0.7"/>'
            f'<text x="{width - m}" y="{yy - 4:.1f}" text-anchor="end" class="hb-chart-label" fill="{color}">{lbl}</text>'
        )
    return f"""<svg viewBox="0 0 {width} {height}" class="hb-chart" role="img" aria-label="Escore NEWS2 ao longo do tempo">
  <line x1="{m}" y1="{height - m}" x2="{width - m}" y2="{height - m}" stroke="var(--hb-chart-axis)" stroke-width="1"/>
  {thr}
  <polyline points="{poly}" fill="none" stroke="var(--hb-mod-vital)" stroke-width="2.5" stroke-linejoin="round"/>
  <text x="{m}" y="16" class="hb-chart-label">NEWS2 (agregado)</text>
</svg>"""


def angle_chart(
    target: list[float], mirror: list[float], rep_indices: list[int],
    target_name: str = "alvo", mirror_name: str = "espelho",
    width: int = 640, height: int = 200,
) -> str:
    t, mm = _clean(target), _clean(mirror)
    if not t:
        return '<div class="hb-chart-empty">Sem série de ângulo</div>'
    m = 24.0
    allv = t + mm
    lo, hi = min(allv), max(allv)
    pad = (hi - lo) * 0.1 or 1.0
    ymin, ymax = lo - pad, hi + pad
    span = (ymax - ymin) or 1.0
    pt = _poly(t, width, height, m, ymin, ymax)
    pm = _poly(mm, width, height, m, ymin, ymax)

    marks = ""
    n = len(t)
    for idx in rep_indices:
        if 0 <= idx < n:
            x = m + idx * (width - 2 * m) / (n - 1)
            y = height - m - (t[idx] - ymin) / span * (height - 2 * m)
            marks += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="var(--hb-accent)"/>'
    return f"""<svg viewBox="0 0 {width} {height}" class="hb-chart" role="img" aria-label="Ângulo articular por quadro">
  <line x1="{m}" y1="{height - m}" x2="{width - m}" y2="{height - m}" stroke="var(--hb-chart-axis)" stroke-width="1"/>
  <polyline points="{pt}" fill="none" stroke="var(--hb-series-1)" stroke-width="2.5"/>
  <polyline points="{pm}" fill="none" stroke="var(--hb-series-2)" stroke-width="2" stroke-dasharray="5 3"/>
  {marks}
  <text x="{m}" y="16" class="hb-chart-label"><tspan fill="var(--hb-series-1)">━ {escape(target_name)}</tspan>  <tspan fill="var(--hb-series-2)">╌ {escape(mirror_name)}</tspan>  ● repetições</text>
</svg>"""


_MOD_COLOR = {
    "vital": "var(--hb-mod-vital)", "video": "var(--hb-mod-video)",
    "audio": "var(--hb-mod-audio)", "prescription": "var(--hb-mod-rx)",
}
_MOD_LABEL = {"vital": "Sinais vitais", "video": "Vídeo", "audio": "Áudio", "prescription": "Prescrições"}


def contribution_bars(contributions: dict[str, float], width: int = 420) -> str:
    if not contributions:
        return '<div class="hb-chart-empty">Sem contribuições</div>'
    items = sorted(contributions.items(), key=lambda kv: kv[1], reverse=True)
    maxv = max(v for _, v in items) or 1.0
    row_h, gap, label_w, pad = 30, 10, 108, 6
    height = pad * 2 + len(items) * row_h + (len(items) - 1) * gap
    bar_area = width - label_w - 56
    rows = ""
    for i, (mod, val) in enumerate(items):
        y = pad + i * (row_h + gap)
        bw = max(2.0, val / maxv * bar_area)
        color = _MOD_COLOR.get(mod, "var(--hb-accent)")
        label = _MOD_LABEL.get(mod, mod)
        rows += f"""
  <text x="0" y="{y + row_h * 0.65:.0f}" class="hb-chart-label">{escape(label)}</text>
  <rect x="{label_w}" y="{y}" width="{bw:.1f}" height="{row_h}" rx="4" fill="{color}"/>
  <text x="{label_w + bw + 8:.1f}" y="{y + row_h * 0.65:.0f}" class="hb-chart-value">{val:.2f}</text>"""
    return f'<svg viewBox="0 0 {width} {height}" class="hb-chart" role="img" aria-label="Contribuição por modalidade">{rows}</svg>'


def sparkline(values: list[float], width: int = 120, height: int = 26, color: str = "var(--hb-mod-vital)") -> str:
    vals = _clean(values)
    if len(vals) < 2:
        return ""
    m = 2.0
    lo, hi = min(vals), max(vals)
    poly = _poly(vals, width, height, m, lo, hi if hi != lo else lo + 1)
    return (
        f'<svg viewBox="0 0 {width} {height}" class="hb-spark" preserveAspectRatio="none" aria-hidden="true">'
        f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="1.5"/></svg>'
    )
