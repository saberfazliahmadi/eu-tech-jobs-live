"""Render the animated architecture infographic GIFs from live ``weekly_stats.json`` numbers.

Outputs (both seamless ``loop=0`` GIFs, frame 0 fully drawn so it works as a thumbnail):

* ``exports/linkedin-infographic.gif``  1080x1080 social card (git-ignored)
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
    Layout("square", 1080, 1080, ROOT / "exports" / "linkedin-infographic.gif", 4_500_000),
    Layout("landscape", 1200, 675, ROOT / "docs" / "assets" / "demo-preview.gif", 2_500_000),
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
        "filtered": f"{int(head['ghost_and_noise_filtered']):,}",
        "hidden_lang": f"{int(head['hidden_local_lang_filtered']):,}",
        "pay_pct": pay_text,
        "max_age": str(int(stats.get("max_age_days", 14))),
    }


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:100%;height:100%;overflow:hidden}
body{background:#0b0d12;color:#e8edf7;
  font-family:"Segoe UI",Inter,-apple-system,BlinkMacSystemFont,Arial,sans-serif;
  -webkit-font-smoothing:antialiased}
#bg{position:absolute;inset:0;background:radial-gradient(ellipse 72% 58% at 50% 44%,
  #141d38 0%,rgba(20,29,56,.6) 42%,rgba(11,13,18,0) 82%)}
#stage{position:relative;width:100%;height:100%;display:grid}
#wires{position:absolute;inset:0;width:100%;height:100%;z-index:3;overflow:visible}
.head{grid-area:head;display:flex;align-items:center}
.ring{flex:none}
.title{font-weight:800;letter-spacing:-.02em;line-height:1.08;color:#fff}
.title .live{color:#34d399;font-weight:700}
.dot{display:inline-block;border-radius:50%;background:#34d399;vertical-align:middle}
.sub{color:#a9b4cc;font-weight:500}
.sub .nb{color:#60a5fa;font-weight:800}.sub .ng{color:#34d399;font-weight:800}
.card{position:relative;z-index:1;background:#131926;border:1.5px solid #26334d;
  border-radius:18px;--g:0;--acc:96,165,250;
  border-color:color-mix(in srgb,rgb(var(--acc)) calc(var(--g)*85%),#26334d);
  box-shadow:0 0 calc(2px + var(--g)*34px) rgba(var(--acc),calc(var(--g)*.42)),
    inset 0 1px 0 rgba(255,255,255,.035)}
.blue{--acc:96,165,250}.red{--acc:248,113,113}.gold{--acc:250,204,21}.green{--acc:52,211,153}
.label{font-weight:800;letter-spacing:.07em;color:rgb(var(--acc))}
.pills{display:flex;flex-wrap:wrap}
.pill{display:inline-flex;align-items:center;border:1.5px solid rgba(96,165,250,.5);
  background:rgba(59,130,246,.13);color:#dbeafe;border-radius:999px;font-weight:650}
.metrics{display:flex}
.metric{display:flex;align-items:baseline;background:#0f1422;border:1.5px solid #26334d;
  border-radius:12px}
.metric .n{font-weight:800;color:#60a5fa}.metric .t{color:#c9d3e6;font-weight:600}
.h{font-weight:750;color:#fff;line-height:1.2}
.items{list-style:none}
.items li{color:#d7deea;font-weight:550;line-height:1.25}
.x{color:#f87171;font-weight:900}
.hl{color:#facc15;font-weight:800}
.note{color:#8b96ad;font-weight:500}
.chip{display:inline-block;border-radius:999px;font-weight:700;white-space:nowrap}
.chip.gold{background:rgba(250,204,21,.12);color:#facc15;border:1px solid rgba(250,204,21,.45)}
.chip.green{background:rgba(52,211,153,.13);color:#34d399;border:1px solid rgba(52,211,153,.5)}
.filt{text-align:center;color:#f87171;font-weight:800;white-space:nowrap}
.s3h{font-weight:800;color:#fff}
.s3h .ng{color:#34d399}
.outs{display:grid}
.out{background:#0f1422;border:1.5px solid #26334d;border-radius:14px}
.out .ot{font-weight:750;color:#fff}
.out.local{border-color:rgba(52,211,153,.55)}
.out.local .ot{color:#34d399}
.out .od{color:#a9b4cc;font-weight:500;line-height:1.3}
.nw{white-space:nowrap}
.foot{grid-area:foot;align-self:end;color:#8b96ad;text-align:center;
  border-top:1px solid #1f2a40;font-weight:500}
.foot b{color:#e8edf7;font-weight:700}.foot .gh{color:#60a5fa;font-weight:600}
#s1{grid-area:s1}#gate{grid-area:gate}#xray{grid-area:xray}#filt{grid-area:filt}#s3{grid-area:s3}

/* --- Square 1080x1080: top-to-bottom story ------------------------------------------------ */
body.square #stage{padding:28px 46px 20px;grid-template-columns:1fr 1fr;column-gap:66px;
  grid-template-rows:auto auto auto 134px auto 1fr auto;
  grid-template-areas:"head head" "s1 s1" "gate xray" "filt ." "s3 s3" ". ." "foot foot"}
.square .head{gap:22px;margin-bottom:14px}
.square .title{font-size:52px}.square .dot{width:14px;height:14px;margin:0 6px 6px 10px}
.square .sub{font-size:25px;margin-top:8px}
.square #s1{padding:18px 26px 20px}
.square .label{font-size:17px}
.square .pills{gap:11px;margin:12px 0 14px}
.square .pill{font-size:23px;padding:7px 19px}
.square .metrics{gap:14px}
.square .metric{gap:10px;padding:9px 18px}
.square .metric .n{font-size:30px}.square .metric .t{font-size:21px}
.square #gate,.square #xray{margin-top:50px;padding:16px 22px 18px}
.square .h{font-size:25px;margin:8px 0 12px}
.square .items li{font-size:22px;margin-top:9px}
.square .note{font-size:17px}
.square .chip{font-size:16px;padding:3px 11px;margin-left:6px;vertical-align:3px}
.square #filt{align-self:end;justify-self:center;margin-bottom:10px;font-size:24px;
  padding:8px 26px}
.square #s3{padding:16px 22px 17px}
.square .s3h{font-size:26px;margin:4px 0 12px}
.square .outs{grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.square .out{padding:12px 16px 13px}
.square .out .ot{font-size:22px}.square .out .od{font-size:18px;margin-top:6px}
.square .out .chip{font-size:15px;padding:2px 9px;margin:8px 0 0}
.square .foot{font-size:19px;padding-top:8px;line-height:1.35}

/* --- Landscape 1200x675: left-to-right story ---------------------------------------------- */
body.landscape #stage{padding:22px 30px 14px;grid-template-columns:278px minmax(0,1fr) 344px;
  column-gap:46px;grid-template-rows:auto 1fr auto auto auto 1fr auto;
  grid-template-areas:"head head head" ". . ." "s1 gate s3" "s1 xray s3" "filt xray s3" ". . ."
    "foot foot foot"}
.landscape .head{gap:16px;margin-bottom:6px}
.landscape .title{font-size:37px}.landscape .dot{width:10px;height:10px;margin:0 4px 4px 8px}
.landscape .sub{font-size:20px;margin-top:4px}
.landscape #s1{padding:15px 17px 17px;align-self:start}
.landscape .label{font-size:13.5px}
.landscape .pills{gap:7px;margin:11px 0 13px}
.landscape .pill{font-size:16.5px;padding:5px 13px}
.landscape .metrics{flex-direction:column;gap:8px}
.landscape .metric{gap:8px;padding:6px 11px}
.landscape .metric .n{font-size:22.5px}.landscape .metric .t{font-size:15.5px;white-space:nowrap}
.landscape #gate,.landscape #xray{padding:14px 18px 16px;align-self:start}
.landscape #xray{margin-top:44px}
.landscape .h{font-size:20.5px;margin:7px 0 6px}
.landscape .items li{font-size:18px;margin-top:7px}
.landscape .note{font-size:14px}
.landscape .chip{font-size:13px;padding:2px 8px;margin-left:5px;vertical-align:2px}
.landscape #filt{align-self:end;margin-top:22px;font-size:20px;padding:11px 12px}
.landscape #s3{align-self:start;padding:14px 16px 16px}
.landscape .s3h{font-size:19px;margin:6px 0 12px;line-height:1.3}
.landscape .s3h .then{display:block;color:#a9b4cc;font-size:17.5px;font-weight:650}
.landscape .outs{gap:11px}
.landscape .out{padding:11px 14px 12px}
.landscape .out .ot{font-size:19px}.landscape .out .od{font-size:15.5px;margin-top:3px}
.landscape .out .chip{font-size:12.5px;padding:1px 7px;margin-left:4px}
.landscape .foot{font-size:15.5px;padding-top:9px}
.landscape .foot br{display:none}
"""

SCRIPT = r"""
const NS = 'http://www.w3.org/2000/svg';
const COLORS = {blue: '#60a5fa', green: '#34d399', red: '#f87171'};
const DASH = 18, DASH_CYCLES = 6;
const conns = [];
const glows = [['s1', 0], ['gate', 0.3], ['filt', 0.36], ['xray', 0.42], ['s3', 0.66]];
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
function curve(p0, d0, p1, d1) {
  const k = Math.max(18, 0.45 * Math.hypot(p1[0] - p0[0], p1[1] - p0[1]));
  return `M${p0[0]},${p0[1]} C${p0[0] + d0[0] * k},${p0[1] + d0[1] * k} ` +
         `${p1[0] - d1[0] * k},${p1[1] - d1[1] * k} ${p1[0]},${p1[1]}`;
}
function build() {
  const svg = document.getElementById('wires');
  const defs = el('defs', {}, svg);
  const blur = el('filter', {id: 'blur', x: '-1', y: '-1', width: '3', height: '3'}, defs);
  el('feGaussianBlur', {stdDeviation: '4'}, blur);
  for (const [name, color] of Object.entries(COLORS)) {
    const m = el('marker', {id: 'arrow-' + name, viewBox: '0 0 10 10', refX: '8', refY: '5',
      markerWidth: '13', markerHeight: '13', markerUnits: 'userSpaceOnUse',
      orient: 'auto'}, defs);
    el('path', {d: 'M0,0 L10,5 L0,10 z', fill: color}, m);
  }
  const s1 = box('s1'), g = box('gate'), x = box('xray'), f = box('filt'), s3 = box('s3');
  const D = [0, 1], R = [1, 0], L = [-1, 0];
  const square = document.body.classList.contains('square');
  const spec = square ? [
    ['blue', [g.cx, s1.b + 5], D, [g.cx, g.t - 7], D, 2, 2, 6],
    ['blue', [g.r + 5, g.cy], R, [x.l - 7, x.cy], R, 2, 2, 6],
    ['green', [x.cx, x.b + 5], D, [x.cx, s3.t - 7], D, 2, 2, 6],
    ['red', [g.cx, g.b + 5], D, [f.cx, f.t - 7], D, 2, 2, 4.5],
  ] : [
    ['blue', [s1.r + 5, g.cy], R, [g.l - 7, g.cy], R, 2, 2, 5],
    ['blue', [g.cx, g.b + 5], D, [x.cx, x.t - 7], D, 2, 2, 5],
    ['green', [x.r + 5, x.cy], R, [s3.l - 7, x.cy], R, 2, 2, 5],
    ['red', [g.l - 5, g.b - 22], L, [f.r + 7, f.cy], L, 2, 2, 4],
  ];
  for (const [color, p0, d0, p1, d1, n, m, r] of spec) {
    const d = curve(p0, d0, p1, d1), c = COLORS[color];
    el('path', {d, fill: 'none', stroke: c, 'stroke-width': '9', 'stroke-opacity': '0.10',
                'stroke-linecap': 'round'}, svg);
    const dash = el('path', {d, fill: 'none', stroke: c, 'stroke-width': '3',
      'stroke-dasharray': '10 8', 'stroke-linecap': 'round',
      'marker-end': `url(#arrow-${color})`}, svg);
    const packets = [];
    for (let i = 0; i < n; i++) {
      const p = el('g', {}, svg);
      el('circle', {r: r * 2.3, fill: c, opacity: '0.45', filter: 'url(#blur)'}, p);
      el('circle', {r, fill: c}, p);
      el('circle', {r: r * 0.45, fill: '#ffffff', opacity: '0.9'}, p);
      packets.push(p);
    }
    conns.push({dash, packets, n, m, len: dash.getTotalLength()});
    window.__lengths = conns.map(c => Math.round(c.len));
  }
}
window.setFrame = function (t) {
  t = ((t % 1) + 1) % 1;
  for (const c of conns) {
    c.dash.style.strokeDashoffset = (-t * DASH * DASH_CYCLES).toFixed(2);
    c.packets.forEach((p, i) => {
      const u = (t * c.m + i / c.n) % 1;
      const pt = c.dash.getPointAtLength(u * c.len);
      p.setAttribute('transform', `translate(${pt.x.toFixed(2)},${pt.y.toFixed(2)})`);
      p.setAttribute('opacity', Math.min(1, 1.7 * Math.sin(Math.PI * u)).toFixed(3));
    });
  }
  for (const [id, phase] of glows) {
    const g = Math.pow(0.5 + 0.5 * Math.cos(2 * Math.PI * (t - phase)), 3);
    document.getElementById(id).style.setProperty('--g', g.toFixed(3));
  }
  document.getElementById('stars').setAttribute('transform', `rotate(${(30 * t).toFixed(3)})`);
  document.getElementById('live').style.opacity =
    (0.55 + 0.45 * Math.cos(2 * Math.PI * t)).toFixed(3);
};
window.__ready = document.fonts.ready.then(() => { build(); window.setFrame(0); return true; });
"""


def _ring(size: int) -> str:
    dots = []
    for i in range(12):
        dots.append(f'<circle transform="rotate({i * 30}) translate(0,-36)" r="5.2"/>')
    return (
        f'<svg class="ring" width="{size}" height="{size}" viewBox="-50 -50 100 100">'
        '<circle r="48" fill="#003399" opacity="0.9"/>'
        f'<g id="stars" fill="#facc15">{"".join(dots)}</g></svg>'
    )


def build_html(nums: dict[str, str], layout: Layout) -> str:
    n = {k: html.escape(v) for k, v in nums.items()}
    ring = _ring(80 if layout.name == "square" else 54)
    pills = "".join(
        f'<span class="pill">{p}</span>'
        for p in ("Greenhouse", "Ashby", "Lever", "SmartRecruiters", "Personio")
    )
    body = f"""
<div id="bg"></div>
<div id="stage">
  <svg id="wires"></svg>
  <header class="head">{ring}<div>
    <h1 class="title">EU Tech &amp; AI Jobs <span class="live">— Live</span>
      <span class="dot" id="live"></span></h1>
    <p class="sub">How <span class="nb">{n["raw"]}</span> raw ATS postings become
      <span class="ng">{n["active"]}</span> verified roles daily</p></div>
  </header>
  <section id="s1" class="card blue">
    <div class="label">STAGE 1 · DIRECT OFFICIAL ATS APIs · NO SCRAPING</div>
    <div class="pills">{pills}</div>
    <div class="metrics">
      <div class="metric"><span class="n">{n["boards"]}</span>
        <span class="t">EU Tech &amp; AI Companies</span></div>
      <div class="metric"><span class="n">{n["raw"]}</span>
        <span class="t">Raw Postings / Day</span></div>
    </div>
  </section>
  <section id="gate" class="card red">
    <div class="label">STAGE 2 · DETERMINISTIC ENGINE</div>
    <div class="h">🛡️ Anti-Ghost-Job &amp; English Gate</div>
    <ul class="items">
      <li><span class="x">✕</span> Reposts &amp; Stale (&gt;{n["max_age"]}d)
        <span class="note">· first-seen ledger</span></li>
      <li><span class="x">✕</span> Non-EU &amp; Non-Tech Noise</li>
      <li><span class="x">✕</span> {n["hidden_lang"]} Hidden Local-Lang Ads</li>
    </ul>
  </section>
  <section id="xray" class="card gold">
    <div class="label">STAGE 2 · POSTING X-RAY</div>
    <div class="h">🔬 Posting X-Ray<span class="chip gold">RAM only · zero JDs saved</span></div>
    <ul class="items">
      <li>💰 Salary Parsed <span class="hl">({n["pay_pct"]}% pay coverage)</span></li>
      <li>🛂 Visa Offered / 🚫 No Sponsorship</li>
      <li>🗣️ English Verified + Tech Stack Tags</li>
    </ul>
  </section>
  <div id="filt" class="card red filt">🗑️ Filtered Out ({n["filtered"]})</div>
  <section id="s3" class="card green">
    <div class="label">STAGE 3 · ZERO-LOGIN OUTPUTS</div>
    <div class="s3h">✅ <span class="ng">{n["active"]}</span> Fresh, Verified EU Roles
      <span class="then">→ 3 Zero-Login Outputs</span></div>
    <div class="outs">
      <div class="out local"><div class="ot">⚡ 100% Local CV Match</div>
        <div class="od">Paste CV/skills → <span class="nw">ranked in &lt;15ms</span></div>
        <span class="chip green">🔒 Never leaves browser</span></div>
      <div class="out"><div class="ot">🚀 Live Dashboard</div>
        <div class="od">Filter by Country, AI/ML, Pay, Visa &amp; Internships</div></div>
      <div class="out"><div class="ot">📡 Zero-Email Feeds</div>
        <div class="od">Subscribe via Atom / RSS in Slack or Discord</div></div>
    </div>
  </section>
  <footer class="foot">100% Open Source · Free · Zero Tracking · Built by
    <b>Saber Fazliahmadi</b> ·<br>
    <span class="gh">github.com/saberfazliahmadi/eu-tech-jobs-live</span>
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
                if layout.name == "square" and not args.no_mp4:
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
