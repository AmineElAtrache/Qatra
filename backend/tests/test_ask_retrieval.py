import pytest

from app.services.ask.retrieval import retrieve
from app.services.explain import knowledge_dir


@pytest.mark.parametrize("query,section", [
    ("pluie utile", "Effective rain"), ("الأمطار الفعالة", "Effective rain"),
    ("كفاءة الري", "Irrigation efficiency"), ("vent et pulvérisation", "Spray rule"),
    ("ETc", "Formula"), ("rri7 rrach", "Spray rule"),
])
def test_relevance(query, section):
    hits = retrieve(knowledge_dir(), query)
    assert 1 <= len(hits) <= 3
    assert hits[0].section == section
    assert "local summary" in hits[0].source()["title"]
    assert not retrieve(knowledge_dir(), "prix des pommes")


def test_refresh(tmp_path):
    (tmp_path / "fao").mkdir()
    page = tmp_path / "fao/test.md"
    page.write_text("# Test\n## Formula\nETc ET0 Kc")
    assert retrieve(tmp_path, "ETc ET0 Kc formula")[0].id == "fao/test.md#formula"
    page.write_text("# Test\n## New\nOther content")
    assert not retrieve(tmp_path, "ETc")
