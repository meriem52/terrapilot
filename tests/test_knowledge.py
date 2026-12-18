import pytest

from terrapilot.config import Settings
from terrapilot.knowledge import KnowledgeBase


@pytest.fixture(scope="module")
def kb() -> KnowledgeBase:
    s = Settings()
    return KnowledgeBase.from_dirs(s.modules_dir, s.rules_dir)


@pytest.mark.parametrize(
    "query, expected",
    [
        ("a private encrypted bucket for invoices", "storage_bucket"),
        ("je veux un bucket chiffré", "storage_bucket"),
        ("a VM with a public IP for my API", "compute_instance"),
        ("un serveur pour mon application", "compute_instance"),
        ("an isolated network with two subnets", "network"),
    ],
)
def test_search_finds_the_right_module(kb, query, expected):
    hits = kb.search(query, k=3, source_prefix="module:")
    assert hits and hits[0].chunk.title == expected


def test_rules_are_loaded(kb):
    rules = kb.all_rules()
    assert "cost_center" in rules and "eu-west-3" in rules
