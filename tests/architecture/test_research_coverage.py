"""Keep research decisions linked to delivery evidence or explicit follow-up."""

import re
from pathlib import Path


def test_research_has_delivery_status_and_follow_up():
    root = Path(__file__).resolve().parents[2] / "docs" / "research"
    index = (root / "README.md").read_text()
    rows = [line for line in index.splitlines() if line.startswith("| [")]
    topics = set()
    questions = []
    for row in rows:
        topic, status, scope, evidence, follow_up = (
            cell.strip() for cell in row.strip("|").split("|")
        )
        match = re.fullmatch(r"\[.+\]\((.+\.md)\)", topic)
        assert match, topic
        name = match[1]
        assert name not in topics
        topics.add(name)
        assert status in {"部分落地", "已落地", "待实施", "按需启用"}
        assert follow_up and scope
        questions.extend(int(q) for q in scope.split(","))
        links = re.findall(r"\]\(([^)#]+)", evidence)
        assert links and all((root / link).is_file() for link in links), evidence
        if status != "待实施":
            assert any(link.startswith("../../src/rag/") for link in links)
            assert any(link.startswith("../../tests/") for link in links)
    assert topics == {
        p.relative_to(root).as_posix()
        for p in root.rglob("*.md")
        if p != root / "README.md"
    }
    assert set(questions) == set(range(1, 34))
