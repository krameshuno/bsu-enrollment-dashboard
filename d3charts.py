"""D3.js charts for the Streamlit dashboard (shared design with the econ and Buffett dashboards).

Each function builds a small self-contained HTML page (D3 from a CDN plus the
chart code below) and renders it with st.iframe. Charts use a
dark theme and the IBM colorblind-safe palette, label their peak and low points,
and show a tooltip on hover.

Chart types:
    line_chart    lines over time, with peak, low, and latest-value labels
    bar_chart     signed bars (blue up, orange down), optional average line
    hbar_chart    ranked horizontal bars with value labels
    heatmap       rows x columns grid on a diverging scale, extremes outlined
"""

from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Sequence

import streamlit as st

# IBM colorblind-safe palette, checked for contrast on the dark background.
BLUE, MAGENTA, GOLD, PURPLE, ORANGE = "#648FFF", "#DC267F", "#C98A00", "#785EF0", "#FE6100"

THEME = {
    "bg": "#161616",
    "text": "#F4F4F4",
    "muted": "#A8A8A8",
    "grid": "#333333",
    "axis": "#6F6F6F",
    "neutral": "#3D3D3D",    # diverging midpoint: visible against the background
    "positive": BLUE,
    "negative": ORANGE,
}

D3_URLS = [
    "https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js",
    "https://unpkg.com/d3@7.9.0/dist/d3.min.js",
]


@lru_cache(maxsize=1)
def _inline_d3() -> str | None:
    """Optional: set D3_JS_PATH to a local d3.min.js to work without the CDN."""
    path = os.environ.get("D3_JS_PATH")
    return Path(path).read_text() if path and Path(path).exists() else None


def _num(v):
    """JSON-safe number: NaN and None become null."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else round(f, 4)


def _nums(values) -> list:
    return [_num(v) for v in values]


def _dates(values) -> list[str]:
    return [v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else str(v) for v in values]


def _render(kind: str, spec: dict, height: int) -> None:
    spec = {**spec, "height": height}
    payload = json.dumps(spec).replace("</", "<\\/")
    theme = json.dumps(THEME)
    html = (
        _TEMPLATE.replace("__THEME__", theme)
        .replace("__SPEC__", payload)
        .replace("__KIND__", kind)
        .replace("__D3_URLS__", json.dumps(D3_URLS))
        .replace("__D3_INLINE__", (_inline_d3() or "").replace("</script", "<\\/script"))
        .replace("__BG__", THEME["bg"])
        .replace("__TEXT__", THEME["text"])
    )
    st.iframe(html, height=height + 8)


# ---------------------------------------------------------------------------
# Public chart functions
# ---------------------------------------------------------------------------
def line_chart(dates, series: Sequence[dict], *, y_label: str = "", fmt: str = ".1f",
               suffix: str = "", height: int = 320, ref_line: dict | None = None,
               date_format: str = "%b %Y", tip_date_format: str | None = None,
               band: dict | None = None, categories: bool = False, step: bool = False) -> None:
    """series: [{"label", "color", "values", optional "dashed": bool,
                 "annotate": True | False | "latest" (end value only, for busy multi-line charts)}]

    date_format labels dates in annotations (D3 time format, e.g. "%b %-d, %Y" for weekly
    data); tip_date_format does the same in the hover tooltip and defaults to date_format.
    band: {"label", "color", "lower", "upper"} drawn as a shaded range under the lines.
    categories: treat `dates` as plain category labels (e.g. bond maturities).
    step: draw lines as steps (for rates that change on set dates).
    """
    _render("line", {
        "x": [str(d) for d in dates] if categories else _dates(dates),
        "xType": "point" if categories else "time",
        "step": step,
        "band": None if band is None else {**band, "lower": _nums(band["lower"]),
                                           "upper": _nums(band["upper"])},
        "series": [{"label": s["label"], "color": s["color"], "values": _nums(s["values"]),
                    "dashed": bool(s.get("dashed")), "annotate": s.get("annotate", True)}
                   for s in series],
        "yLabel": y_label, "fmt": fmt, "suffix": suffix, "refLine": ref_line,
        "dateFmt": date_format, "tipDateFmt": tip_date_format or date_format,
    }, height)


def bar_chart(categories, values, *, dates: bool = True, y_label: str = "", fmt: str = ".1f",
              suffix: str = "", height: int = 320, overlay: dict | None = None,
              value_label: str = "Value", up_color: str | None = None,
              down_color: str | None = None) -> None:
    """Signed vertical bars. overlay: {"label", "color", "values"} drawn as a line.

    Bars above zero are blue and below zero orange; up_color/down_color swap that for
    measures where a rise is unfavorable (for example, debt added).
    """
    _render("bar", {
        "x": _dates(categories) if dates else [str(c) for c in categories],
        "isDate": dates,
        "values": _nums(values),
        "overlay": None if overlay is None else {**overlay, "values": _nums(overlay["values"])},
        "yLabel": y_label, "fmt": fmt, "suffix": suffix, "valueLabel": value_label,
        "upColor": up_color, "downColor": down_color,
    }, height)


def dumbbell_chart(labels, a, b, *, a_name: str, b_name: str, fmt: str = ",.0f",
                   row_height: int = 36) -> None:
    """Two values per row (semester A and B) joined by a line; the right column gives the
    difference. The line is blue when B is higher and orange when it is lower."""
    labels = [str(l) for l in labels]
    _render("dumbbell", {"labels": labels, "a": _nums(a), "b": _nums(b), "aName": a_name, "bName": b_name,
                         "aColor": PURPLE, "bColor": GOLD, "upColor": BLUE, "downColor": ORANGE, "fmt": fmt},
            34 + row_height * len(labels) + 40)


def treemap_chart(items: list[dict], *, unit: str = "", fmt: str = ",.0f", height: int = 470, share_of: str = "") -> None:
    """One tile per item, area = value. items: [{"label", "value", "color", "note", "share"}]."""
    _render("treemap", {"items": [{**i, "value": float(i["value"] or 0)} for i in items], "unit": unit, "fmt": fmt,
                        "shareOf": share_of}, height)


def hbar_chart(labels, values, *, x_label: str = "", fmt: str = ".1f", suffix: str = "",
               row_height: int = 26, signed: bool = True, prefix: str = "",
               highlight: Sequence[str] = (), colors: Sequence[str] | None = None) -> None:
    """Horizontal bars. signed=False drops the + sign (for levels such as prices);
    highlight: labels drawn in gold to stand apart (for example, today's price);
    colors: one color per bar, overriding the blue/orange default."""
    labels = [str(l) for l in labels]
    height = 40 + row_height * len(labels) + 30
    _render("hbar", {
        "labels": labels, "values": _nums(values),
        "xLabel": x_label, "fmt": fmt, "suffix": suffix, "signed": signed, "prefix": prefix,
        "highlight": list(highlight), "colors": list(colors) if colors else None,
    }, height)


def heatmap(rows: Sequence[str], cols: Sequence, values, *, cols_are_dates: bool = False,
            fmt: str = ".1f", suffix: str = "", center: float = 0.0, legend_label: str = "",
            low_color: str = ORANGE, high_color: str = BLUE, row_height: int = 24,
            clamp_quantile: float = 0.95, show_values: str = "auto", signed: bool = False,
            hide=None, calendar: bool = False, text=None, tips=None, extremes: bool = True,
            legend_ticks: Sequence[str] | None = None, missing_label: str = "Not published",
            sequential: bool = False) -> None:
    """values: list of rows, each a list of numbers (None = not published).

    low_color is used below `center`, high_color above it. Extreme values beyond the
    clamp quantile saturate; the tooltip always shows the true value.
    hide: same shape as values; True cells are left empty (e.g. months not reached yet).
    text / tips: same shape as values; labels drawn in the cells and shown on hover, when the
    color encodes something other than the number itself (for example, a value's distance
    from a test's threshold). extremes=False skips the highest/lowest outlines.
    legend_ticks: three labels for the legend's low, middle, and high ends.
    """
    height = 58 + row_height * len(rows) + 48
    _render("heatmap", {
        "rows": [str(r) for r in rows],
        "cols": _dates(cols) if cols_are_dates else [str(c) for c in cols],
        "colsAreDates": cols_are_dates,
        "values": [_nums(r) for r in values],
        "fmt": fmt, "suffix": suffix, "center": center, "legendLabel": legend_label,
        "lowColor": low_color, "highColor": high_color, "clampQuantile": clamp_quantile,
        "showValues": show_values, "signed": signed, "calendar": calendar,
        "hide": hide or [[False] * len(cols) for _ in rows],
        "text": text, "tips": tips, "extremes": extremes, "legendTicks": legend_ticks,
        "missingLabel": missing_label, "sequential": sequential,
    }, height)


# ---------------------------------------------------------------------------
# HTML + D3 template
# ---------------------------------------------------------------------------
_TEMPLATE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  html, body { margin: 0; padding: 0; background: __BG__; color: __TEXT__;
    font-family: "Source Sans Pro", "Source Sans 3", -apple-system, "Segoe UI", sans-serif; overflow: hidden; }
  #chart { width: 100%; }
  #tip { position: absolute; pointer-events: none; display: none; z-index: 10;
    background: #262626; border: 1px solid #525252; border-radius: 6px; padding: 6px 9px;
    font-size: 12px; line-height: 1.45; color: __TEXT__; white-space: nowrap;
    box-shadow: 0 2px 8px rgba(0,0,0,.5); }
  #tip .k { color: #A8A8A8; }
  #tip .sw { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin-right: 6px; }
  svg text { font-family: inherit; }
  .err { color: #A8A8A8; font-size: 13px; padding: 12px; }
</style></head>
<body><div id="chart"></div><div id="tip"></div>
<script>__D3_INLINE__</script>
<script>
const THEME = __THEME__;
const SPEC = __SPEC__;
const KIND = "__KIND__";

function loadD3(urls, done) {
  if (window.d3) { done(); return; }
  if (!urls.length) { document.getElementById("chart").innerHTML = '<div class="err">Chart library could not load.</div>'; return; }
  const s = document.createElement("script");
  s.src = urls[0]; s.onload = done; s.onerror = () => loadD3(urls.slice(1), done);
  document.head.appendChild(s);
}

// ---------- shared helpers ----------
const tip = document.getElementById("tip");
function showTip(html, ev) {
  tip.innerHTML = html; tip.style.display = "block";
  const pad = 12, w = tip.offsetWidth, h = tip.offsetHeight;
  let x = ev.clientX + pad, y = ev.clientY + pad;
  if (x + w > window.innerWidth - 4) x = ev.clientX - w - pad;
  if (y + h > window.innerHeight - 4) y = ev.clientY - h - pad;
  tip.style.left = Math.max(4, x) + "px"; tip.style.top = Math.max(4, y) + "px";
}
function hideTip() { tip.style.display = "none"; }

function makeFmt(spec) {
  const f = d3.format(spec.fmt || ".1f");
  return v => (v == null ? "n/a" : f(v).replace("-", "−") + (spec.suffix || ""));
}
function signedFmt(spec) {
  const f = d3.format("+" + (spec.fmt || ".1f").replace(/^[+]/, ""));
  return v => (v == null ? "n/a" : f(v).replace("-", "−") + (spec.suffix || ""));
}
// Set once D3 has loaded (it arrives from the CDN after this script runs).
let parseDate, monthFmt;

// Places annotation labels without overlap: tries a few vertical offsets, drops the label if none fit.
class Placer {
  constructor(bounds) { this.boxes = []; this.bounds = bounds; }
  overlaps(b) {
    return this.boxes.some(o => !(b.x + b.width < o.x || o.x + o.width < b.x ||
                                  b.y + b.height < o.y || o.y + o.height < b.y));
  }
  inside(b) {
    const B = this.bounds;
    return b.x >= B.x0 && b.x + b.width <= B.x1 && b.y >= B.y0 && b.y + b.height <= B.y1;
  }
  reserve(b) { this.boxes.push({x: b.x - 2, y: b.y - 1, width: b.width + 4, height: b.height + 2}); }
  place(sel, offsets) {
    const y0 = +sel.attr("y");
    for (const dy of offsets) {
      sel.attr("y", y0 + dy);
      let b = sel.node().getBBox();
      // keep horizontally inside by shifting anchor
      if (b.x < this.bounds.x0) { sel.attr("text-anchor", "start").attr("x", this.bounds.x0 + 2); b = sel.node().getBBox(); }
      if (b.x + b.width > this.bounds.x1) { sel.attr("text-anchor", "end").attr("x", this.bounds.x1 - 2); b = sel.node().getBBox(); }
      if (this.inside(b) && !this.overlaps(b)) { this.reserve(b); return true; }
    }
    sel.remove(); return false;
  }
}

// Dark outline behind label text so it stays readable where it crosses a line or bar.
function halo(sel) {
  return sel.attr("paint-order", "stroke").attr("stroke", THEME.bg).attr("stroke-width", 4)
    .attr("stroke-linejoin", "round");
}

function annotate(g, placer, x, y, title, value, dir) {
  // dir: -1 above the point, +1 below
  const t = halo(g.append("text").attr("x", x).attr("y", y + (dir < 0 ? -10 : 18))
    .attr("text-anchor", "middle").attr("font-size", 11.5).attr("fill", THEME.muted));
  t.append("tspan").text(title + " ");
  t.append("tspan").attr("fill", THEME.text).attr("font-weight", 600).text(value);
  const step = dir < 0 ? -13 : 13;
  return placer.place(t, [0, step, 2 * step, -step]);
}

function dot(g, x, y, color) {
  g.append("circle").attr("cx", x).attr("cy", y).attr("r", 4.5)
    .attr("fill", color).attr("stroke", THEME.bg).attr("stroke-width", 2);
}

// Axis ticks: thousands separators for counts ("2,500"), plain decimals otherwise.
function tickFmt(spec) {
  return d3.format(spec.fmt && spec.fmt.includes(",") ? ",~f" : "~g");
}

function yAxis(g, y, width, label, fmtTick) {
  const ax = g.append("g").call(d3.axisLeft(y).ticks(5).tickSize(-width).tickFormat(fmtTick));
  ax.select(".domain").remove();
  ax.selectAll(".tick line").attr("stroke", THEME.grid);
  ax.selectAll(".tick text").attr("fill", THEME.muted).attr("font-size", 11.5).attr("x", -6);
  if (label) g.append("text").attr("x", -40).attr("y", -14).attr("fill", THEME.muted)
    .attr("font-size", 11.5).text(label);
}

function styleXAxis(ax) {
  ax.select(".domain").attr("stroke", THEME.axis);
  ax.selectAll(".tick line").attr("stroke", THEME.axis);
  ax.selectAll(".tick text").attr("fill", THEME.muted).attr("font-size", 11.5);
}

function legend(svg, items, x, y) {
  let cx = x;
  items.forEach(it => {
    const g = svg.append("g").attr("transform", `translate(${cx},${y})`);
    if (it.area) g.append("rect").attr("width", 14).attr("height", 9).attr("y", -7).attr("rx", 2).attr("fill", it.color).attr("fill-opacity", 0.45);
    else g.append("rect").attr("width", 14).attr("height", 3).attr("y", -4).attr("rx", 1.5).attr("fill", it.color);
    const t = g.append("text").attr("x", 19).attr("y", 0).attr("fill", THEME.muted)
      .attr("font-size", 12).attr("dominant-baseline", "middle").text(it.label);
    cx += 19 + t.node().getComputedTextLength() + 18;
  });
}

// ---------- line chart ----------
function drawLine(spec, W, H) {
  const fmt = makeFmt(spec);
  const isPoint = spec.xType === "point";          // categories (e.g. maturities) instead of dates
  const dFmt = d3.utcFormat(spec.dateFmt || "%b %Y"), tFmt = d3.utcFormat(spec.tipDateFmt || spec.dateFmt || "%b %Y");
  const band = spec.band;
  const legendItems = (band ? [{label: band.label, color: band.color, area: true}] : []).concat(spec.series);
  const multi = legendItems.length > 1;
  const m = {top: multi ? 48 : 28, right: 18, bottom: 30, left: 48};
  const w = W - m.left - m.right, h = H - m.top - m.bottom;
  const svg = d3.select("#chart").append("svg").attr("width", W).attr("height", H);
  const g = svg.append("g").attr("transform", `translate(${m.left},${m.top})`);
  const xs = isPoint ? spec.x : spec.x.map(parseDate);
  const label = i => (isPoint ? spec.x[i] : dFmt(xs[i]));
  const tipLabel = i => (isPoint ? spec.x[i] : tFmt(xs[i]));
  const all = spec.series.flatMap(s => s.values)
    .concat(band ? band.lower.concat(band.upper) : []).filter(v => v != null);
  if (!all.length) { g.append("text").attr("fill", THEME.muted).text("No data in this range"); return; }
  let [lo, hi] = d3.extent(all);
  if (spec.refLine) { lo = Math.min(lo, spec.refLine.value); hi = Math.max(hi, spec.refLine.value); }
  const pad = (hi - lo) * 0.22 || Math.abs(hi) * 0.1 || 1;
  const x = isPoint ? d3.scalePoint().domain(spec.x).range([0, w]).padding(0.35)
                    : d3.scaleUtc().domain(d3.extent(xs)).range([0, w]);
  const X = i => (isPoint ? x(spec.x[i]) : x(xs[i]));
  // Values that never go below zero keep zero as the floor instead of padding into negatives.
  const y = d3.scaleLinear().domain([lo >= 0 && lo - pad < 0 ? 0 : lo - pad, hi + pad]).nice().range([h, 0]);

  yAxis(g, y, w, spec.yLabel, tickFmt(spec));
  const xa = g.append("g").attr("transform", `translate(0,${h})`)
    .call(isPoint ? d3.axisBottom(x).tickSizeOuter(0)
                  : d3.axisBottom(x).ticks(Math.max(2, Math.floor(w / 95))).tickSizeOuter(0));
  styleXAxis(xa);
  if (y.domain()[0] < 0 && y.domain()[1] > 0)
    g.append("line").attr("x1", 0).attr("x2", w).attr("y1", y(0)).attr("y2", y(0)).attr("stroke", THEME.axis);
  if (spec.refLine) {
    g.append("line").attr("x1", 0).attr("x2", w).attr("y1", y(spec.refLine.value)).attr("y2", y(spec.refLine.value))
      .attr("stroke", THEME.muted).attr("stroke-dasharray", "4 4");
    g.append("text").attr("x", 4).attr("y", y(spec.refLine.value) - 5).attr("fill", THEME.muted)
      .attr("font-size", 11).text(spec.refLine.label);
  }
  if (multi) legend(svg, legendItems, m.left, 12);

  // Shaded band (e.g. the Fed's target range) drawn under the lines.
  if (band) {
    const area = d3.area().defined((d, i) => band.lower[i] != null && band.upper[i] != null)
      .x((d, i) => X(i)).y0((d, i) => y(band.lower[i])).y1((d, i) => y(band.upper[i])).curve(d3.curveStepAfter);
    g.append("path").datum(spec.x).attr("fill", band.color).attr("fill-opacity", 0.28).attr("d", area);
  }

  const idxs = d3.range(spec.x.length);
  spec.series.forEach(s => {
    const line = d3.line().defined(i => s.values[i] != null).x(i => X(i)).y(i => y(s.values[i]))
      .curve(isPoint ? d3.curveMonotoneX : (spec.step ? d3.curveStepAfter : d3.curveMonotoneX));
    g.append("path").datum(idxs).attr("fill", "none").attr("stroke", s.color).attr("stroke-width", 2)
      .attr("stroke-dasharray", s.dashed ? "6 4" : null).attr("stroke-linejoin", "round").attr("d", line);
    if (isPoint) idxs.filter(i => s.values[i] != null).forEach(i =>
      g.append("circle").attr("cx", X(i)).attr("cy", y(s.values[i])).attr("r", 3).attr("fill", s.color));
  });

  // Annotations: latest value first (always kept), then peak and low.
  const placer = new Placer({x0: -m.left + 4, x1: w + m.right - 2, y0: -m.top + (multi ? 24 : 2), y1: h - 2});
  const ann = g.append("g");
  spec.series.forEach(s => {
    if (s.annotate === false) return;
    const idx = s.values.map((v, i) => [v, i]).filter(p => p[0] != null);
    if (!idx.length) return;
    const last = idx[idx.length - 1];
    const lx = X(last[1]), ly = y(last[0]);
    dot(ann, lx, ly, s.color);
    const t = halo(ann.append("text").attr("x", lx - 6).attr("y", ly - 9).attr("text-anchor", "end")
      .attr("font-size", 11.5).attr("fill", THEME.muted));
    t.append("tspan").text(multi ? s.label + " " : (isPoint ? label(last[1]) + " " : "Latest "));
    t.append("tspan").attr("fill", THEME.text).attr("font-weight", 600).text(fmt(last[0]));
    placer.place(t, [0, -13, 22, 35, -26]);
  });
  spec.series.forEach(s => {
    if (s.annotate === false || s.annotate === "latest") return;   // "latest": end label only
    const idx = s.values.map((v, i) => [v, i]).filter(p => p[0] != null);
    if (idx.length < 3) return;
    const last = idx[idx.length - 1][1];
    const peak = idx.reduce((a, b) => (b[0] > a[0] ? b : a));
    const low = idx.reduce((a, b) => (b[0] < a[0] ? b : a));
    [[peak, "Peak", -1], [low, "Low", 1]].forEach(([p, name, dir]) => {
      if (p[1] === last || (name === "Low" && p[1] === peak[1])) return;
      const px = X(p[1]), py = y(p[0]);
      const title = multi ? `${s.label} ${name.toLowerCase()} ${label(p[1])}` : `${name} ${label(p[1])}`;
      if (annotate(ann, placer, px, py, title, fmt(p[0]), dir))
        dot(ann, px, py, s.color);
    });
  });

  // Crosshair + tooltip
  const cross = g.append("line").attr("y1", 0).attr("y2", h).attr("stroke", THEME.muted)
    .attr("stroke-dasharray", "3 3").style("display", "none");
  const hov = spec.series.map(s => g.append("circle").attr("r", 4).attr("fill", s.color)
    .attr("stroke", THEME.bg).attr("stroke-width", 2).style("display", "none"));
  const bis = d3.bisector(d => d).center;
  const nearest = px => (isPoint ? d3.minIndex(idxs, i => Math.abs(X(i) - px)) : bis(xs, x.invert(px)));
  g.append("rect").attr("width", w).attr("height", h).attr("fill", "transparent")
    .on("mousemove", ev => {
      const i = nearest(d3.pointer(ev)[0]);
      const cx = X(i);
      cross.attr("x1", cx).attr("x2", cx).style("display", null);
      let html = `<b>${tipLabel(i)}</b>`;
      if (band && band.lower[i] != null)
        html += `<br><span class="sw" style="background:${band.color};opacity:.6"></span>${band.label}: <b>${fmt(band.lower[i]).replace(spec.suffix || "", "")}–${fmt(band.upper[i])}</b>`;
      spec.series.forEach((s, k) => {
        const v = s.values[i];
        hov[k].style("display", v == null ? "none" : null).attr("cx", cx).attr("cy", v == null ? 0 : y(v));
        html += `<br><span class="sw" style="background:${s.color}"></span>${s.label}: <b>${fmt(v)}</b>`;
      });
      showTip(html, ev);
    })
    .on("mouseleave", () => { cross.style("display", "none"); hov.forEach(c => c.style("display", "none")); hideTip(); });
}

// ---------- vertical signed bars ----------
function barPath(x0, w, yBase, yVal, r) {
  const up = yVal < yBase, hgt = Math.abs(yBase - yVal), rr = Math.min(r, hgt, w / 2);
  if (hgt < 0.5) return `M${x0},${yBase}h${w}`;
  if (up) return `M${x0},${yBase}V${yVal + rr}Q${x0},${yVal} ${x0 + rr},${yVal}H${x0 + w - rr}Q${x0 + w},${yVal} ${x0 + w},${yVal + rr}V${yBase}Z`;
  return `M${x0},${yBase}V${yVal - rr}Q${x0},${yVal} ${x0 + rr},${yVal}H${x0 + w - rr}Q${x0 + w},${yVal} ${x0 + w},${yVal - rr}V${yBase}Z`;
}

function drawBar(spec, W, H) {
  const fmt = signedFmt(spec);
  const hasOv = !!spec.overlay;
  const m = {top: hasOv ? 48 : 28, right: 34, bottom: 30, left: 52};
  const w = W - m.left - m.right, h = H - m.top - m.bottom;
  const svg = d3.select("#chart").append("svg").attr("width", W).attr("height", H);
  const g = svg.append("g").attr("transform", `translate(${m.left},${m.top})`);
  const cats = spec.x, vals = spec.values;
  const upC = spec.upColor || THEME.positive, downC = spec.downColor || THEME.negative;
  const label = spec.isDate ? (c => monthFmt(parseDate(c))) : (c => c);
  const all = vals.concat(hasOv ? spec.overlay.values : []).filter(v => v != null).concat([0]);
  const [lo, hi] = d3.extent(all);
  const pad = (hi - lo) * 0.18 || 1;
  const x = d3.scaleBand().domain(cats).range([0, w]).paddingInner(cats.length > 40 ? 0.12 : 0.22);
  const y = d3.scaleLinear().domain([Math.min(0, lo - (lo < 0 ? pad : 0)), hi + pad]).nice().range([h, 0]);
  yAxis(g, y, w, spec.yLabel, tickFmt(spec));
  const every = Math.ceil(cats.length / Math.max(2, Math.floor(w / 80)));
  const xa = g.append("g").attr("transform", `translate(0,${h})`)
    .call(d3.axisBottom(x).tickValues(cats.filter((c, i) => (cats.length - 1 - i) % every === 0)).tickFormat(label).tickSizeOuter(0));
  styleXAxis(xa);
  g.append("line").attr("x1", 0).attr("x2", w).attr("y1", y(0)).attr("y2", y(0)).attr("stroke", THEME.axis);

  g.append("g").selectAll("path").data(cats.map((c, i) => [c, vals[i]]).filter(d => d[1] != null)).join("path")
    .attr("d", d => barPath(x(d[0]), x.bandwidth(), y(0), y(d[1]), 3))
    .attr("fill", d => d[1] >= 0 ? upC : downC)
    .on("mousemove", (ev, d) => {
      let html = `<b>${label(d[0])}</b><br>${spec.valueLabel}: <b>${fmt(d[1])}</b>`;
      if (hasOv) { const v = spec.overlay.values[cats.indexOf(d[0])]; html += `<br>${spec.overlay.label}: <b>${fmt(v)}</b>`; }
      showTip(html, ev);
    })
    .on("mouseleave", hideTip);

  if (hasOv) {
    const line = d3.line().defined(d => d[1] != null).x(d => x(d[0]) + x.bandwidth() / 2).y(d => y(d[1])).curve(d3.curveMonotoneX);
    g.append("path").datum(cats.map((c, i) => [c, spec.overlay.values[i]])).attr("fill", "none")
      .attr("stroke", spec.overlay.color).attr("stroke-width", 2).attr("d", line).style("pointer-events", "none");
    legend(svg, [{label: spec.valueLabel + " (bars)", color: upC}, spec.overlay], m.left, 12);
  }

  const placer = new Placer({x0: -m.left + 4, x1: w + m.right - 2, y0: -m.top + (hasOv ? 24 : 2), y1: h + 2});
  const ann = g.append("g");
  const pts = vals.map((v, i) => [v, i]).filter(p => p[0] != null);
  if (!pts.length) return;
  const last = pts[pts.length - 1];
  const peak = pts.reduce((a, b) => (b[0] > a[0] ? b : a));
  const low = pts.reduce((a, b) => (b[0] < a[0] ? b : a));
  const cx = i => x(cats[i]) + x.bandwidth() / 2;
  const mark = (p, title) => {
    const dir = p[0] >= 0 ? -1 : 1;
    annotate(ann, placer, cx(p[1]), y(p[0]), title, fmt(p[0]), dir);
  };
  mark(last, "Latest " + label(cats[last[1]]));
  if (peak[1] !== last[1]) mark(peak, "Peak " + label(cats[peak[1]]));
  if (low[1] !== last[1] && low[1] !== peak[1]) mark(low, "Low " + label(cats[low[1]]));
}

// ---------- horizontal ranked bars ----------
// ---------- dumbbell: two semesters per row, a line showing the difference ----------
function drawDumbbell(spec, W, H) {
  const m = {top: 34, right: 150, bottom: 34, left: 90}, w = W - m.left - m.right, h = H - m.top - m.bottom;
  const svg = d3.select("#chart").append("svg").attr("width", W).attr("height", H);
  const g = svg.append("g").attr("transform", `translate(${m.left},${m.top})`);
  const fmt = d3.format(spec.fmt || ",.0f");
  const n = spec.labels.length, max = d3.max([...spec.a, ...spec.b]) || 1;
  const x = d3.scaleLinear().domain([0, max * 1.05]).nice().range([0, w]);
  const y = d3.scaleBand().domain(spec.labels).range([0, h]).padding(0.35);
  g.append("g").attr("transform", `translate(0,${h})`).call(d3.axisBottom(x).ticks(5, "~s"))
    .call(a => { a.select(".domain").attr("stroke", THEME.axis); a.selectAll(".tick line").attr("stroke", THEME.axis);
                 a.selectAll(".tick text").attr("fill", THEME.muted).attr("font-size", 11.5); });
  g.append("g").call(d3.axisBottom(x).ticks(5).tickSize(h).tickFormat("")).call(a => {
    a.select(".domain").remove(); a.selectAll(".tick line").attr("stroke", THEME.grid); });
  [[spec.aName, spec.aColor, 0], [spec.bName, spec.bColor, 1]].forEach(([nm, c, i]) => {
    const lg = svg.append("g").attr("transform", `translate(${m.left + i * 170},14)`);
    lg.append("circle").attr("r", 6).attr("cx", 6).attr("cy", 0).attr("fill", c);
    lg.append("text").attr("x", 18).attr("y", 4).attr("fill", THEME.text).attr("font-size", 12.5).text(nm);
  });
  spec.labels.forEach((lab, i) => {
    const a = spec.a[i] || 0, b = spec.b[i] || 0, d = b - a, cy = y(lab) + y.bandwidth() / 2;
    const col = d > 0 ? spec.upColor : d < 0 ? spec.downColor : THEME.muted;
    const row = g.append("g");
    row.append("text").attr("x", -10).attr("y", cy + 4).attr("text-anchor", "end").attr("fill", THEME.text)
      .attr("font-size", 12.5).attr("font-weight", lab === "Total" ? 700 : 400).text(lab);
    row.append("line").attr("x1", x(a)).attr("x2", x(b)).attr("y1", cy).attr("y2", cy)
      .attr("stroke", col).attr("stroke-width", 4).attr("stroke-linecap", "round").attr("opacity", 0.9);
    row.append("circle").attr("cx", x(a)).attr("cy", cy).attr("r", 7).attr("fill", spec.aColor).attr("stroke", THEME.bg).attr("stroke-width", 2);
    row.append("circle").attr("cx", x(b)).attr("cy", cy).attr("r", 7).attr("fill", spec.bColor).attr("stroke", THEME.bg).attr("stroke-width", 2);
    const pctTxt = a ? ` (${d >= 0 ? "+" : ""}${Math.round(100 * d / a)}%)` : "";
    row.append("text").attr("x", w + 12).attr("y", cy + 4).attr("fill", col).attr("font-size", 12.5).attr("font-weight", 600)
      .text(`${d > 0 ? "+" : ""}${fmt(d)}${pctTxt}`);
    row.append("rect").attr("x", -m.left).attr("y", y(lab) - 4).attr("width", W).attr("height", y.bandwidth() + 8)
      .attr("fill", "transparent")
      .on("mousemove", ev => showTip(`<b>${lab}</b><br><span class="sw" style="background:${spec.aColor}"></span>${spec.aName}: <b>${fmt(a)}</b>` +
        `<br><span class="sw" style="background:${spec.bColor}"></span>${spec.bName}: <b>${fmt(b)}</b><br>Difference: <b>${d > 0 ? "+" : ""}${fmt(d)}${pctTxt}</b>`, ev))
      .on("mouseleave", hideTip);
  });
}

function drawHBar(spec, W, H) {
  const base = spec.signed === false ? makeFmt(spec) : signedFmt(spec);
  const fmt = v => {
    const txt = base(spec.signed === false ? Math.abs(v) : v);
    const sign = /^[-+\u2212]/.test(txt) ? txt[0] : (v < 0 ? "-" : "");
    return sign + (spec.prefix || "") + txt.replace(/^[-+\u2212]/, "");
  };
  const labels = spec.labels, vals = spec.values;
  const tmp = d3.select("#chart").append("svg").attr("width", 10).attr("height", 10);
  const lw = d3.max(labels, l => { const t = tmp.append("text").attr("font-size", 12.5).text(l); const n = t.node().getComputedTextLength(); t.remove(); return n; }) || 80;
  tmp.remove();
  const m = {top: 10, right: 60, bottom: 34, left: lw + 16};
  const w = W - m.left - m.right, h = H - m.top - m.bottom;
  const svg = d3.select("#chart").append("svg").attr("width", W).attr("height", H);
  const g = svg.append("g").attr("transform", `translate(${m.left},${m.top})`);
  const ext = d3.extent(vals.filter(v => v != null).concat([0]));
  const padX = (ext[1] - ext[0]) * 0.08 || 1;
  const x = d3.scaleLinear().domain([ext[0] < 0 ? ext[0] - padX : 0, ext[1] + padX]).nice().range([0, w]);
  const y = d3.scaleBand().domain(labels).range([0, h]).paddingInner(0.28);
  const xa = g.append("g").attr("transform", `translate(0,${h})`).call(d3.axisBottom(x).ticks(5).tickSize(-h).tickFormat(d3.format("~g")));
  xa.select(".domain").remove(); xa.selectAll(".tick line").attr("stroke", THEME.grid);
  xa.selectAll(".tick text").attr("fill", THEME.muted).attr("font-size", 11.5);
  if (spec.xLabel) g.append("text").attr("x", w).attr("y", h + 30).attr("text-anchor", "end").attr("fill", THEME.muted).attr("font-size", 11.5).text(spec.xLabel);
  g.append("line").attr("x1", x(0)).attr("x2", x(0)).attr("y1", 0).attr("y2", h).attr("stroke", THEME.axis);
  const rows = labels.map((l, i) => [l, vals[i]]);
  g.selectAll(".lab").data(rows).join("text").attr("x", -10).attr("y", d => y(d[0]) + y.bandwidth() / 2)
    .attr("text-anchor", "end").attr("dominant-baseline", "middle").attr("fill", THEME.text).attr("font-size", 12.5).text(d => d[0]);
  g.selectAll(".bar").data(rows.filter(d => d[1] != null)).join("rect")
    .attr("x", d => Math.min(x(0), x(d[1]))).attr("width", d => Math.abs(x(d[1]) - x(0)))
    .attr("y", d => y(d[0])).attr("height", y.bandwidth()).attr("rx", 3)
    .attr("fill", d => spec.colors ? spec.colors[labels.indexOf(d[0])] : (spec.highlight || []).includes(d[0]) ? "#C98A00" : d[1] >= 0 ? THEME.positive : THEME.negative)
    .on("mousemove", (ev, d) => showTip(`<b>${d[0]}</b><br>${fmt(d[1])}`, ev)).on("mouseleave", hideTip);
  g.selectAll(".val").data(rows.filter(d => d[1] != null)).join("text")
    .attr("x", d => d[1] >= 0 ? x(d[1]) + 6 : x(d[1]) - 6).attr("y", d => y(d[0]) + y.bandwidth() / 2)
    .attr("text-anchor", d => d[1] >= 0 ? "start" : "end").attr("dominant-baseline", "middle")
    .attr("fill", THEME.text).attr("font-size", 12).attr("font-weight", 600).text(d => fmt(d[1]));
}

// ---------- heatmap ----------
function drawHeatmap(spec, W, H) {
  const fmt = spec.signed ? signedFmt(spec) : makeFmt(spec);
  const rows = spec.rows, cols = spec.cols, V = spec.values;
  const colLabel = spec.colsAreDates ? (c => monthFmt(parseDate(c))) : (c => c);
  const tmp = d3.select("#chart").append("svg").attr("width", 10).attr("height", 10);
  const lw = d3.max(rows, l => { const t = tmp.append("text").attr("font-size", 12).text(l); const n = t.node().getComputedTextLength(); t.remove(); return n; }) || 40;
  tmp.remove();
  const m = {top: 50, right: 12, bottom: 48, left: lw + 14};
  const w = W - m.left - m.right, h = H - m.top - m.bottom;
  const svg = d3.select("#chart").append("svg").attr("width", W).attr("height", H);
  const g = svg.append("g").attr("transform", `translate(${m.left},${m.top})`);

  const flat = [];
  V.forEach((r, i) => r.forEach((v, j) => { if (v != null) flat.push({v, i, j}); }));
  if (!flat.length) { g.append("text").attr("fill", THEME.muted).text("No data in this range"); return; }
  const c = spec.center || 0;
  const span = d3.quantile(flat.map(d => Math.abs(d.v - c)).sort(d3.ascending), spec.clampQuantile || 0.95) || 1;
  const seq = !!spec.sequential;
  const top = seq ? (d3.max(flat, d => d.v) || 1) : 0;
  const interp = seq ? d3.interpolateLab("#262A33", spec.highColor)
                     : d3.piecewise(d3.interpolateLab, [spec.lowColor, THEME.neutral, spec.highColor]);
  // Square-root mapping lifts small differences off the neutral midpoint.
  const color = seq ? (v => interp(Math.sqrt(Math.max(0, v) / top)))
                    : (v => { const d = (v - c) / span; return interp(0.5 + 0.5 * Math.sign(d) * Math.sqrt(Math.min(1, Math.abs(d)))); });

  const x = d3.scaleBand().domain(d3.range(cols.length)).range([0, w]).paddingInner(cols.length > 30 ? 0.06 : 0.08);
  const y = d3.scaleBand().domain(d3.range(rows.length)).range([0, h]).paddingInner(0.1);

  // hatch pattern for cells the agency did not publish
  const defs = svg.append("defs");
  defs.append("pattern").attr("id", "hatch").attr("width", 6).attr("height", 6).attr("patternUnits", "userSpaceOnUse")
    .attr("patternTransform", "rotate(45)").append("line").attr("x1", 0).attr("y1", 0).attr("x2", 0).attr("y2", 6)
    .attr("stroke", "#5A5A5A").attr("stroke-width", 1.5);

  g.selectAll(".rl").data(rows).join("text").attr("x", -8).attr("y", (d, i) => y(i) + y.bandwidth() / 2)
    .attr("text-anchor", "end").attr("dominant-baseline", "middle").attr("fill", THEME.text).attr("font-size", 12).text(d => d);

  const cells = [];
  V.forEach((r, i) => r.forEach((v, j) => { if (!spec.hide[i][j]) cells.push({v, i, j}); }));
  const hasMissing = cells.some(d => d.v == null);
  g.selectAll(".cell").data(cells).join("rect")
    .attr("x", d => x(d.j)).attr("y", d => y(d.i)).attr("width", x.bandwidth()).attr("height", y.bandwidth()).attr("rx", 2)
    .attr("fill", d => d.v == null ? "url(#hatch)" : color(d.v))
    .on("mousemove", (ev, d) => showTip(`<b>${rows[d.i]}</b><br><span class="k">${colLabel(cols[d.j])}</span><br>${
        spec.tips && spec.tips[d.i][d.j] ? spec.tips[d.i][d.j] : d.v == null ? spec.missingLabel : "<b>" + (spec.text ? spec.text[d.i][d.j] : fmt(d.v)) + "</b>"}`, ev))
    .on("mouseleave", hideTip);

  const textColor = v => (d3.lab(color(v)).l > 62 ? "#161616" : "#F4F4F4");
  const fitsAll = spec.showValues === "all" || (spec.showValues === "auto" && x.bandwidth() >= 40 && y.bandwidth() >= 16);
  if (fitsAll) {
    g.selectAll(".cv").data(cells.filter(d => d.v != null)).join("text")
      .attr("x", d => x(d.j) + x.bandwidth() / 2).attr("y", d => y(d.i) + y.bandwidth() / 2)
      .attr("text-anchor", "middle").attr("dominant-baseline", "central").attr("font-size", 11)
      .attr("fill", d => textColor(d.v)).style("pointer-events", "none").text(d => spec.text ? spec.text[d.i][d.j] : fmt(d.v));
  }

  // x axis labels
  // Show every column label when each fits in its cell; otherwise thin them out.
  const fitsAllLabels = !spec.colsAreDates && d3.max(cols, c => String(c).length) * 6.5 <= x.bandwidth() + 8;
  const every = spec.colsAreDates ? null : (fitsAllLabels ? 1 : Math.ceil(cols.length / Math.max(2, Math.floor(w / 70))));
  const ticks = d3.range(cols.length).filter(j => spec.colsAreDates
      ? (parseDate(cols[j]).getUTCMonth() === 0 || (cols.length <= 14 && j % 2 === 0))
      : (cols.length - 1 - j) % every === 0);
  const tf = spec.colsAreDates ? (j => { const d = parseDate(cols[j]); return d.getUTCMonth() === 0 && cols.length > 14 ? d3.utcFormat("%Y")(d) : monthFmt(d); }) : (j => cols[j]);
  g.selectAll(".xl").data(ticks).join("text").attr("x", j => x(j) + (spec.colsAreDates && cols.length > 14 ? 0 : x.bandwidth() / 2))
    .attr("y", h + 16).attr("text-anchor", spec.colsAreDates && cols.length > 14 ? "start" : "middle")
    .attr("fill", THEME.muted).attr("font-size", 11.5).text(tf);

  // extremes: outline the highest and lowest cells, describe them under the grid
  if (spec.extremes !== false) {
  const hiC = flat.reduce((a, b) => (b.v > a.v ? b : a)), loC = flat.reduce((a, b) => (b.v < a.v ? b : a));
  [[hiC, "▲"], [loC, "▼"]].forEach(([d, sym]) => {
    g.append("rect").attr("x", x(d.j) - 1.5).attr("y", y(d.i) - 1.5).attr("width", x.bandwidth() + 3).attr("height", y.bandwidth() + 3)
      .attr("rx", 3).attr("fill", "none").attr("stroke", THEME.text).attr("stroke-width", 2).style("pointer-events", "none");
    if (!fitsAll && x.bandwidth() >= 11) g.append("text").attr("x", x(d.j) + x.bandwidth() / 2).attr("y", y(d.i) + y.bandwidth() / 2)
      .attr("text-anchor", "middle").attr("dominant-baseline", "central").attr("font-size", Math.min(11, x.bandwidth() - 2))
      .attr("fill", textColor(d.v)).style("pointer-events", "none").text(sym);
  });
  const note = g.append("text").attr("x", 0).attr("y", h + 38).attr("font-size", 12).attr("fill", THEME.muted);
  const part = (sym, label, d) => {
    note.append("tspan").text(`${sym} ${label} `);
    note.append("tspan").attr("fill", THEME.text).attr("font-weight", 600).text(fmt(d.v));
    note.append("tspan").text(spec.calendar ? ` ${cols[d.j]} ${rows[d.i]}     ` : ` ${rows[d.i]}, ${colLabel(cols[d.j])}     `);
  };
  part("▲", "Highest", hiC); part("▼", "Lowest", loC);
  }

  // color legend
  const lgW = Math.min(220, w * 0.4), lgX = w - lgW, lgY = -34;
  const gid = "lg" + Math.random().toString(36).slice(2);
  const lg = defs.append("linearGradient").attr("id", gid);
  d3.range(0, 1.0001, 0.1).forEach(t => lg.append("stop").attr("offset", t).attr("stop-color", seq ? interp(Math.sqrt(t)) : interp(t)));
  g.append("rect").attr("x", lgX).attr("y", lgY).attr("width", lgW).attr("height", 9).attr("rx", 2).attr("fill", `url(#${gid})`);
  const lf = makeFmt(spec);
  const stops = seq ? [[0, 0, "start"], [0.5, top / 2, "middle"], [1, top, "end"]]
                    : [[0, c - span, "start"], [0.5, c, "middle"], [1, c + span, "end"]];
  stops.forEach(([t, v, a], k) =>
    g.append("text").attr("x", lgX + t * lgW).attr("y", lgY + 22).attr("text-anchor", a).attr("fill", THEME.muted)
      .attr("font-size", 11).text(spec.legendTicks ? spec.legendTicks[k] : (!seq && t === 0 ? "≤ " : !seq && t === 1 ? "≥ " : "") + lf(v)));
  if (spec.legendLabel) g.append("text").attr("x", lgX - 10).attr("y", lgY + 8).attr("text-anchor", "end")
    .attr("fill", THEME.muted).attr("font-size", 11.5).text(spec.legendLabel);
  if (hasMissing) {
    g.append("rect").attr("x", 0).attr("y", lgY).attr("width", 12).attr("height", 9).attr("fill", "url(#hatch)").attr("stroke", "#5A5A5A");
    g.append("text").attr("x", 17).attr("y", lgY + 8).attr("fill", THEME.muted).attr("font-size", 11.5).text(spec.missingLabel);
  }
}

// ---------- boot ----------
function drawTreemap(spec, W, H) {
  // One tile per item, area = value. spec.items: [{label, value, color, note, key}].
  // A click sends {type: "pick", key} to the page that holds the chart.
  const items = spec.items.filter(d => d.value > 0);
  const root = d3.hierarchy({children: items}).sum(d => d.value || 0).sort((a, b) => b.value - a.value);
  d3.treemap().size([W, H - 4]).paddingInner(2).round(true).tile(d3.treemapSquarify.ratio(1.4))(root);
  const svg = d3.select("#chart").append("svg").attr("width", W).attr("height", H);
  const f = d3.format(spec.fmt || ",.0f"), total = d3.sum(items, d => d.value);
  // share: the item's own share when given (for example, of the whole university), else of the tiles shown
  const pct = d => d.data.share != null ? `${d.data.share.toFixed(1)}%${spec.shareOf ? " of " + spec.shareOf : ""}`
                                        : `${(d.value / total * 100).toFixed(1)}% of those shown`;
  const g = svg.selectAll("g").data(root.leaves()).join("g").attr("transform", d => `translate(${d.x0},${d.y0})`)
    .style("cursor", "pointer")
    .on("mousemove", (ev, d) => showTip(`<b>${d.data.label}</b><br>${f(d.value)} ${spec.unit || ""} (${pct(d)})` +
         (d.data.note ? `<br><span class="k">${d.data.note}</span>` : "") + `<br><span class="k">Click for its classes</span>`, ev))
    .on("mouseleave", hideTip)
    .on("click", (ev, d) => { try { window.parent.postMessage({type: "pick", key: d.data.key || d.data.label}, "*"); } catch (e) {} });
  g.append("rect").attr("width", d => Math.max(0, d.x1 - d.x0)).attr("height", d => Math.max(0, d.y1 - d.y0)).attr("rx", 4)
    .attr("fill", d => d.data.color || THEME.positive)
    .attr("stroke", THEME.bg).attr("stroke-width", 0.5)
    .on("mouseenter", function () { d3.select(this).attr("opacity", 0.9); })
    .on("mouseleave", function () { d3.select(this).attr("opacity", 1); });
  const ink = c => d3.lab(c).l > 60 ? "#161616" : "#F4F4F4";
  g.each(function (d) {
    const w = d.x1 - d.x0, h = d.y1 - d.y0, sel = d3.select(this), c = ink(d.data.color || THEME.positive);
    const label = String(d.data.label || "");
    const fs = w > 76 && h > 36 ? 13 : 10.5;
    const estW = label.length * (fs * 0.72) + 14;
    if (h < fs + 11 || w < estW || w < 38) return;
    sel.append("text").attr("x", 6).attr("y", fs + 4).attr("fill", c).attr("font-size", fs).attr("font-weight", 700).text(label);
    const sub = `${f(d.value)} · ${d.data.share != null ? d.data.share.toFixed(1) : (d.value / total * 100).toFixed(1)}%`;
    const subW = sub.length * 6.8 + 14;
    if (h >= 40 && w >= subW) {
      sel.append("text").attr("x", 6).attr("y", fs + 19).attr("fill", c).attr("fill-opacity", 0.88).attr("font-size", 11).text(sub);
    }
  });
}

const DRAW = {line: drawLine, bar: drawBar, hbar: drawHBar, heatmap: drawHeatmap, dumbbell: drawDumbbell, treemap: drawTreemap};
let lastW = 0;
function render() {
  const el = document.getElementById("chart");
  const W = el.clientWidth;
  if (W < 60 || Math.abs(W - lastW) < 2) return;   // hidden tab or no change
  lastW = W; el.innerHTML = ""; hideTip();
  try { DRAW[KIND](SPEC, W, SPEC.height); }
  catch (e) { el.innerHTML = '<div class="err">Chart error: ' + e.message + '</div>'; console.error(e); }
}
loadD3(__D3_URLS__, () => {
  parseDate = d3.utcParse("%Y-%m-%d");
  monthFmt = d3.utcFormat("%b %Y");
  render();
  // Charts on a hidden tab have zero width until the tab opens. Some browsers never
  // send a resize event to those frames, so also check the width twice a second;
  // render() returns at once when the width has not changed.
  new ResizeObserver(render).observe(document.documentElement);
  window.addEventListener("resize", render);
  setInterval(render, 500);
});
</script></body></html>
"""
