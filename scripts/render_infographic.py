"""Render the animated architecture infographic GIFs from live ``weekly_stats.json`` numbers.

Outputs (both seamless ``loop=0`` GIFs, frame 0 fully drawn so it works as a thumbnail):

* ``exports/linkedin-infographic.gif``  1080x1350 (4:5) LinkedIn portrait card (git-ignored)
* ``docs/assets/demo-preview.gif``      1200x675 README hero animation
* ``exports/linkedin-infographic.mp4``  optional, only when ``ffmpeg`` is on PATH

How it works: a self-contained HTML/SVG page (system fonts only, no network) exposes a pure
``window.setFrame(t)`` for ``t`` in ``[0, 1)``. A local headless Chrome / Edge is driven over the
DevTools protocol (tiny stdlib WebSocket client, no extra packages) to screenshot every frame,
then Pillow encodes a shared-palette GIF where unchanged pixels become transparent, which keeps
the files small.

Rendering-only dependency: ``pip install Pillow`` inside the local virtualenv. It is deliberately
not a runtime dependency of the tracker.

Usage::

    python scripts/render_infographic.py            # both GIFs (+ MP4 if ffmpeg exists)
    python scripts/render_infographic.py --frames-dir /tmp/frames   # also keep PNG frames
"""

from __future__ import annotations

import argparse
import base64
import html
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATS_FILE = ROOT / "data" / "weekly_stats.json"
HEALTH_FILE = ROOT / "data" / "sync_health.json"
COMPANIES_DIR = ROOT / "companies"
FRAMES = 60  # one seamless loop
FRAME_MS = 80  # 60 x 80 ms = 4.8 s per loop (12.5 fps)
MP4_FPS = 30
MP4_LOOPS = 2


@dataclass(frozen=True)
class Layout:
    name: str
    width: int
    height: int
    output: Path
    max_bytes: int


LAYOUTS = (
    Layout("portrait", 1080, 1350, ROOT / "exports" / "linkedin-infographic.gif", 3_500_000),
    Layout("landscape", 1200, 675, ROOT / "docs" / "assets" / "demo-preview.gif", 2_000_000),
)


# --- Content ---------------------------------------------------------------------------------


def scanned_boards(health_file: Path = HEALTH_FILE) -> int:
    """Company boards polled per sync: the source of every raw posting."""
    try:
        health = json.loads(health_file.read_text(encoding="utf-8"))
        total = health.get("summary", {}).get("companies_total")
        if total:
            return int(total)
        if health.get("companies"):
            return len(health["companies"])
    except (OSError, ValueError):
        pass
    configs = list(COMPANIES_DIR.glob("*.json")) if COMPANIES_DIR.is_dir() else []
    return len(configs) or 100


def load_numbers(path: Path = STATS_FILE, health_file: Path = HEALTH_FILE) -> dict[str, str]:
    """Read the live headline numbers and pre-format them for display."""
    stats = json.loads(path.read_text(encoding="utf-8"))
    head = stats["headline"]
    active = int(head["active_fresh_jobs"])
    pay = head.get("pay_transparency_pct")
    if pay is None:
        pay = round(100 * int(head["salary_disclosed_jobs"]) / active, 1) if active else 0.0
    pay_text = f"{pay:.1f}".removesuffix(".0")
    return {
        "raw": f"{int(head['raw_jobs_scanned']):,}",
        "active": f"{active:,}",
        "boards": f"{scanned_boards(health_file):,}",
        "dropped": f"{int(head['ghost_and_noise_filtered']):,}",
        "hidden_lang": f"{int(head['hidden_local_lang_filtered']):,}",
        "pay_pct": pay_text,
        "max_age": str(int(stats.get("max_age_days", 14))),
    }


# Vector icons (24x24 grid, 2px round strokes) so nothing depends on bitmap emoji fonts.
ICONS = {
    "building": '<rect x="4" y="3" width="16" height="18" rx="2"/>'
    '<path d="M9 21v-4h6v4M8.5 7.5h.01M12 7.5h.01M15.5 7.5h.01M8.5 11.5h.01M12 11.5h.01'
    'M15.5 11.5h.01"/>',
    "banknote": '<rect x="2.5" y="6" width="19" height="12" rx="2"/>'
    '<circle cx="12" cy="12" r="2.6"/><path d="M6 9.5h.01M18 14.5h.01"/>',
    "passport": '<rect x="5" y="2.5" width="14" height="19" rx="2"/>'
    '<circle cx="12" cy="10" r="3.4"/><path d="M8.6 10h6.8M12 6.6c-1.4 1.9-1.4 4.9 0 6.8'
    'M12 6.6c1.4 1.9 1.4 4.9 0 6.8M9 17.5h6"/>',
    "verified": '<path d="M21 12a8.5 8.5 0 0 1-12.4 7.6L3.5 21l1.5-4.6A8.5 8.5 0 1 1 21 12z"/>'
    '<path d="m8.8 12 2.2 2.2 4.4-4.4"/>',
    "x-circle": '<circle cx="12" cy="12" r="9"/><path d="m15 9-6 6M9 9l6 6"/>',
    "lock": '<rect x="4.5" y="10.5" width="15" height="10.5" rx="2.2"/>'
    '<path d="M8 10.5V7.5a4 4 0 0 1 8 0v3M12 14.5v2.5"/>',
    "sparkle": '<path d="M12 3.5l1.8 4.9 4.9 1.8-4.9 1.8L12 16.9l-1.8-4.9-4.9-1.8 4.9-1.8z"/>'
    '<path d="M19 15.5v4M17 17.5h4"/>',
    "dashboard": '<rect x="3" y="3" width="7.5" height="9" rx="1.6"/>'
    '<rect x="13.5" y="3" width="7.5" height="5" rx="1.6"/>'
    '<rect x="13.5" y="11" width="7.5" height="10" rx="1.6"/>'
    '<rect x="3" y="15" width="7.5" height="6" rx="1.6"/>',
    "rss": '<path d="M4.5 11a8.5 8.5 0 0 1 8.5 8.5M4.5 4.5a15 15 0 0 1 15 15"/>'
    '<circle cx="5.5" cy="18.5" r="1.4" fill="currentColor"/>',
    "check-circle": '<circle cx="12" cy="12" r="9"/><path d="m8 12.4 2.8 2.8 5.4-5.6"/>',
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/>'
    '<path d="M14 3v5h5M9 13h6M9 17h4"/>',
    "zap": '<path d="M13 2.5 4.5 13.5H11l-1 8 8.5-11H12z"/>',
    "shield": '<path d="M12 3l7.5 3v5.5c0 4.6-3.2 8.4-7.5 9.5-4.3-1.1-7.5-4.9-7.5-9.5V6z"/>'
    '<path d="m9 12 2.2 2.2L15.5 10"/>',
    "arrow": '<path d="M5 12h14M13 6l6 6-6 6"/>',
    "arrow-down": '<path d="M12 4.5v15M6 13.5l6 6 6-6"/>',
    "star": '<path fill="currentColor" d="M12 2.8l2.85 5.78 6.38.93-4.62 4.5 1.09 6.35'
    'L12 17.36l-5.7 3 1.09-6.35-4.62-4.5 6.38-.93z"/>',
}


def icon(name: str, size: int, cls: str = "") -> str:
    return (
        f'<svg class="i {cls}" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        f"{ICONS[name]}</svg>"
    )


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:100%;height:100%;overflow:hidden}
body{background-color:#fff;color:#0F172A;
  background-image:radial-gradient(circle,#E2E8F0 1.5px,rgba(255,255,255,0) 1.7px);
  background-size:24px 24px;background-position:12px 12px;
  font-family:Inter,"Segoe UI",-apple-system,BlinkMacSystemFont,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}
#stage{position:relative;width:100%;height:100%;display:grid}
#wires{position:absolute;inset:0;width:100%;height:100%;z-index:3;overflow:visible}
.i{display:block;flex:none}
.ico{display:inline-flex;align-items:center;justify-content:center;flex:none;border-radius:12px}
.head{grid-area:head}
.tag{display:inline-block;background:#EFF6FF;color:#1D4ED8;border:1px solid #BFDBFE;
  border-radius:999px;font-weight:700;letter-spacing:.08em}
.title-row{display:flex;align-items:center}
.title{font-weight:800;letter-spacing:-.025em;line-height:1.05}
.title .live{color:#059669}
.hook{color:#475569;font-weight:500}
.hook .nb{color:#2563EB;font-weight:800}.hook .ng{color:#059669;font-weight:800}
.card{position:relative;z-index:1;border-radius:20px;border:1.5px solid var(--bd);
  background:var(--bgc);--g:0;
  border-color:color-mix(in srgb,rgb(var(--acc)) calc(var(--g)*100%),var(--bd));
  box-shadow:0 0 0 calc(var(--g)*5px) rgba(var(--acc),calc(var(--g)*.10)),
    0 1px 2px rgba(15,23,42,.05),0 10px 28px rgba(15,23,42,.06)}
#s1{grid-area:s1;--bgc:#EFF6FF;--bd:#BFDBFE;--acc:37,99,235}
#s2{grid-area:s2;--bgc:#FFFFFF;--bd:#CBD5E1;--acc:79,70,229}
#drop{grid-area:drop;--bgc:#FFF1F2;--bd:#FECDD3;--acc:225,29,72}
#s3{grid-area:s3;--bgc:#ECFDF5;--bd:#6EE7B7;--acc:5,150,105}
.eyebrow{font-weight:800;letter-spacing:.08em;color:rgb(var(--acc))}
#s1 .eyebrow{color:#1D4ED8}#s3 .eyebrow{color:#047857}
.metrics{display:flex}
.metric{display:flex;align-items:baseline}
.metric .n{font-weight:800;letter-spacing:-.02em;color:#0F172A}
.metric .t{color:#334155;font-weight:600}
.sources{color:#64748B;font-weight:500}
.rows{display:grid}
.row{display:flex;align-items:center}
.row .ico{background:#EEF2FF;color:#4F46E5}
.rt{font-weight:750;color:#0F172A;line-height:1.2}
.rs{color:#64748B;font-weight:500}.rs b{color:#4F46E5;font-weight:800}
.dh{display:flex;align-items:center;color:#BE123C;font-weight:800;white-space:nowrap}
.dl{list-style:none;color:#9F1239;font-weight:500}
.dl li::before{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;
  background:#FB7185;margin-right:9px;vertical-align:middle}
.hero{display:flex;align-items:center;font-weight:800;letter-spacing:-.02em;line-height:1.1}
.hero .i{color:#059669}.hero .ng{color:#059669}
.spot{background:#fff;border:1.5px solid #10B981;border-radius:16px;display:grid;
  align-items:center;box-shadow:0 4px 14px rgba(5,150,105,.08)}
.spot-head{grid-area:sh;display:flex;align-items:center;font-weight:800;color:#065F46}
.spot-head .pair{display:flex;color:#059669}
.flow{grid-area:flow;display:flex;align-items:center}
.fp{display:inline-flex;align-items:center;background:#F8FAFC;border:1px solid #E2E8F0;
  border-radius:999px;font-weight:650;color:#0F172A;white-space:nowrap}
.fp .i{color:#475569}.fp.fast .i{color:#059669}
.farrow{color:#059669}
.badge{grid-area:badge;display:inline-flex;align-items:center;justify-self:start;
  background:#D1FAE5;color:#047857;border:1px solid #6EE7B7;border-radius:999px;
  font-weight:700;white-space:nowrap}
.minis{display:grid}
.mini{display:flex;align-items:center;background:#fff;border:1px solid #A7F3D0;border-radius:14px}
.mini .ico{background:#ECFDF5;color:#059669}
.mt{font-weight:750;line-height:1.2}.ms{color:#64748B;font-weight:500}
.nw{white-space:nowrap}
.cta{grid-area:cta;position:relative;z-index:1;display:flex;align-items:center;
  justify-content:space-between;background:#0F172A;color:#fff;border-radius:16px;
  box-shadow:0 2px 4px rgba(15,23,42,.10),0 14px 32px rgba(15,23,42,.18)}
.cta-l{display:flex;align-items:center}
.cta-l .i{color:#FACC15}
.cta-h{font-weight:800;letter-spacing:-.01em;white-space:nowrap}
.cta-s{color:#94A3B8;font-weight:500;white-space:nowrap}
.cta-btn{display:inline-flex;align-items:center;background:#10B981;color:#fff;
  font-weight:800;border-radius:999px;white-space:nowrap;
  box-shadow:0 6px 16px rgba(16,185,129,.30)}
#cta-arrow{display:inline-flex}
.foot{grid-area:foot;text-align:center;color:#64748B;font-weight:500}
.foot b{color:#0F172A;font-weight:700}.foot .gh{color:#2563EB;font-weight:600}

/* --- Portrait 1080x1350 (LinkedIn): strict top -> bottom spine ---------------------------- */
body.portrait #stage{padding:56px;grid-template-columns:minmax(0,1fr) 76px 282px;
  grid-template-rows:auto auto 61px auto 61px auto auto 1fr auto;
  grid-template-areas:"head head head" "s1 s1 s1" ". . ." "s2 . drop" ". . ." "s3 s3 s3"
    "cta cta cta" ". . ." "foot foot foot"}
.portrait .head{margin-bottom:22px}
.portrait .tag{font-size:16px;padding:6px 15px}
.portrait .title-row{gap:18px;margin-top:10px}
.portrait .title{font-size:54px}
.portrait .hook{font-size:25px;margin-top:10px}
.portrait .card{padding:23px 30px}
.portrait .eyebrow{font-size:16px}
.portrait .metrics{gap:48px;margin:10px 0 9px}
.portrait .metric{gap:12px}
.portrait .metric .n{font-size:46px}.portrait .metric .t{font-size:22px}
.portrait .sources{font-size:19px}
.portrait .rows{gap:12px;margin-top:14px}
.portrait .row{gap:16px}
.portrait .row .ico{width:50px;height:50px}
.portrait .rt{font-size:23px}.portrait .rs{font-size:18px;margin-top:3px}
.portrait #drop{align-self:center;padding:22px 24px}
.portrait .dh{font-size:25px;gap:10px}
.portrait .dl{font-size:17.5px;margin-top:12px;line-height:1.6}
.portrait #s3{padding:23px 30px 24px}
.portrait .hero{font-size:37px;gap:13px;margin:6px 0 12px}
.portrait .spot{padding:15px 22px;grid-template-columns:1fr auto;
  grid-template-areas:"sh badge" "flow flow";row-gap:10px}
.portrait .spot-head{font-size:25px;gap:12px}
.portrait .flow{gap:14px}
.portrait .fp{font-size:20px;padding:9px 18px;gap:9px}
.portrait .badge{font-size:17px;padding:7px 15px;gap:7px}
.portrait .minis{grid-template-columns:1fr 1fr;gap:16px;margin-top:12px}
.portrait .mini{padding:12px 18px;gap:14px}
.portrait .mini .ico{width:46px;height:46px}
.portrait .mt{font-size:21px}.portrait .ms{font-size:16.5px;margin-top:3px}
.portrait .foot{font-size:18px;line-height:1.4}
.portrait .cta{margin-top:22px;padding:17px 22px 17px 26px;gap:20px}
.portrait .cta-l{gap:16px}
.portrait .cta-h{font-size:26px}
.portrait .cta-s{font-size:17px;margin-top:4px}
.portrait .cta-btn{font-size:19px;padding:13px 22px 13px 24px;gap:10px}

/* --- Landscape 1200x675 (README): strict left -> right spine ------------------------------ */
body.landscape #stage{padding:36px 48px 20px;
  grid-template-columns:262px 56px 318px 56px minmax(0,1fr);
  grid-template-rows:auto 1fr auto auto 1fr auto;
  grid-template-areas:"head head head head head" ". . . . ." "s1 . s2 . s3" ". . drop . s3"
    ". . . . ." "foot foot foot foot foot"}
.landscape .head{}
.landscape .tag{font-size:12px;padding:4px 11px}
.landscape .title-row{gap:12px;margin-top:10px}
.landscape .title{font-size:34px}
.landscape .hook{font-size:17.5px;margin-top:4px}
.landscape .card{padding:17px 19px;align-self:start}
.landscape .eyebrow{font-size:11.5px;letter-spacing:.06em;white-space:nowrap}
.landscape .metrics{flex-direction:column;gap:6px;margin:12px 0 12px}
.landscape .metric{gap:8px}
.landscape .metric .n{font-size:28px}.landscape .metric .t{font-size:15px;white-space:nowrap}
.landscape .sources{font-size:13px;line-height:1.45}
.landscape .rows{gap:12px;margin-top:13px}
.landscape .row{gap:11px}
.landscape .row .ico{width:38px;height:38px;border-radius:10px}
.landscape .rt{font-size:15.5px;white-space:nowrap}.landscape .rs{font-size:13px;margin-top:1px}
.landscape #drop{margin-top:52px;padding:12px 16px}
.landscape .dh{font-size:18px;gap:8px}
.landscape .dl{font-size:13px;margin-top:6px;line-height:1.5}
.landscape .dl li::before{width:5px;height:5px;margin-right:7px}
.landscape #s3{padding:17px 19px 19px}
.landscape .hero{font-size:22.5px;gap:9px;margin:9px 0 12px;white-space:nowrap}
.landscape .spot{padding:12px 14px;grid-template-columns:1fr;
  grid-template-areas:"sh" "flow" "badge";row-gap:9px}
.landscape .spot-head{font-size:17px;gap:9px}
.landscape .flow{gap:8px}
.landscape .fp{font-size:14px;padding:5px 11px;gap:6px}
.landscape .badge{font-size:12.5px;padding:3px 10px;gap:5px}
.landscape .minis{gap:9px;margin-top:10px}
.landscape .mini{padding:9px 12px;gap:11px}
.landscape .mini .ico{width:34px;height:34px;border-radius:9px}
.landscape .mt{font-size:15.5px}.landscape .ms{font-size:12.5px;margin-top:1px}
.landscape .foot{font-size:13.5px}
.landscape .foot br{display:none}
"""

SCRIPT = r"""
const NS = 'http://www.w3.org/2000/svg';
const COLORS = {blue: '#2563EB', red: '#E11D48', green: '#059669'};
const DASH = 15, DASH_CYCLES = 6;
const conns = [];
const glows = [['s1', 0], ['s2', 0.33], ['drop', 0.42], ['s3', 0.66]];
function el(tag, attrs, parent) {
  const node = document.createElementNS(NS, tag);
  for (const k in attrs) node.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(node);
  return node;
}
function box(id) {
  const r = document.getElementById(id).getBoundingClientRect();
  return {l: r.left, t: r.top, r: r.right, b: r.bottom, cx: (r.left + r.right) / 2,
          cy: (r.top + r.bottom) / 2};
}
const overlapY = (a, b) => Math.round((Math.max(a.t, b.t) + Math.min(a.b, b.b)) / 2);
function build() {
  const svg = document.getElementById('wires');
  const defs = el('defs', {}, svg);
  for (const [name, color] of Object.entries(COLORS)) {
    const m = el('marker', {id: 'arrow-' + name, viewBox: '0 0 10 10', refX: '8.5', refY: '5',
      markerWidth: '12', markerHeight: '12', markerUnits: 'userSpaceOnUse',
      orient: 'auto'}, defs);
    el('path', {d: 'M0,0.8 L9.5,5 L0,9.2 z', fill: color}, m);
  }
  const s1 = box('s1'), s2 = box('s2'), dr = box('drop'), s3 = box('s3');
  const gap = 5, tip = 6;
  const spec = document.body.classList.contains('portrait') ? [
    ['blue', [s2.cx, s1.b + gap], [s2.cx, s2.t - tip]],
    ['red', [s2.r + gap, overlapY(s2, dr)], [dr.l - tip, overlapY(s2, dr)]],
    ['green', [s2.cx, s2.b + gap], [s2.cx, s3.t - tip]],
  ] : [
    ['blue', [s1.r + gap, overlapY(s1, s2)], [s2.l - tip, overlapY(s1, s2)]],
    ['red', [s2.cx, s2.b + gap], [s2.cx, dr.t - tip]],
    ['green', [s2.r + gap, overlapY(s2, s3)], [s3.l - tip, overlapY(s2, s3)]],
  ];
  for (const [color, p0, p1] of spec) {
    const d = `M${p0[0]},${p0[1]} L${p1[0]},${p1[1]}`, c = COLORS[color];
    el('path', {d, fill: 'none', stroke: c, 'stroke-width': '7', 'stroke-opacity': '0.09',
                'stroke-linecap': 'round'}, svg);
    const dash = el('path', {d, fill: 'none', stroke: c, 'stroke-width': '2.5',
      'stroke-dasharray': '8 7', 'stroke-linecap': 'round',
      'marker-end': `url(#arrow-${color})`}, svg);
    const packets = [];
    for (let i = 0; i < 2; i++) {
      const p = el('g', {}, svg);
      el('circle', {r: 12, fill: c, opacity: '0.14'}, p);
      el('circle', {r: 6, fill: c}, p);
      el('circle', {r: 2.4, fill: '#ffffff'}, p);
      packets.push(p);
    }
    conns.push({dash, packets, n: 2, m: 2, len: dash.getTotalLength()});
  }
  window.__lengths = conns.map(c => Math.round(c.len));
}
window.setFrame = function (t) {
  t = ((t % 1) + 1) % 1;
  for (const c of conns) {
    c.dash.style.strokeDashoffset = (-t * DASH * DASH_CYCLES).toFixed(2);
    c.packets.forEach((p, i) => {
      const u = (t * c.m + i / c.n) % 1;
      const pt = c.dash.getPointAtLength(u * c.len);
      p.setAttribute('transform', `translate(${pt.x.toFixed(2)},${pt.y.toFixed(2)})`);
      p.setAttribute('opacity', Math.min(1, 2 * Math.sin(Math.PI * u)).toFixed(3));
    });
  }
  for (const [id, phase] of glows) {
    const g = Math.pow(0.5 + 0.5 * Math.cos(2 * Math.PI * (t - phase)), 3);
    document.getElementById(id).style.setProperty('--g', g.toFixed(3));
  }
  const arrow = document.getElementById('cta-arrow');
  if (arrow) {
    arrow.style.transform = `translateY(${(3 * Math.sin(2 * Math.PI * t)).toFixed(2)}px)`;
  }
};
window.__ready = document.fonts.ready.then(() => { build(); window.setFrame(0); return true; });
"""


def _ring(size: int) -> str:
    dots = "".join(
        f'<circle transform="rotate({i * 30}) translate(0,-38)" r="5.6"/>' for i in range(12)
    )
    return (
        f'<svg class="i" width="{size}" height="{size}" viewBox="-50 -50 100 100">'
        f'<circle r="49" fill="#1E3A8A"/><g fill="#FACC15">{dots}</g></svg>'
    )


def build_html(nums: dict[str, str], layout: Layout) -> str:
    n = {k: html.escape(v) for k, v in nums.items()}
    big = layout.name == "portrait"
    s = 26 if big else 20  # row icon size
    # LinkedIn card: CTA towards GitHub and the post's comments. README: already on GitHub.
    cta = (
        f'<aside class="cta"><div class="cta-l">{icon("star", 38)}<div>'
        '<div class="cta-h">Try it free &amp; Star on GitHub</div>'
        '<div class="cta-s">github.com/saberfazliahmadi/eu-tech-jobs-live</div></div></div>'
        '<span class="cta-btn">Direct links in comments'
        f'<span id="cta-arrow">{icon("arrow-down", 22)}</span></span></aside>'
        if big
        else ""
    )
    url = (
        "" if big else (' · <span class="gh">github.com/saberfazliahmadi/eu-tech-jobs-live</span>')
    )
    body = f"""
<div id="stage">
  <svg id="wires"></svg>
  <header class="head">
    <span class="tag">OPEN-SOURCE · UPDATED DAILY</span>
    <div><div class="title-row">{_ring(60 if big else 40)}
      <h1 class="title">EU Tech &amp; AI Jobs <span class="live">— Live</span></h1></div>
    <p class="hook"><span class="nb">{n["raw"]}</span> raw ATS postings →
      <span class="ng">{n["active"]}</span> real roles, matched to your CV locally</p></div>
  </header>
  <section id="s1" class="card">
    <div class="eyebrow">1 · DIRECT FROM OFFICIAL BOARDS</div>
    <div class="metrics">
      <div class="metric"><span class="n">{n["boards"]}</span>
        <span class="t">EU Tech &amp; AI Companies</span></div>
      <div class="metric"><span class="n">{n["raw"]}</span>
        <span class="t">Raw Ads / Day</span></div>
    </div>
    <div class="sources"><span class="nw">Greenhouse · Ashby · Lever ·</span>
      <span class="nw">SmartRecruiters · Personio</span> <span class="nw">(No Scraping)</span></div>
  </section>
  <section id="s2" class="card">
    <div class="eyebrow">2 · FILTER &amp; POSTING X-RAY (IN RAM)</div>
    <div class="rows">
      <div class="row"><span class="ico">{icon("banknote", s)}</span><div>
        <div class="rt">Pay Extracted</div><div class="rs"><b>{n["pay_pct"]}%</b> show salary</div>
      </div></div>
      <div class="row"><span class="ico">{icon("passport", s)}</span><div>
        <div class="rt">Visa &amp; No-Sponsorship Check</div><div class="rs">read per ad</div>
      </div></div>
      <div class="row"><span class="ico">{icon("verified", s)}</span><div>
        <div class="rt">English Verified + Tech Stack</div><div class="rs">zero JDs saved</div>
      </div></div>
    </div>
  </section>
  <aside id="drop" class="card">
    <div class="dh">{icon("x-circle", 28 if big else 20)}{n["dropped"]} Dropped</div>
    <ul class="dl"><li>Reposts &amp; &gt;{n["max_age"]}d stale</li><li>Non-EU / noise</li>
      <li>{n["hidden_lang"]} hidden local-lang</li></ul>
  </aside>
  <section id="s3" class="card">
    <div class="eyebrow">3 · READY IN SECONDS — ZERO LOGIN</div>
    <div class="hero">{icon("check-circle", 40 if big else 26)}
      <span><span class="ng">{n["active"]}</span> Fresh, Verified EU Roles</span></div>
    <div class="spot">
      <div class="spot-head"><span class="pair">{icon("lock", 26 if big else 19)}
        {icon("sparkle", 26 if big else 19)}</span>100% Local CV Match</div>
      <div class="flow"><span class="fp">{icon("file", 20 if big else 15)}Paste CV / Skills</span>
        <span class="farrow">{icon("arrow", 24 if big else 17)}</span>
        <span class="fp fast">{icon("zap", 20 if big else 15)}Ranked in &lt;15ms</span></div>
      <span class="badge">{icon("shield", 18 if big else 14)}Never leaves browser</span>
    </div>
    <div class="minis">
      <div class="mini"><span class="ico">{icon("dashboard", 24 if big else 18)}</span><div>
        <div class="mt">Live Dashboard</div>
        <div class="ms">Country · AI/ML · Pay · Visa · Interns</div>
      </div></div>
      <div class="mini"><span class="ico">{icon("rss", 24 if big else 18)}</span><div>
        <div class="mt">Zero-Email Feeds</div>
        <div class="ms">Atom / RSS for Slack &amp; Discord</div>
      </div></div>
    </div>
  </section>
  {cta}
  <footer class="foot">Free · Open Source · Zero Tracking · Built by <b>Saber Fazliahmadi</b>{url}
  </footer>
</div>"""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f"<title>eu-tech-jobs-live infographic</title><style>{CSS}</style></head>"
        f'<body class="{layout.name}">{body}<script>{SCRIPT}</script></body></html>'
    )


# --- Minimal DevTools-protocol client (stdlib only) ------------------------------------------


class DevTools:
    """Just enough RFC 6455 to talk JSON to a local Chrome page target."""

    def __init__(self, ws_url: str) -> None:
        url = urllib.parse.urlparse(ws_url)
        self.sock = socket.create_connection((url.hostname, url.port), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        request = (
            f"GET {url.path} HTTP/1.1\r\nHost: {url.hostname}:{url.port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode())
        self.buf = bytearray()
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, _, rest = bytes(self.buf).partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise RuntimeError(f"WebSocket handshake failed: {head[:120]!r}")
        self.buf = bytearray(rest)
        self.next_id = 0

    def _fill(self) -> None:
        chunk = self.sock.recv(1 << 20)
        if not chunk:
            raise ConnectionError("DevTools connection closed")
        self.buf += chunk

    def _take(self, size: int) -> bytes:
        while len(self.buf) < size:
            self._fill()
        out = bytes(self.buf[:size])
        del self.buf[:size]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        size = len(payload)
        if size < 126:
            header.append(0x80 | size)
        elif size < 1 << 16:
            header.append(0x80 | 126)
            header += struct.pack(">H", size)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", size)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)

    def _recv_message(self) -> bytes:
        parts: list[bytes] = []
        while True:
            b0, b1 = self._take(2)
            size = b1 & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._take(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._take(8))[0]
            mask = self._take(4) if b1 & 0x80 else None
            data = self._take(size)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            opcode = b0 & 0x0F
            if opcode == 0x9:  # ping
                self._send_frame(0xA, data)
                continue
            if opcode == 0x8:
                raise ConnectionError("DevTools connection closed by browser")
            parts.append(data)
            if b0 & 0x80:
                return b"".join(parts)

    def call(self, method: str, **params: object) -> dict:
        self.next_id += 1
        msg_id = self.next_id
        self._send_frame(
            0x1, json.dumps({"id": msg_id, "method": method, "params": params}).encode()
        )
        while True:
            msg = json.loads(self._recv_message())
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"{method} failed: {msg['error']}")
                return msg.get("result", {})

    def evaluate(self, expression: str) -> object:
        result = self.call(
            "Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True
        )
        if "exceptionDetails" in result:
            raise RuntimeError(f"page error: {result['exceptionDetails']}")
        return result.get("result", {}).get("value")

    def close(self) -> None:
        self.sock.close()


def find_browser() -> str:
    env = os.environ.get("CHROME_PATH")
    if env and Path(env).is_file():
        return env
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for path in candidates:
        if Path(path).is_file():
            return path
    raise SystemExit("No Chrome / Edge found. Set CHROME_PATH to a Chromium-based browser.")


class Browser:
    def __init__(self, executable: str) -> None:
        self.profile = tempfile.TemporaryDirectory(
            prefix="infographic-", ignore_cleanup_errors=True
        )
        self.proc = subprocess.Popen(
            [
                executable,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                "--force-color-profile=srgb",
                "--no-first-run",
                "--no-default-browser-check",
                "--remote-debugging-port=0",
                f"--user-data-dir={self.profile.name}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        port_file = Path(self.profile.name) / "DevToolsActivePort"
        deadline = time.monotonic() + 30
        while not (port_file.is_file() and port_file.read_text().strip()):
            if time.monotonic() > deadline or self.proc.poll() is not None:
                self.close()
                raise SystemExit("Browser did not start its DevTools endpoint.")
            time.sleep(0.1)
        port = int(port_file.read_text().split()[0])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=10) as resp:
            targets = json.load(resp)
        page = next(t for t in targets if t.get("type") == "page")
        self.tab = DevTools(page["webSocketDebuggerUrl"])

    def close(self) -> None:
        if getattr(self, "tab", None):
            self.tab.close()
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.profile.cleanup()


def render_frames(browser: Browser, page: Path, layout: Layout, count: int) -> list[bytes]:
    tab = browser.tab
    tab.call(
        "Emulation.setDeviceMetricsOverride",
        width=layout.width,
        height=layout.height,
        deviceScaleFactor=1,
        mobile=False,
    )
    tab.call("Page.enable")
    tab.call("Page.navigate", url=page.as_uri())
    deadline = time.monotonic() + 30
    while tab.evaluate("document.readyState === 'complete' && !!window.__ready") is not True:
        if time.monotonic() > deadline:
            raise SystemExit("Infographic page did not load.")
        time.sleep(0.05)
    tab.evaluate("window.__ready")
    print(f"  {layout.name} connector lengths (px):", tab.evaluate("window.__lengths"))
    frames = []
    for i in range(count):
        tab.evaluate(
            f"window.setFrame({i / count!r}); new Promise(r => "
            "requestAnimationFrame(() => requestAnimationFrame(() => r(true))))"
        )
        shot = tab.call("Page.captureScreenshot", format="png")
        frames.append(base64.b64decode(shot["data"]))
    return frames


# --- Encoding --------------------------------------------------------------------------------


def encode_gif(png_frames: list[bytes], output: Path, frame_ms: int) -> None:
    """Shared palette + 'unchanged pixel = transparent' deltas: small, exact, seamless."""
    try:
        from PIL import Image, ImageChops
    except ImportError as exc:  # pragma: no cover - rendering-only dependency
        raise SystemExit("Pillow is required for rendering: pip install Pillow") from exc

    frames = [Image.open(io.BytesIO(data)).convert("RGB") for data in png_frames]
    width, height = frames[0].size
    picks = sorted({0, len(frames) // 4, len(frames) // 2, 3 * len(frames) // 4})
    sample = Image.new("RGB", (width, height * len(picks)))
    for row, idx in enumerate(picks):
        sample.paste(frames[idx], (0, row * height))
    palette_img = sample.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
    palette = (palette_img.getpalette() or [])[: 255 * 3]
    palette += [0] * (255 * 3 - len(palette)) + [255, 0, 255]  # index 255: transparency
    palette_img.putpalette(palette)

    TRANSPARENT = 255
    indexed = [f.quantize(palette=palette_img, dither=Image.Dither.NONE) for f in frames]
    out_frames = [indexed[0]]
    for prev, cur in zip(indexed, indexed[1:], strict=False):
        prev_l = Image.frombytes("L", prev.size, prev.tobytes())
        cur_l = Image.frombytes("L", cur.size, cur.tobytes())
        same = ImageChops.difference(prev_l, cur_l).point(lambda v: 255 if v == 0 else 0)
        delta = cur.copy()
        delta.paste(TRANSPARENT, mask=same)
        out_frames.append(delta)

    output.parent.mkdir(parents=True, exist_ok=True)
    out_frames[0].save(
        output,
        save_all=True,
        append_images=out_frames[1:],
        duration=frame_ms,
        loop=0,
        disposal=1,
        transparency=TRANSPARENT,
        optimize=False,
    )


def encode_mp4(png_frames: list[bytes], output: Path, fps: int, loops: int) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    with tempfile.TemporaryDirectory(prefix="infographic-mp4-") as tmp:
        for i, data in enumerate(png_frames * loops):
            (Path(tmp) / f"f{i:05d}.png").write_bytes(data)
        subprocess.run(
            [
                ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps),
                "-i", str(Path(tmp) / "f%05d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-crf", "18", "-movflags", "+faststart", str(output),
            ],
            check=True,
        )  # fmt: skip
    return True


# --- CLI -------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stats", type=Path, default=STATS_FILE)
    parser.add_argument("--frames-dir", type=Path, help="also keep every rendered PNG frame here")
    parser.add_argument("--no-mp4", action="store_true", help="skip the optional MP4 export")
    args = parser.parse_args(argv)

    nums = load_numbers(args.stats)
    print("live numbers:", ", ".join(f"{k}={v}" for k, v in nums.items()))
    ok = True
    browser = Browser(find_browser())
    try:
        with tempfile.TemporaryDirectory(prefix="infographic-page-") as tmp:
            for layout in LAYOUTS:
                page = Path(tmp) / f"{layout.name}.html"
                page.write_text(build_html(nums, layout), encoding="utf-8")
                frames = render_frames(browser, page, layout, FRAMES)
                if args.frames_dir:
                    target = args.frames_dir / layout.name
                    target.mkdir(parents=True, exist_ok=True)
                    for i, data in enumerate(frames):
                        (target / f"frame_{i:03d}.png").write_bytes(data)
                encode_gif(frames, layout.output, FRAME_MS)
                size = layout.output.stat().st_size
                within = size < layout.max_bytes
                ok &= within
                print(
                    f"{layout.output.relative_to(ROOT).as_posix()}: {layout.width}x{layout.height}"
                    f", {FRAMES} frames, {FRAMES * FRAME_MS / 1000:.1f}s loop, {size:,} bytes"
                    f" ({'OK' if within else 'OVER'} < {layout.max_bytes:,})"
                )
                if layout.name == "portrait" and not args.no_mp4:
                    if not shutil.which("ffmpeg"):
                        print("ffmpeg not found: skipped the optional MP4 export")
                        continue
                    mp4 = layout.output.with_suffix(".mp4")
                    loop_frames = round(MP4_FPS * FRAMES * FRAME_MS / 1000)
                    mp4_frames = render_frames(browser, page, layout, loop_frames)
                    encode_mp4(mp4_frames, mp4, MP4_FPS, MP4_LOOPS)
                    print(f"{mp4.relative_to(ROOT).as_posix()}: {mp4.stat().st_size:,} bytes")
    finally:
        browser.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
