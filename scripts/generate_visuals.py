"""Deterministic concept diagrams for backend-all-in-one-visualized.

Reads concepts/manifest.json and writes one PNG per concept plus two contact
sheets. Only matplotlib (and its bundled numpy/PIL) is used.
"""

import json
import math
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyBboxPatch, Polygon, Rectangle

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "concepts" / "manifest.json"
VISUALS = ROOT / "assets" / "visuals"

NAVY = "#17365D"
BLUE = "#2E74B5"
ORANGE = "#E07B39"
GREY = "#E8EEF5"
DARK = "#263238"
WHITE = "#FFFFFF"
MUTED = "#54636E"
FAINT = "#9AA7B2"
PALE_ORANGE = "#FBEDE4"
PALE_BLUE = "#EAF2FA"

plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Helvetica", "sans-serif"]


# ---------------------------------------------------------------------------
# Small drawing helpers. Diagram coordinates are 0..100 x, 0..56 y.
# ---------------------------------------------------------------------------
def _text(ax, x, y, s, size=9, color=DARK, weight="normal", ha="center",
          va="center", rotation=0, z=4, bbox=None):
    ax.text(x, y, s, fontsize=size, color=color, fontweight=weight,
            ha=ha, va=va, rotation=rotation, zorder=z, linespacing=1.1,
            bbox=bbox)


def node(ax, x, y, w, h, label, face=WHITE, edge=BLUE, size=8.8,
         weight="normal", text_color=DARK, lw=1.5, rounding=0.9):
    patch = FancyBboxPatch(
        (x - w / 2, y - h / 2), w, h,
        boxstyle="round,pad=0.02,rounding_size=%s" % rounding,
        facecolor=face, edgecolor=edge, linewidth=lw, zorder=2,
    )
    ax.add_patch(patch)
    _text(ax, x, y, label, size=size, color=text_color,
          weight=weight, z=3)


def arrow(ax, p1, p2, color=NAVY, lw=1.7, style="-|>", rad=0.0, ls="-"):
    ax.annotate(
        "", xy=p2, xytext=p1,
        arrowprops=dict(arrowstyle=style, color=color, lw=lw,
                        linestyle=ls, shrinkA=0, shrinkB=0,
                        connectionstyle="arc3,rad=%s" % rad),
        zorder=3,
    )


def line(ax, p1, p2, color=GREY, lw=1.0, ls="-"):
    ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=color,
            lw=lw, ls=ls, zorder=1)


def chip(ax, x, y, label, face=GREY, edge=None, size=7.6,
         color=DARK, w=None, h=3.6):
    if w is None:
        w = min(38, max(9, len(str(label)) * 0.62 + 3))
    node(ax, x, y, w, h, label, face=face, edge=edge or face,
         size=size, text_color=color, lw=1.0, rounding=1.3)


def arrow_label(ax, x, y, label, color=NAVY, size=7.4):
    _text(ax, x, y, label, size=size, color=color, weight="bold",
          bbox=dict(facecolor=WHITE, edgecolor="none", pad=0.7))


def pad(data, n, defaults):
    return (list(data or []) + list(defaults))[:n]


def header(ax, item):
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 56)
    ax.axis("off")

    _text(ax, 3, 53.8, item["title"], size=17.2, color=NAVY,
          weight="bold", ha="left", va="top")
    category = textwrap.shorten(item.get("category", "").upper(),
                                width=62, placeholder="...")


    desc = " ".join(item.get("description", "").split())
    lines = textwrap.wrap(desc, width=100)
    if len(lines) > 2:
        lines = lines[:2]
        lines[1] = lines[1][:-1] + "..." if len(lines[1]) > 3 else lines[1]
    for i, text in enumerate(lines[:2]):
        _text(ax, 3, 50.2 - i * 2.6, text, size=9.3, color=MUTED,
              ha="left")

    line(ax, (3, 45.0), (97, 45.0), color=GREY, lw=1.2)
    _text(ax, 97, 2.0, "%s  |  %s / %03d" % (
        category, item.get("part", "core").upper(), item["id"]),
        size=7, color=FAINT, ha="right")


# ---------------------------------------------------------------------------
# 12 diagram templates.
# ---------------------------------------------------------------------------
def draw_pipeline(ax, data, item):
    d = pad(data, 6, ["Input", "Validate", "Process", "Store",
                      "Response", "cross-cutting"])
    xs = [10, 28, 46, 64, 82]
    y = 24
    for i, (x, label) in enumerate(zip(xs, d[:5])):
        last = i == 4
        node(ax, x, y, 15, 10, label,
             face=NAVY if last else (GREY if i % 2 else WHITE),
             edge=NAVY if last else BLUE,
             text_color=WHITE if last else DARK,
             size=8.6, weight="bold" if last else "normal")
        chip(ax, x, 32, str(i + 1), face=ORANGE, edge=ORANGE,
             color=WHITE, size=7.4, w=4.2, h=4.2)
        if i < 4:
            arrow(ax, (x + 7.8, y), (xs[i + 1] - 7.8, y))
    arrow(ax, (2, y), (2.5, y), color=BLUE, style="-|>")
    arrow(ax, (2.5, y), (xs[0] - 7.8, y), color=BLUE)
    arrow(ax, (xs[4] + 7.8, y), (98, y), color=BLUE)
    _text(ax, 4.5, 28.5, "IN", size=7, color=BLUE, weight="bold")
    _text(ax, 95.5, 28.5, "OUT", size=7, color=BLUE, weight="bold")

    node(ax, 50, 9, 76, 6.5, "CROSS-CUTTING: " + d[5].upper(),
         face=PALE_BLUE, edge=BLUE, size=8.2,
         text_color=NAVY, weight="bold")
    for x in (28, 46, 64):
        line(ax, (x, 18.5), (x, 12.4), color=BLUE, lw=1.0, ls="--")


def draw_cache(ax, data, item):
    d = pad(data, 5, ["App", "Cache", "Database", "expiry", "fill on miss"])
    node(ax, 11, 25, 16, 10, d[0], face=WHITE, edge=NAVY, size=9)
    node(ax, 48, 27, 26, 14, d[1], face=GREY, edge=ORANGE,
         size=10, weight="bold", text_color=NAVY)
    node(ax, 86, 25, 17, 11, d[2], face=WHITE, edge=NAVY, size=9)

    arrow(ax, (19, 28), (34, 28), color=NAVY)
    arrow_label(ax, 26.5, 30.5, "get(key)")
    arrow(ax, (35, 23), (20, 23), color=BLUE)
    arrow_label(ax, 27.5, 20.5, "HIT", color=BLUE)
    arrow(ax, (61, 28), (77, 26), color=ORANGE)
    arrow_label(ax, 69, 31, "MISS", color=ORANGE)
    arrow(ax, (77, 22), (61, 24), color=BLUE)
    arrow_label(ax, 69, 19.5, "load + fill", color=BLUE)

    chip(ax, 48, 10, d[3], face=PALE_ORANGE, edge=ORANGE,
         color=NAVY, size=8, w=26)
    _text(ax, 48, 41, d[4], size=8.5, color=MUTED, weight="bold")


def draw_queue(ax, data, item):
    d = pad(data, 5, ["Producer", "Queue", "Worker", "Sink", "ack"])
    slug = item.get("slug", "")
    node(ax, 10, 26, 16, 10, d[0], face=WHITE, edge=NAVY, size=9)
    node(ax, 39, 26, 22, 17, d[1], face=GREY, edge=ORANGE,
         size=9.5, weight="bold", text_color=NAVY)
    for j, yy in enumerate((30.5, 26, 21.5)):
        chip(ax, 39, yy, "msg %d" % (j + 1), face=WHITE,
             edge=BLUE, size=7, w=14, h=3.4)
    node(ax, 68, 32, 17, 9, d[2], face=WHITE, edge=BLUE, size=8.5)
    node(ax, 68, 17, 17, 9, "worker 2", face=WHITE, edge=BLUE, size=8.5)
    node(ax, 91, 25, 14, 11, d[3], face=NAVY, edge=NAVY,
         text_color=WHITE, size=8.5, weight="bold")

    arrow(ax, (18, 26), (27.5, 26))
    arrow(ax, (50.5, 29), (59, 31), color=BLUE)
    arrow(ax, (50.5, 23), (59, 18), color=BLUE)
    arrow(ax, (76.8, 32), (84, 27), color=BLUE)
    arrow(ax, (76.8, 17), (84, 23), color=BLUE)

    if "dlq" in slug or "dead-letter" in slug:
        node(ax, 39, 7, 20, 6.5, "DLQ", face=PALE_ORANGE,
             edge=ORANGE, size=9, weight="bold", text_color=NAVY)
        arrow(ax, (39, 17), (39, 10.5), color=ORANGE)
        arrow_label(ax, 50, 12.5, "failed", color=ORANGE)
    else:
        chip(ax, 50, 6.5, d[4], face=PALE_BLUE, edge=BLUE,
             color=NAVY, size=8, w=48)
    arrow_label(ax, 61, 24.5, "ack", color=BLUE)


def draw_dbgrid(ax, data, item):
    d = pad(data, 4, ["table", "index", "query", "note"])
    slug = item.get("slug", "")
    _text(ax, 41, 41.5, d[0], size=11, color=NAVY,
          weight="bold", ha="left")

    x0, y0, cw, rh = 18, 9, 12.5, 5
    headers = ["id", "key", "status", "value"]
    for c, head in enumerate(headers):
        ax.add_patch(Rectangle((x0 + c * cw, y0 + 5 * rh), cw, rh,
                               facecolor=NAVY, edgecolor=WHITE, lw=0.8))
        _text(ax, x0 + c * cw + cw / 2, y0 + 5.5 * rh, head,
              size=7.6, color=WHITE, weight="bold")
    for r in range(5):
        for c in range(4):
            hot = (r == 2)
            face = PALE_ORANGE if hot else (GREY if r % 2 == 0 else WHITE)
            if c == 1 and not hot:
                face = PALE_BLUE
            ax.add_patch(Rectangle((x0 + c * cw, y0 + (4 - r) * rh),
                                   cw, rh, facecolor=face,
                                   edgecolor=WHITE, lw=0.8))
            _text(ax, x0 + c * cw + cw / 2, y0 + (4.5 - r) * rh,
                  ["%03d" % (r + 10), "k%d" % (r + 1),
                   "on" if r % 2 == 0 else "off", "v%d" % (r + 1)][c],
                  size=7.4, color=DARK)

    node(ax, 9, 32, 15, 8, d[1], face=WHITE, edge=ORANGE,
         size=8.3, weight="bold", text_color=NAVY)
    arrow(ax, (16.5, 32), (x0 - 0.5, 31), color=ORANGE)
    arrow_label(ax, 26, 35.5, d[2], color=ORANGE, size=7)
    arrow(ax, (68.5, 21.5), (72, 21.5), color=ORANGE)

    if any(k in slug for k in ("shard", "partition", "consistent-hashing")):
        for i, label in enumerate((d[2], d[3], "node C")[:3]):
            yy = 31 - i * 8
            node(ax, 84, yy, 20, 6.5, label,
                 face=PALE_BLUE if i == 1 else WHITE,
                 edge=BLUE if i == 1 else GREY, size=8,
                 weight="bold" if i == 1 else "normal")
        arrow(ax, (72, 21.5), (73.5, 23), color=ORANGE)
        _text(ax, 84, 6.5, "route by key -> one shard", size=7.8,
              color=MUTED)
    else:
        node(ax, 84, 25, 27, 17, d[3], face=WHITE, edge=BLUE,
             size=8.3, text_color=NAVY)
        _text(ax, 84, 12, "index entry -> row pointer", size=7.8,
              color=MUTED)


def draw_compare(ax, data, item):
    d = pad(data, 6, ["Left", "Right", "left 1", "left 2",
                      "right 1", "right 2"])
    for x, edge, head, b1, b2, dark in (
        (25, BLUE, d[0], d[2], d[3], True),
        (75, ORANGE, d[1], d[4], d[5], False),
    ):
        ax.add_patch(FancyBboxPatch(
            (x - 21, 8), 42, 32,
            boxstyle="round,pad=0.02,rounding_size=1.2",
            facecolor=WHITE, edgecolor=edge, linewidth=1.5, zorder=1))
        node(ax, x, 36, 38, 6.8, head,
             face=NAVY if dark else ORANGE, edge=NAVY if dark else ORANGE,
             text_color=WHITE, size=9.5, weight="bold")
        for yy, txt in ((29, b1), (21, b2)):
            ax.add_patch(Circle((x - 15, yy), 0.9,
                                facecolor=ORANGE if dark else BLUE,
                                edgecolor="none", zorder=2))
            _text(ax, x + 1.5, yy, txt, size=8.6, color=DARK, ha="left")
        line(ax, (x - 16, 14), (x + 16, 14), color=GREY, lw=1)
        _text(ax, x, 11, "trade-off", size=7.5, color=MUTED)
    ax.add_patch(Circle((50, 24), 3.6, facecolor=WHITE,
                        edgecolor=NAVY, linewidth=1.6, zorder=5))
    _text(ax, 50, 24, "VS", size=8.5, color=NAVY, weight="bold", z=6)


def draw_cycle(ax, data, item):
    d = pad(data, 5, ["Start", "Next", "Wait", "Stop", "state machine"])
    positions = [(50, 38), (78, 24), (50, 10), (22, 24)]
    edges = [((60, 37), (69, 29)), ((69, 19), (60, 11)),
             ((40, 11), (31, 19)), ((31, 29), (40, 37))]
    for i, (p, q) in enumerate(edges):
        arrow(ax, p, q, color=ORANGE if i == 2 else BLUE,
              lw=1.8, rad=-0.12)
    for i, ((x, y), label) in enumerate(zip(positions, d[:4])):
        node(ax, x, y, 22, 8.5, label,
             face=GREY if i % 2 else WHITE, edge=NAVY if i == 0 else BLUE,
             size=8.7, weight="bold" if i == 0 else "normal")
    node(ax, 50, 24, 26, 8.5, d[4], face=PALE_ORANGE, edge=ORANGE,
         size=8.5, text_color=NAVY, weight="bold")
    _text(ax, 50, 43, "repeat until terminal state", size=7.5, color=MUTED)


def draw_timeline(ax, data, item):
    d = pad(data, 6, ["Lane A", "Lane B", "Lane C",
                      "event 1", "event 2", "event 3"])
    lanes = [33, 23, 13]
    for yy, label in zip(lanes, d[:3]):
        node(ax, 8, yy, 13, 7, label, face=GREY, edge=BLUE,
             size=7.8, text_color=NAVY)
        line(ax, (15, yy), (96, yy), color=GREY, lw=1.4)
        ax.add_patch(Circle((96, yy), 0.9, facecolor=BLUE,
                            edgecolor="none"))
    marks = [(36, lanes[0], d[3]), (60, lanes[1], d[4]),
             (83, lanes[2], d[5])]
    for i, (x, y, label) in enumerate(marks):
        line(ax, (x, 8), (x, 37), color=GREY, lw=0.9, ls="--")
        ax.add_patch(Circle((x, y), 2.1,
                            facecolor=NAVY if i == 0 else ORANGE,
                            edgecolor=WHITE, linewidth=1.2, zorder=4))
        _text(ax, x, 40.5, label, size=8, color=NAVY, weight="bold",
              bbox=dict(facecolor=WHITE, edgecolor="none", pad=0.5))
    arrow(ax, (15, 5), (96, 5), color=BLUE, lw=1.2)
    _text(ax, 55.5, 2.5, "time ->", size=7.5, color=BLUE)


def draw_locks(ax, data, item):
    d = pad(data, 4, ["Thread A", "Thread B", "Lock", "wait"])
    node(ax, 50, 25, 21, 12, d[2], face=PALE_ORANGE, edge=ORANGE,
         size=10, weight="bold", text_color=NAVY)
    node(ax, 14, 33, 21, 9, d[0], face=WHITE, edge=NAVY, size=8.8)
    node(ax, 86, 33, 21, 9, d[1], face=WHITE, edge=NAVY, size=8.8)
    arrow(ax, (24.5, 32), (39, 28), color=BLUE)
    arrow(ax, (75.5, 32), (61, 28), color=ORANGE)
    arrow_label(ax, 31, 32.5, "acquire", color=BLUE)
    arrow_label(ax, 69, 32.5, "request", color=ORANGE)

    node(ax, 14, 12, 21, 8, "HOLD", face=GREY, edge=BLUE,
         size=8.5, text_color=NAVY, weight="bold")
    node(ax, 86, 12, 21, 8, "BLOCKED", face=PALE_ORANGE, edge=ORANGE,
         size=8.5, text_color=NAVY, weight="bold")
    arrow(ax, (39.5, 21), (24, 16), color=BLUE, ls="--")
    arrow(ax, (61, 21), (76, 16), color=ORANGE, ls="--")
    _text(ax, 50, 8, d[3], size=8.2, color=MUTED, weight="bold")


def draw_bucket(ax, data, item):
    d = pad(data, 5, ["Requests", "Bucket", "Allow", "Reject", "refill"])
    bucket = Polygon([(32, 33), (64, 33), (59, 12), (37, 12)],
                     closed=True, facecolor=GREY, edgecolor=NAVY,
                     linewidth=1.8, zorder=2)
    ax.add_patch(bucket)
    for i, (x, y) in enumerate(((42, 17), (49, 17), (56, 17),
                                (45.5, 23), (52.5, 23), (49, 28))):
        ax.add_patch(Circle((x, y), 1.8,
                            facecolor=ORANGE if i % 2 == 0 else BLUE,
                            edgecolor=WHITE, linewidth=0.7, zorder=3))
    _text(ax, 48, 35.5, d[1], size=9.2, color=NAVY, weight="bold")

    node(ax, 8, 24, 13, 9, d[0], face=WHITE, edge=NAVY, size=8.3)
    arrow(ax, (14.5, 24), (31.5, 24))
    arrow(ax, (64.5, 27), (78, 31), color=BLUE)
    arrow(ax, (64, 19), (78, 16), color=ORANGE)
    node(ax, 88, 32, 18, 8.5, d[2], face=GREY, edge=BLUE,
         size=8.5, text_color=NAVY, weight="bold")
    node(ax, 88, 16, 18, 8.5, d[3], face=PALE_ORANGE, edge=ORANGE,
         size=8.5, text_color=NAVY, weight="bold")
    arrow(ax, (48, 42), (48, 36), color=ORANGE)
    _text(ax, 48, 41, d[4], size=8, color=ORANGE, weight="bold")
    _text(ax, 48, 7, "steady refill / bounded burst", size=7.8,
          color=MUTED)


def draw_stack(ax, data, item):
    d = pad(data, 6, ["L1", "L2", "L3", "L4", "L5", "note"])
    for i, label in enumerate(d[:5]):
        y = 37 - i * 6.5
        dark = i in (0, 2, 4)
        node(ax, 43, y, 68, 5.4, label,
             face=NAVY if dark else GREY,
             edge=NAVY if dark else BLUE,
             text_color=WHITE if dark else NAVY,
             size=9, weight="bold" if dark else "normal")
    arrow(ax, (84, 10), (84, 37), color=ORANGE, lw=1.6)
    _text(ax, 85.5, 24, "flow", size=7.8, color=ORANGE,
          weight="bold", rotation=90)
    _text(ax, 43, 5.5, d[5], size=8.3, color=MUTED, weight="bold")


def draw_topology(ax, data, item):
    d = pad(data, 5, ["Clients", "Edge", "Service A", "Service B", "note"])
    node(ax, 10, 25, 16, 11, d[0], face=WHITE, edge=NAVY, size=9)
    node(ax, 42, 25, 21, 15, d[1], face=GREY, edge=ORANGE,
         size=9.8, weight="bold", text_color=NAVY)
    node(ax, 75, 32, 22, 9, d[2], face=WHITE, edge=BLUE, size=8.8)
    node(ax, 75, 17, 22, 9, d[3], face=WHITE, edge=BLUE, size=8.8)
    arrow(ax, (18, 25), (31, 25), color=NAVY)
    arrow(ax, (52.5, 28), (63.5, 31), color=BLUE)
    arrow(ax, (52.5, 22), (63.5, 18), color=BLUE)
    arrow(ax, (86, 32), (94, 27), color=BLUE, style="-|>")
    arrow(ax, (86, 17), (94, 23), color=BLUE, style="-|>")
    node(ax, 94, 25, 9, 14, "data", face=PALE_BLUE, edge=BLUE,
         size=7.8, text_color=NAVY, weight="bold")
    chip(ax, 42, 7.5, "health + routing", face=PALE_ORANGE,
         edge=ORANGE, color=NAVY, size=7.8, w=26)
    line(ax, (42, 15), (42, 11), color=ORANGE, lw=1, ls="--")
    _text(ax, 50, 41, d[4], size=8.4, color=MUTED, weight="bold")


def draw_bars(ax, data, item):
    d = pad(data, 4, ["Before", "After", "high", "low"])
    line(ax, (24, 8), (24, 37), color=GREY, lw=1)
    for i, (label, length, value, color) in enumerate((
        (d[0], 62, d[2], ORANGE),
        (d[1], 24, d[3], BLUE),
    )):
        y = 29 - i * 14
        ax.add_patch(Rectangle((24, y - 3.2), length, 6.4,
                               facecolor=color, edgecolor="none", zorder=2))
        _text(ax, 22, y, label, size=9, color=DARK,
              weight="bold", ha="right")
        _text(ax, 24 + length + 3, y, value, size=9,
              color=color, weight="bold", ha="left")
    line(ax, (58, 7), (58, 36), color=NAVY, lw=1.2, ls="--")
    _text(ax, 58, 38, "target", size=7.6, color=NAVY, weight="bold")
    _text(ax, 62, 5, "lower is better", size=7.8, color=MUTED)


TEMPLATES = {
    "pipeline": draw_pipeline,
    "cache": draw_cache,
    "queue": draw_queue,
    "dbgrid": draw_dbgrid,
    "compare": draw_compare,
    "cycle": draw_cycle,
    "timeline": draw_timeline,
    "locks": draw_locks,
    "bucket": draw_bucket,
    "stack": draw_stack,
    "topology": draw_topology,
    "bars": draw_bars,
}


# ---------------------------------------------------------------------------
# Per-concept short labels, consumed by the selected template.
# ---------------------------------------------------------------------------
DATA = {
    "pagination": ["Client", "Parse cursor", "Query LIMIT N", "Next cursor", "Response", "offset / keyset"],
    "idempotency": ["Client", "Gateway", "Handler", "Store", "retry key", "dedupe result", "same result"],
    "rate-limiting": ["Requests", "Token bucket", "Allow", "Reject 429", "refill: steady rate"],
    "input-validation-sanitization": ["Request", "Schema check", "Sanitize", "Handler", "Clean response", "types + formats"],
    "middleware": ["Request", "Logging", "Auth", "Parse", "Handler", "hooks around handler"],
    "api-versioning": ["Client /v1", "Route v1", "Client /v2", "Route v2", "stable contracts", "header or URL"],
    "http-status-codes-methods": ["Status codes", "HTTP methods", "2xx / 4xx / 5xx", "GET / HEAD safe", "retry vs client error", "POST / PUT change state"],
    "webhooks": ["Event occurs", "Producer", "POST payload", "Verify signature", "Consumer", "at-least-once"],
    "indexing": ["users", "B-tree index", "WHERE id = 42", "index -> row pointer", "log lookups"],
    "transactions-acid": ["Atomicity", "Consistency", "Isolation", "Durability", "BEGIN -> COMMIT / ROLLBACK"],
    "n-1-query-problem": ["N+1 queries", "1 joined query", "100+ round trips", "1 round trip", "latency per request"],
    "connection-pooling": ["App instances", "Pool of 20", "DB server", "reused sockets", "cap open connections"],
    "normalization-vs-denormalization": ["Normalized", "Denormalized", "less duplication", "more joins", "some duplication", "fewer joins"],
    "database-migrations": ["dev", "staging", "migrate up", "prod", "backward compatible", "rollback plan"],
    "soft-deletes": ["orders", "deleted_at IS NULL", "active rows", "hidden rows", "filtered reads"],
    "caching-ttl-time-to-live": ["Read", "Cache (TTL)", "Database", "expired key", "refresh on expiry"],
    "message-queues-background-jobs": ["API", "Job queue", "Worker A", "Worker B", "ack after processing"],
    "websockets": ["Browser", "Upgrade request", "WS connection", "Server events", "persistent socket"],
    "concurrency-locking": ["Thread A", "Thread B", "Shared lock", "wait / release", "mutual exclusion"],
    "serialization-deserialization": ["JSON payload", "Binary payload", "larger text", "compact bytes", "wire size"],
    "authentication-authn": ["Credentials", "Verify identity", "Token / session", "Identity established", "who are you?"],
    "authorization-authz": ["Identity", "Check policy", "Roles / scopes", "Allow / deny", "what can you do?"],
    "cors-cross-origin-resource-sharing": ["Browser origin", "Preflight OPTIONS", "Allow-Origin", "Actual request", "same-origin policy"],
    "hashing-vs-encryption": ["Hashing", "Encryption", "one-way", "reversible", "verify passwords", "protect data at rest"],
    "load-balancing": ["Clients", "Load balancer", "App A", "App B", "health-aware routing"],
    "reverse-proxy": ["Internet", "Reverse proxy", "App servers", "Static assets", "hide internals"],
    "retries-with-exponential-backoff": ["Call", "Failure", "Wait 2^n", "Retry", "give up after N"],
    "circuit-breakers": ["Closed", "Open", "Half-open", "Success / fail", "stop hammering"],
    "object-blob-storage": ["buckets", "object key", "metadata index", "blob payload", "immutable objects"],
    "observability-logs-metrics-traces": ["Request", "Logs", "Metrics", "Traces", "one span", "dashboards"],
    "database-sharding-partitioning": ["users", "shard key = user_id", "shard 0", "shard 1", "route by key"],
    "read-replicas": ["Writes", "Primary", "Replica A", "Replica B", "reads fan out"],
    "cap-theorem": ["Consistency", "Availability", "Partition tolerance", "choose 2 of 3", "network split"],
    "eventual-consistency": ["Write", "Replica lag", "Stale read", "Converged", "read-your-writes?"],
    "full-text-search-search-engines": ["documents", "inverted index", "term -> doc ids", "ranked results", "tokenize + rank"],
    "change-data-capture-cdc": ["DB transaction", "WAL / binlog", "Change stream", "Downstream", "row-level changes"],
    "materialized-views": ["base tables", "refresh job", "precomputed table", "fast reads", "stale until refresh"],
    "deadlocks": ["Txn A holds R1", "Txn B holds R2", "wants R2", "wants R1", "detect + abort"],
    "graphql": ["Query", "Schema", "Resolvers", "Data sources", "shaped response", "one endpoint"],
    "grpc-protocol-buffers": ["Client stub", "HTTP/2", "Server stub", "Proto schema", "binary + streaming"],
    "server-sent-events-sse": ["Browser", "EventSource", "SSE stream", "Server", "one-way updates"],
    "content-negotiation": ["Client Accept", "JSON response", "Server types", "XML response", "same resource", "different repr"],
    "compression-gzip-brotli": ["Uncompressed", "Compressed", "500 KB", "120 KB", "smaller payload"],
    "api-gateway": ["Clients", "API gateway", "Auth", "Services", "single entry point"],
    "pub-sub-publish-subscribe": ["Publisher", "Topic", "Sub A", "Sub B", "fan-out delivery"],
    "dead-letter-queues-dlq": ["Consumer", "Main queue", "Retry", "DLQ", "poison message"],
    "distributed-tracing-correlation-ids": ["Service A", "Service B", "Service C", "trace id", "span tree", "propagate id"],
    "event-sourcing": ["Command", "Event store", "Replay", "Read model", "append-only log"],
    "cqrs-command-query-responsibility-segregation": ["Command side", "Query side", "write model", "read model", "separate stores", "eventual sync"],
    "saga-pattern": ["Step 1", "Step 2", "Failure", "Compensate", "rollback via events"],
    "secrets-management": ["Secret store", "Access policy", "Fetch at runtime", "App config", "no hardcoding"],
    "csrf-cross-site-request-forgery-protection": ["Browser", "State-changing POST", "CSRF token", "Validate origin", "reject forged"],
    "sql-nosql-injection-prevention": ["Unsafe SQL", "Parameterized", "string concat", "bound params", "NoSQL operators", "allowlist keys"],
    "mutual-tls-mtls": ["Client cert", "Verify CA", "Server cert", "Encrypted channel", "both sides authenticated"],
    "audit-logging": ["Action", "Actor", "Timestamp", "Append log", "tamper-evident"],
    "horizontal-vs-vertical-scaling": ["Horizontal", "Vertical", "more machines", "bigger machine", "cheap commodity", "single point"],
    "stateless-vs-stateful-architecture": ["Stateless", "Stateful", "no local session", "sticky session", "easy scale", "shared state"],
    "health-checks-liveness-readiness": ["Liveness", "Readiness", "Startup", "Probe results", "restart / remove"],
    "graceful-shutdown": ["Stop accepting", "Drain requests", "Finish jobs", "Exit", "zero dropped work"],
    "feature-flags-toggles": ["Deploy dark", "Flag off", "Flip on", "Measure", "instant rollback"],
    "composite-covering-indexes": ["orders", "(user_id, status)", "covering columns", "index-only lookup", "no table fetch"],
    "query-execution-plans-explain-analyze": ["Seq scan", "Index scan", "1.2 s", "8 ms", "EXPLAIN ANALYZE"],
    "cursor-based-keyset-pagination": ["Last key", "WHERE key > k", "LIMIT N", "Next cursor", "stable pages", "no offset drift"],
    "eager-loading-vs-lazy-loading": ["Eager loading", "Lazy loading", "one joined query", "many small queries", "prefetch relations", "on-demand fetch"],
    "selective-column-fetching-select-specific-fields": ["SELECT *", "SELECT 3 cols", "2.4 MB", "180 KB", "less I/O"],
    "batch-inserts-bulk-updates": ["Rows", "Batch buffer", "Single INSERT", "Database", "1 round trip"],
    "partial-filtered-indexes": ["events", "WHERE active", "small index", "matching rows", "lower write cost"],
    "query-result-caching": ["Query key", "Result cache", "Database", "hit / miss", "invalidate on write"],
    "index-only-scans": ["index entries", "covering index", "fetch from index", "skip heap", "fewer disk reads"],
    "database-partition-pruning": ["events by month", "Jan partition", "Feb partition", "scan only Jan", "date filter"],
    "avoiding-select-count-on-huge-tables": ["COUNT(*)", "Cached estimate", "full scan", "metadata count", "approximate fast"],
    "denormalization-for-read-heavy-paths": ["Normalized read", "Denormalized read", "3 joins", "0 joins", "extra storage", "fast reads"],
    "cache-aside-lazy-loading-cache": ["App", "Cache miss", "Load DB", "Fill cache", "serve from cache"],
    "write-through-write-behind-caching": ["Write", "Cache + DB", "Ack client", "Async flush", "durability vs speed"],
    "cache-stampede-prevention-request-coalescing-singlef": ["Many misses", "Singleflight", "One loader", "Shared result", "lock + TTL jitter"],
    "cache-eviction-policies-lru-lfu-arc": ["Cache full", "LRU / LFU", "Evict victim", "New entry", "hit ratio focus"],
    "multi-tier-caching-l1-local-l2-distributed": ["App", "L1 local", "L2 Redis", "Database", "near -> far"],
    "negative-caching-caching-empty-results": ["Missing key", "Null result", "Short TTL", "Avoid DB hit", "cache empty"],
    "cache-warming-pre-population": ["Deploy", "Warm list", "Preload cache", "Serve traffic", "no cold start"],
    "bloom-filters": ["Lookup key", "Bloom filter", "definitely no", "maybe yes", "1% false positive"],
    "cdn-edge-caching-cache-control-headers": ["Users", "Edge PoP", "Origin", "Cache-Control", "near the user"],
    "stale-while-revalidate-swr": ["Stale cache", "Serve instantly", "Async revalidate", "Fresh cache", "smooth spikes"],
    "http-2-http-3-multiplexing": ["Client", "Single connection", "Stream 1..N", "Server", "no head-of-line"],
    "keep-alive-persistent-connections": ["Client", "TCP connection", "Request 1", "Request 2", "reuse socket"],
    "response-compression-brotli-gzip": ["Plain JSON", "Brotli", "120 KB", "28 KB", "CPU vs bytes"],
    "binary-serialization-protobuf-messagepack-avro": ["JSON", "Protobuf", "large payload", "compact payload", "schema-driven"],
    "conditional-requests-etags-last-modified": ["Request", "If-None-Match", "Compare ETag", "304 Not Modified", "tiny response", "short labels"],
    "field-filtering-sparse-fieldsets": ["All fields", "Sparse fields", "40 fields", "5 fields", "smaller JSON"],
    "request-coalescing-dataloader-pattern": ["N resolvers", "Batch loader", "One query", "Sources", "dedupe keys"],
    "response-streaming-chunked-transfer": ["Request", "Chunk 1", "Chunk 2", "Chunk N", "first byte early"],
    "edge-termination-geo-routing": ["User", "Nearest edge", "TLS terminate", "Origin region", "low RTT"],
    "non-blocking-i-o-event-loops": ["Event loop", "Task A", "Task B", "await / yield", "no blocking calls"],
    "worker-pools-thread-pool-tuning": ["Queue", "Pool of N", "Busy threads", "New work", "tune N"],
    "database-http-connection-pooling": ["App", "Pool", "DB / HTTP", "Reuse", "bounded sockets"],
    "asynchronous-parallel-execution-promise-all-gather": ["Request", "Fetch A", "Fetch B", "Gather", "total = max"],
    "zero-copy-i-o-sendfile-memory-mapped-files": ["User-space copy", "sendfile", "4 copies", "1 copy", "less CPU"],
    "object-pooling-memory-reuse": ["New objects", "Pool", "Borrow", "Return", "reuse memory"],
    "garbage-collection-gc-tuning": ["Minor GC", "Full GC", "2 ms pause", "120 ms pause", "heap sizing"],
    "lock-free-data-structures-atomic-operations": ["Thread A", "Thread B", "CAS atomic", "Retry on fail", "no mutex"],
    "read-write-locks-rwlock": ["Readers", "Shared read", "Writer", "Exclusive wait", "concurrent reads"],
    "background-job-offloading": ["Request", "Job queue", "Workers", "Ack fast", "respond early"],
    "message-batching-consumer-prefetching": ["Messages", "Batch of 50", "Prefetch window", "Consumer", "fewer round trips"],
    "debouncing-throttling-writes": ["Burst", "Debounce 200ms", "One write", "Throttle limit", "fewer writes"],
    "backpressure-handling": ["Producer", "Bounded queue", "Consumer", "Slow down", "drop / buffer"],
    "load-shedding-priority-queues": ["Requests", "Priority lanes", "Admit", "Shed 503", "protect core"],
    "pre-computation-materialized-views": ["Raw events", "Nightly job", "Summary table", "Dashboard", "precomputed"],
    "cqrs-read-model-optimization": ["Write DB", "Read DB", "normalized", "projections", "separate scaling"],
    "read-replicas-read-write-splitting": ["Writes", "Primary", "Reads", "Replicas", "route by intent"],
    "horizontal-sharding-consistent-hashing": ["Key hash", "Ring", "Node A", "Node B", "minimal remap"],
    "hot-key-hot-partition-mitigation": ["Hot key", "Shard + local cache", "Spread reads", "Avoid bottleneck", "replicate key"],
    "connection-multiplexers-pgbouncer-proxysql": ["Many clients", "PgBouncer", "Few DB conns", "Database", "pool reuse"],
    "write-ahead-log-wal-disk-i-o-tuning": ["Random writes", "WAL append", "fsync sequential", "Durable commit", "less I/O wait"],
    "cold-vs-hot-data-tiering-archiving": ["Hot tier", "Cold tier", "SSD / RAM", "Object store", "cost vs speed"],
    "time-series-columnar-storage": ["time_series", "column chunks", "time filter", "compressed scan", "fast aggregates"],
    "tail-latency-optimization-p95-p99-focus": ["Average", "P99", "50 ms", "420 ms", "focus on tail"],
    "hedged-requests-speculative-execution": ["Client", "Replica A slow", "Replica B fast", "First wins", "cut tail latency"],
    "cpu-memory-profiling-flamegraphs": ["Hot function", "Other calls", "78% CPU", "22% CPU", "flamegraph width"],
    "slow-query-logging-apm-tracing": ["Slow query", "Log", "APM span", "Fix index", "faster path"],
    "micro-batching-stream-aggregation": ["Events", "1s window", "Aggregate", "Store", "small batches"],
    "rate-limiting-token-bucket-shaping": ["Requests", "Token bucket", "Admit", "429 response", "refill rate"],
}

OVERRIDE = {
    "idempotency": "timeline",
    "http-status-codes-methods": "compare",
    "webhooks": "pipeline",
    "input-validation-sanitization": "pipeline",
    "api-versioning": "pipeline",
    "cors-cross-origin-resource-sharing": "stack",
    "transactions-acid": "stack",
    "read-replicas": "topology",
    "read-replicas-read-write-splitting": "topology",
    "connection-pooling": "topology",
    "database-http-connection-pooling": "topology",
    "connection-multiplexers-pgbouncer-proxysql": "topology",
    "graphql": "topology",
    "grpc-protocol-buffers": "topology",
    "api-gateway": "topology",
    "mutual-tls-mtls": "stack",
    "sql-nosql-injection-prevention": "compare",
    "audit-logging": "timeline",
    "cqrs-command-query-responsibility-segregation": "compare",
    "cqrs-read-model-optimization": "compare",
    "materialized-views": "dbgrid",
    "pre-computation-materialized-views": "dbgrid",
    "serialization-deserialization": "bars",
    "binary-serialization-protobuf-messagepack-avro": "bars",
    "field-filtering-sparse-fieldsets": "bars",
    "query-execution-plans-explain-analyze": "bars",
    "zero-copy-i-o-sendfile-memory-mapped-files": "bars",
    "garbage-collection-gc-tuning": "bars",
    "write-ahead-log-wal-disk-i-o-tuning": "bars",
    "slow-query-logging-apm-tracing": "timeline",
    "debouncing-throttling-writes": "timeline",
    "asynchronous-parallel-execution-promise-all-gather": "timeline",
    "object-pooling-memory-reuse": "locks",
    "cursor-based-keyset-pagination": "pipeline",
    "hedged-requests-speculative-execution": "topology",
}

RULES = [
    ("timeline", ("debounc",)),
    ("bucket", ("rate limit", "token bucket", "load shedd",
                "priority queue", "hot-key")),
    ("locks", ("deadlock", "rwlock", "lock-free", "atomic",
               "concurrency & locking", "event loop", "worker pool",
               "thread pool", "object pool")),
    ("cache", ("cach", "stale-while", "bloom filter", "negative",
               "warm", "eviction", "singleflight")),
    ("queue", ("queue", "worker", "batch", "backpressure", "pub/sub",
               "job", "coalesc", "dataloader", "offload",
               "stream aggregation")),
    ("cycle", ("retry", "backoff", "circuit", "saga", "cap theorem",
               "eventual consistency", "event sourcing")),
    ("compare", (" vs ", " vs. ", "normalization", "denormalization",
                 "eager loading", "stateless", "hashing vs",
                 "cold vs hot", "horizontal vs", "content negotiation")),
    ("bars", ("latency", "p95", "p99", "profil", "compression",
              "payload", "size", "select specific", "select count",
              "select *", "slow query", "garbage", "zero-copy",
              "binary serialization", "field filtering")),
    ("dbgrid", ("index", "shard", "partition", "replica", "query",
                "select", "transaction", "acid", "n+1", "schema",
                "column", "count", "view", "storage", "wal",
                "time-series", "columnar", "soft delet", "search",
                "filter")),
    ("topology", ("load balanc", "reverse proxy", "gateway", "cdn",
                  "edge", "geo", "websocket", "sse", "grpc", "graphql",
                  "multiplex", "keep-alive", "cors", "webhook", "tls",
                  "pool", "connection", "api", "http")),
    ("stack", ("security", "auth", "csrf", "secret", "encrypt",
               "injection", "validation", "architecture", "mtls",
               "audit")),
    ("timeline", ("tracing", "observability", "health check",
                  "graceful shutdown", "feature flag", "cdc",
                  "migration", "idempoten", "streaming", "shutdown")),
]

CATEGORY_DEFAULT = {
    "apis & request handling": "pipeline",
    "databases & data integrity": "dbgrid",
    "performance & asynchronous processing": "queue",
    "security & access control": "stack",
    "architecture & reliability": "topology",
    "advanced data & storage patterns": "dbgrid",
    "api design & communication protocols": "pipeline",
    "distributed systems & messaging": "queue",
    "security & infrastructure hardening": "stack",
    "deployment, scaling & reliability": "timeline",
    "database query & schema optimization": "dbgrid",
    "caching strategies & memory management": "cache",
    "network, payload & api optimization": "bars",
    "concurrency, threading & runtime efficiency": "locks",
    "asynchronous processing & workload shedding": "queue",
    "distributed scaling, storage & profiling": "bars",
}


def choose_template(item):
    slug = item.get("slug", "")
    if slug in OVERRIDE:
        return OVERRIDE[slug]
    key = ("%s %s %s" % (item["title"], item.get("category", ""),
                         slug)).lower()
    for name, words in RULES:
        if any(word in key for word in words):
            return name
    return CATEGORY_DEFAULT.get(item.get("category", "").lower(), "pipeline")


# ---------------------------------------------------------------------------
# Rendering and verification.
# ---------------------------------------------------------------------------
def render_concept(item):
    fig, ax = plt.subplots(figsize=(10, 5.6), dpi=140, facecolor=WHITE)
    header(ax, item)
    TEMPLATES[choose_template(item)](ax, DATA.get(item.get("slug"), []), item)
    fig.tight_layout(pad=0.25)
    return fig


def make_contact_sheet(items, part, out_path):
    cols = 6
    rows = math.ceil(len(items) / cols)
    fig_w, row_h = 19.0, 2.6
    fig_h = row_h * rows + 1.8
    fig = plt.figure(figsize=(fig_w, fig_h), dpi=110, facecolor=WHITE)
    fig.text(0.03, 0.978, "%s - %d concept visuals" % (part.upper(), len(items)),
             fontsize=18, color=NAVY, weight="bold", va="top")
    fig.text(0.03, 0.953, "concepts/manifest.json - one deterministic diagram per concept",
             fontsize=9, color=MUTED, va="top")

    left, right, gap_x, top = 0.03, 0.97, 0.012, 0.93
    cell_w = (right - left - (cols - 1) * gap_x) / cols
    cell_h = (top - 0.02) / rows
    img_h = min(cell_h - 0.023, cell_w * fig_w / 1.7857 / fig_h)
    img_w = min(cell_w, img_h * fig_h * 1.7857 / fig_w)

    for idx, item in enumerate(items):
        r, c = divmod(idx, cols)
        x0 = left + c * (cell_w + gap_x)
        y1 = top - r * cell_h
        ax = fig.add_axes([x0, y1 - img_h - 0.02, img_w, img_h])
        ax.imshow(plt.imread(ROOT / item["visual"]))
        ax.axis("off")
        caption = "%03d  %s" % (item["id"],
                                textwrap.shorten(item["title"], width=28,
                                                 placeholder="..."))
        fig.text(x0 + img_w / 2, y1 - img_h - 0.003, caption,
                 ha="center", va="top", fontsize=7.2, color=DARK)

    fig.savefig(out_path, dpi=110, facecolor=WHITE)
    plt.close(fig)


def main():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    VISUALS.mkdir(parents=True, exist_ok=True)
    generated = 0
    over_5kb = 0
    failures = []

    for part in ("core", "optimization"):
        items = manifest[part]
        for item in items:
            path = ROOT / item["visual"]
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                fig = render_concept(item)
                fig.savefig(path, dpi=140, format="png", facecolor=WHITE)
                plt.close(fig)
                generated += 1
                if path.stat().st_size > 5 * 1024:
                    over_5kb += 1
            except Exception as exc:  # keep going; report at the end
                failures.append((item["slug"], "%s: %s" % (
                    type(exc).__name__, exc)))
        items = [i for i in items if (ROOT / i["visual"]).exists()]
        out = VISUALS / ("contact-sheet-%s.png" % part)
        try:
            make_contact_sheet(items, part, out)
        except Exception as exc:
            failures.append(("contact-sheet-%s" % part,
                             "%s: %s" % (type(exc).__name__, exc)))

    print("Concept PNGs generated: %d" % generated)
    print("Concept PNGs over 5 KB: %d" % over_5kb)
    print("Contact sheet: %s" % (VISUALS / "contact-sheet-core.png"))
    print("Contact sheet: %s" % (VISUALS / "contact-sheet-optimization.png"))
    print("Failures: %d" % len(failures))
    for slug, error in failures:
        print("  FAILED %s - %s" % (slug, error))


if __name__ == "__main__":
    main()
