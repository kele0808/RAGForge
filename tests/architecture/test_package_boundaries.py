"""Enforce package ownership without importing providers or opening a database."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/rag"

# Only composition layers may depend on workflows. Evaluation stays offline.
DEPENDENCIES = {
    "domain": set(),
    "config": set(),
    "providers": {"config"},
    "store": {"config", "domain"},
    "ingest": {"config", "domain", "providers", "store"},
    "retrieve": {"config", "domain", "providers", "store"},
    "generate": {"config", "domain", "providers"},
    "qa": {"config", "domain", "retrieve", "generate"},
    "graph": {"qa"},
    "api": {
        "config",
        "domain",
        "providers",
        "store",
        "ingest",
        "retrieve",
        "generate",
        "qa",
    },
    "eval": {
        "config",
        "domain",
        "providers",
        "store",
        "ingest",
        "retrieve",
        "generate",
    },
}


def test_roots_are_reserved_for_entry_points():
    assert {p.name for p in PACKAGE.glob("*.py")} == {"__init__.py", "main.py"}
    assert {p.name for p in (ROOT / "tests").glob("*.py")} == {"conftest.py"}
    entry = ast.parse((PACKAGE / "main.py").read_text())
    assert not any(
        isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        for node in ast.walk(entry)
    )


def test_package_dependencies():
    violations = []
    for file in PACKAGE.glob("*/**/*.py"):
        relative = file.relative_to(PACKAGE)
        layer = relative.parts[0]
        allowed = DEPENDENCIES.get(layer, set()) | {layer}
        if layer not in DEPENDENCIES:
            violations.append(f"unclassified package: {layer}")
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.ImportFrom):
                assert not node.level, f"use absolute imports: {relative}"
                modules = (
                    [node.module]
                    if node.module != "rag"
                    else [f"rag.{a.name}" for a in node.names]
                )
            elif isinstance(node, ast.Import):
                modules = [a.name for a in node.names]
            else:
                continue
            for module in modules:
                if module.startswith("rag.") and module.split(".")[1] not in allowed:
                    violations.append(f"{relative}:{node.lineno} -> {module}")
    assert not violations, "\n".join(violations)


def test_entry_points_remain_compatible():
    from rag.api.app import app
    from rag.graph import run_rag
    from rag.main import app as legacy_app
    from rag.qa import ask
    from rag.qa import run_rag as workflow

    assert app is legacy_app
    assert workflow is run_rag
    assert callable(ask)


def test_python_module_names_and_docstrings():
    import re

    for path in PACKAGE.rglob("*.py"):
        assert re.fullmatch(r"[a-z][a-z0-9_]*|__init__", path.stem), path
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node) or ""
                assert not re.search(r"^\s*:(?:param \w+|return):\s*$", doc, re.M), path


def test_repository_document_links():
    import re

    for doc in [*ROOT.glob("README*.md"), *(ROOT / "docs").rglob("*.md")]:
        for target in re.findall(r"\]\(([^)#\s]+)", doc.read_text()):
            if "://" not in target:
                assert (doc.parent / target).exists(), f"{doc}: {target}"


def test_each_orm_entity_has_a_dedicated_module():
    for path in (PACKAGE / "store/models").glob("*.py"):
        definitions = [
            node.name
            for node in ast.parse(path.read_text()).body
            if isinstance(node, ast.ClassDef)
            and any(
                isinstance(base, ast.Name) and base.id == "Base" for base in node.bases
            )
        ]
        assert len(definitions) <= 1, (path, definitions)
