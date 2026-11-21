"""Build a small machine-readable map of Spreadwerk for people and agents.

Outputs docs/PROJECT_GRAPH.json (nodes + edges) and docs/PROJECT_GRAPH.md.
No third-party packages; run it after structural changes:

  python tools/project_graph.py
  python tools/project_graph.py --check
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
SKIP = {".git", ".venv", ".venv-ml", "__pycache__", "data", "node_modules",
        "dist", "build", ".freebuff", ".agents", ".pytest_cache", ".mypy_cache",
        ".ruff_cache"}
API = re.compile(r"""path\s*==\s*["'](/api/[^"']+)["']""")
ENDPOINT = re.compile(r"""["'](/api/[a-zA-Z0-9_./-]+)["']""")
DOC = re.compile(r"\[[^\]]+\]\(([^)#]+\.md)")


def modules():
    found = []
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP & set(path.relative_to(ROOT).parts):
            continue
        found.append(path)
    return found


def module_node(path, source):
    rel = path.relative_to(ROOT).as_posix()
    node = {"id": rel, "kind": "module", "lines": source.count("\n") + 1,
            "functions": [], "classes": [], "imports": []}
    try:
        tree = ast.parse(source)
    except SyntaxError:
        node["error"] = "syntax"
        return node
    for item in tree.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node["functions"].append(item.name)
        elif isinstance(item, ast.ClassDef):
            node["classes"].append(item.name)
        elif isinstance(item, ast.Import):
            node["imports"].extend(alias.name for alias in item.names)
        elif isinstance(item, ast.ImportFrom) and item.module:
            node["imports"].append(item.module)
    return node


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail when the committed graph is stale")
    args = parser.parse_args()
    nodes = []
    for path in modules():
        nodes.append(module_node(path, path.read_text(encoding="utf-8", errors="replace")))
    known = {node["id"][:-3] for node in nodes}
    edges = []
    for node in nodes:
        source = node["id"][:-3]
        for imported in node["imports"]:
            target = imported.lstrip(".")
            if target in known and target != source:
                edges.append({"from": source, "to": target, "kind": "import"})
    app_source = (ROOT / "app.py").read_text(encoding="utf-8")
    endpoints = sorted(set(API.findall(app_source) + ENDPOINT.findall(app_source)))
    tests = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_*.py"))
    docs = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "docs").glob("*.md"))
    links = {}
    for doc in docs:
        try:
            links[doc] = sorted({target for target in DOC.findall((ROOT / doc).read_text(encoding="utf-8"))
                                 if not target.startswith("#")})
        except OSError:
            links[doc] = []
    graph = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": ROOT.name,
        "stats": {"modules": len(nodes), "imports": len(edges), "endpoints": len(endpoints),
                  "tests": len(tests), "docs": len(docs)},
        "nodes": nodes,
        "edges": edges,
        "endpoints": endpoints,
        "tests": tests,
        "docs": docs,
        "doc_links": links,
    }
    output = ROOT / "docs" / "PROJECT_GRAPH.json"
    if args.check:
        try:
            previous = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SystemExit("Graph fehlt oder ist unlesbar; tools/project_graph.py ausführen.")
        if previous.get("stats", {}).get("modules") != graph["stats"]["modules"]:
            raise SystemExit("Graph veraltet: Modulzahl hat sich geändert.")
        return
    output.write_text(json.dumps(graph, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    lines = [
        "# Projektkarte (automatisch erzeugt)",
        "",
        f"Stand: {graph['generated_at']} · {graph['stats']['modules']} Module · "
        f"{graph['stats']['imports']} Import-Kanten · {graph['stats']['endpoints']} API-Pfade · "
        f"{graph['stats']['tests']} Testdateien.",
        "",
        "Die JSON-Datei ist die maschinenlesbare Quelle: `docs/PROJECT_GRAPH.json`.",
        "",
        "## Einstiegspunkte",
        "",
        "| Datei | Zeilen | Klassen | zentrale Funktionen |",
        "|---|---:|---|---|",
    ]
    for node in nodes:
        if node["id"].count("/") == 0 and node["id"] in {"app.py", "desktop.py", "strategy_lab.py", "autopilot.py",
                                                          "model_services.py", "swarm_lab.py", "news_feed.py"}:
            lines.append(f"| `{node['id']}` | {node['lines']} | {', '.join(node['classes'][:4]) or '–'} | "
                         f"{', '.join(node['functions'][:8]) or '–'} |")
    lines += ["", "## API-Pfade", "", ", ".join(f"`{item}`" for item in endpoints), "",
              "## Dokumente", ""]
    lines += [f"- `{doc}`" for doc in docs]
    (ROOT / "docs" / "PROJECT_GRAPH.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote docs/PROJECT_GRAPH.json and docs/PROJECT_GRAPH.md ({graph['stats']})")


if __name__ == "__main__":
    main()
