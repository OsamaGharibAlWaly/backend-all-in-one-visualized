"""Generate README.md from concepts/manifest.json."""
from collections import OrderedDict
from pathlib import Path
import json

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "concepts" / "manifest.json"
OUT = ROOT / "README.md"

def doc_path(part, cid):
    if part == "core":
        return "docs/core-01-30.md" if cid <= 30 else "docs/core-31-60.md"
    return "docs/optimization-01-30.md" if cid <= 30 else "docs/optimization-31-60.md"


def anchor(title):
    import re
    return "#" + re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def cell(text):
    return text.replace("|", "\\|").strip()


def short(text, limit=118):
    text = cell(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def group_table(items, part):
    groups = OrderedDict()
    for item in items:
        groups.setdefault(item["category"], []).append(item)
    blocks = []
    for category, rows in groups.items():
        lines = [f"### {category}", "", "| # | Concept | In one line | Code (Python + TypeScript) | Visual |",
                 "|---:|---|---|---|---|"]
        for item in rows:
            doc = doc_path(part, item["id"])
            code_link = f"[Snippets]({doc}{anchor(str(item['id']) + '. ' + item['title'])})"
            visual_link = f"[Diagram]({item['visual']})"
            lines.append(f"| {item['id']} | **{cell(item['title'])}** | {short(item['description'])} | {code_link} | {visual_link} |")
        lines.append("")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def main():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    core, opt = data["core"], data["optimization"]

    gallery_ids = [1, 2, 9, 16, 21, 25, 31, 40]
    gallery = []
    for item in core:
        if item["id"] in gallery_ids:
            gallery.append(f"- **{item['title']}** — ![{item['title']}]({item['visual']})")

    readme = f"""# Backend — All In One, Visualized

A single, structured reference for **120 backend concepts**: 60 core building blocks and 60 optimization
techniques. Every concept has a plain-language explanation, a focused matplotlib diagram, and a realistic
**Python + TypeScript** code pair.

> The concept list comes from [`GUIDE.md`](GUIDE.md). [`concepts/manifest.json`](concepts/manifest.json)
> is the machine-readable source of truth used to generate this README and every visual.

## At a glance

| | Core | Optimization | Total |
|---|---:|---:|---:|
| Concepts | 60 | 60 | **120** |
| Python snippets | 60 | 60 | **120** |
| TypeScript snippets | 60 | 60 | **120** |
| Matplotlib diagrams | 60 | 60 | **120** |

## Repository layout

```
backend-all-in-one-visualized/
├── README.md                  <- you are here (generated)
├── GUIDE.md                   <- original concept list
├── requirements.txt           <- matplotlib for visual regeneration
├── concepts/manifest.json     <- 120 concepts, one source of truth
├── docs/
│   ├── core-01-30.md
│   ├── core-31-60.md
│   ├── optimization-01-30.md
│   └── optimization-31-60.md  <- explanations + Python/TS snippets
├── assets/visuals/            <- 120 PNG diagrams + contact sheets
└── scripts/
    ├── build_manifest.py      <- GUIDE.md -> manifest.json
    ├── generate_visuals.py    <- manifest.json -> PNG diagrams
    └── build_readme.py        <- manifest.json -> README.md
```

## How to use this repo

1. **Learn by concept.** Pick a concept from the tables below and open its `Snippets` link.
2. **Read the diagram first.** The visual shows the moving parts and the direction of data flow.
3. **Then read the code.** Python uses FastAPI / SQLAlchemy / Redis / asyncio where natural; TypeScript uses
   Node.js, Express, and typed interfaces. Snippets are deliberately small and runnable-in-spirit, not
   copy-paste production systems.
4. **Regenerate everything** after editing `GUIDE.md` or the manifest:

```bash
pip install -r requirements.txt
python scripts/build_manifest.py
python scripts/generate_visuals.py
python scripts/build_readme.py
```

## Suggested learning path

| Stage | Read | Goal |
|---|---|---|
| 1 · HTTP foundations | Core 1–8 | Request/response correctness, validation, versioning, webhooks |
| 2 · Data & integrity | Core 9–15, 31–38 | Indexes, transactions, replication, consistency, CDC |
| 3 · Speed & async | Core 16–20, 41–50, Optimization 13–30 | Caching, queues, event loops, payload reduction |
| 4 · Security & reliability | Core 21–30, 51–60 | AuthN/AuthZ, CORS, retries, breakers, health checks |
| 5 · Scale & profiling | Optimization 1–12, 31–60 | Query plans, sharding, tail latency, profiling |

## Visual index

- [Core concepts contact sheet](assets/visuals/contact-sheet-core.png) — all 60 core diagrams at a glance.
- [Optimization contact sheet](assets/visuals/contact-sheet-optimization.png) — all 60 optimization diagrams at a glance.

### Sample visuals

{chr(10).join(gallery)}

## 1. Core backend concepts (1–60)

{group_table(core, 'core')}

## 2. Backend optimization concepts (1–60)

{group_table(opt, 'optimization')}

## Conventions

- **Python** snippets target Python 3.11+ and use type hints; framework imports are explicit.
- **TypeScript** snippets target `strict: true` and avoid `any` except where the runtime API forces it.
- Diagrams are generated, not hand-drawn: rerun `scripts/generate_visuals.py` to keep them consistent.
- Every concept keeps the same heading in its docs file, so anchors stay stable.

## Scope note

These are teaching examples. Real systems need secrets management, migrations, monitoring, load tests,
and security review. Use the snippets to understand mechanics, then adapt them to your stack.
"""
    OUT.write_text(readme, encoding="utf-8")
    print(f"Wrote {OUT} with {len(core) + len(opt)} concepts")
    print("Gallery files:", ", ".join(item["visual"] for item in core if item["id"] in gallery_ids))


if __name__ == "__main__":
    main()
