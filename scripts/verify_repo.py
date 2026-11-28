"""Verify docs, snippets, visuals, and README links against the manifest."""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "concepts" / "manifest.json"
README = ROOT / "README.md"


def doc_for(part, cid):
    if part == "core":
        return ROOT / "docs" / ("core-01-30.md" if cid <= 30 else "core-31-60.md")
    return ROOT / "docs" / ("optimization-01-30.md" if cid <= 30 else "optimization-31-60.md")


def main():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    items = data["core"] + data["optimization"]
    readme = README.read_text(encoding="utf-8")
    errors = []
    cache = {}

    for item in items:
        path = doc_for(item["part"], item["id"])
        if path not in cache:
            cache[path] = path.read_text(encoding="utf-8") if path.exists() else ""
        text = cache[path]
        heading = f"## {item['id']}. {item['title']}"
        if heading not in text:
            errors.append(f"missing heading: {path.name} :: {heading}")
        else:
            start = text.index(heading)
            nxt = text.find("\n## ", start + 1)
            section = text[start: nxt if nxt != -1 else len(text)]
            expected = (
                f"**Part:** {item['part'].capitalize()} · **Category:** {item['category']}",
                item["description"],
                "### Why it matters", "### How it works", "### Trade-offs and pitfalls",
                "### Python", "### TypeScript", "### Visual",
                f"![{item['title']}](../{item['visual']})",
            )
            for marker in expected:
                if marker not in section:
                    errors.append(f"{path.name} #{item['id']} missing {marker}")
            py = re.findall(r"```python\n(.*?)\n```", section, re.S)
            ts = re.findall(r"```typescript\n(.*?)\n```", section, re.S)
            if len(py) != 1 or len(ts) != 1:
                errors.append(f"{path.name} #{item['id']} snippet count Python={len(py)} TS={len(ts)}")
            for lang, blocks in (("Python", py), ("TypeScript", ts)):
                for block in blocks:
                    count = len(block.splitlines())
                    if not 12 <= count <= 50:
                        errors.append(f"{path.name} #{item['id']} {lang} snippet is {count} lines")
                    if lang == "Python":
                        try:
                            ast.parse(block)
                        except SyntaxError as exc:
                            errors.append(f"{path.name} #{item['id']} Python syntax error: {exc.msg} (line {exc.lineno})")
        img = ROOT / item["visual"]
        if not img.exists():
            errors.append(f"missing image: {item['visual']}")
        elif img.stat().st_size < 5120:
            errors.append(f"tiny image: {item['visual']} ({img.stat().st_size} bytes)")
        if item["visual"] not in readme:
            errors.append(f"README missing visual link: {item['visual']}")
        doc_rel = doc_for(item["part"], item["id"]).relative_to(ROOT).as_posix()
        anchor = re.sub(r"[^a-z0-9]+", "-", (str(item["id"]) + ". " + item["title"]).lower()).strip("-")
        if f"({doc_rel}#{anchor})" not in readme:
            errors.append(f"README missing snippet link: {doc_rel}#{anchor}")

    for path, text in cache.items():
        if text.count("```") % 2:
            errors.append(f"unbalanced code fences in {path.name}")

    for name in ("contact-sheet-core.png", "contact-sheet-optimization.png"):
        p = ROOT / "assets" / "visuals" / name
        if not p.exists():
            errors.append(f"missing contact sheet: {name}")

    print(f"Checked {len(items)} concepts across {len(cache)} doc files.")
    if errors:
        print(f"FAILED with {len(errors)} issue(s):")
        for e in errors[:40]:
            print(" -", e)
        if len(errors) > 40:
            print(f" ... and {len(errors) - 40} more")
        raise SystemExit(1)
    print("OK: 120 headings, 240 code snippets, 120 visuals, 2 contact sheets, README links present.")


if __name__ == "__main__":
    main()
