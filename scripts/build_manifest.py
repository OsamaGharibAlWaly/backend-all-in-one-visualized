"""Parse GUIDE.md into concepts/manifest.json (the single source of truth)."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "GUIDE.md"
OUT = ROOT / "concepts" / "manifest.json"

NUM = re.compile(r"^(\d+)\.\s+(.+)$")


def slugify(title):
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug[:52].rstrip("-")


def parse_block(lines, part):
    items = []
    category = ""
    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line or line.startswith("===="):
            continue
        m = NUM.match(line)
        if not m:
            continue
        num, title = int(m.group(1)), m.group(2).strip()
        nxt = ""
        for j in range(i + 1, len(lines)):
            if lines[j].strip():
                nxt = lines[j].strip()
                break
        if NUM.match(nxt):
            category = title
            continue
        description = nxt
        prefix = "core" if part == "core" else "opt"
        items.append({
            "id": num,
            "part": part,
            "category": category,
            "title": title,
            "description": description,
            "slug": slugify(title),
            "visual": f"assets/visuals/{prefix}-{num:03d}-{slugify(title)}.png",
        })
    return items


def main():
    text = GUIDE.read_text(encoding="utf-8")
    core_text = text.split("====", 1)[0]
    opt_text = text.split("60 Core Backend Optimization Concepts", 1)[1]
    core = parse_block(core_text.splitlines(), "core")
    opt = parse_block(opt_text.splitlines(), "optimization")
    assert len(core) == 60, f"expected 60 core concepts, got {len(core)}"
    assert len(opt) == 60, f"expected 60 optimization concepts, got {len(opt)}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"core": core, "optimization": opt}, indent=2), encoding="utf-8")
    print(f"Wrote {OUT}: {len(core)} core + {len(opt)} optimization = 120 concepts")


if __name__ == "__main__":
    main()
