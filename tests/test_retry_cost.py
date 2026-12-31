"""What every attempt cost stays counted, so retries cannot get past the daily budget. The AI is mocked."""
import pytest

from summary_hub import books, costs, courses, library, pipeline
from summary_hub.ai import AIClient
from test_p2 import settings
from test_p4 import PARA, book_ai

CALL = 0.00015          # the mock answers with 100 + 100 tokens of deepseek-flash: one writer call


def lesson(s, cat, tmp_path):
    folder = tmp_path / "Mini Course"
    folder.mkdir()
    (folder / "1 One.md").write_text("# Lesson one\nOpen it first.", encoding="utf-8")
    courses.add_course(cat, folder)


def chapter(s, cat, tmp_path):
    book = tmp_path / "Shop.md"
    book.write_text(f"# Measuring\n\n{PARA}\n", encoding="utf-8")
    books.add_book(s, cat, book)


def break_writes(monkeypatch, times: int):
    """Fail after the AI was paid: writing the note times out this many times, then works."""
    real, left = library.write_unique, [times]

    def write(path, text):
        if left[0] > 0:
            left[0] -= 1
            raise RuntimeError("share timed out")
        return real(path, text)

    monkeypatch.setattr(library, "write_unique", write)


def attempt(s, cat, tmp_path):
    row = cat.claim()
    out = pipeline.run_item(s, AIClient(s, transport=book_ai([])), cat, row)
    cat.update(row["id"], next_try=None)          # do not wait for the retry time
    return row["id"], out.status


@pytest.mark.parametrize("add", [lesson, chapter])
def test_success_after_a_retry_keeps_the_cost_of_the_failed_attempt(tmp_path, monkeypatch, add):
    s = settings(tmp_path)
    cat = library.Catalog(s.catalog_path)
    add(s, cat, tmp_path)
    break_writes(monkeypatch, 1)
    item, status = attempt(s, cat, tmp_path)
    assert status == "retry" and cat.get(item)["cost_usd"] == pytest.approx(CALL)
    assert attempt(s, cat, tmp_path) == (item, "done")
    assert cat.get(item)["cost_usd"] == pytest.approx(2 * CALL)
    assert cat.spent_today() == pytest.approx(2 * CALL)
    assert costs.report(cat)["total"] == pytest.approx(2 * CALL)


def test_every_failed_attempt_is_counted(tmp_path, monkeypatch):
    s = settings(tmp_path)
    cat = library.Catalog(s.catalog_path)
    lesson(s, cat, tmp_path)
    break_writes(monkeypatch, 99)
    states = [attempt(s, cat, tmp_path)[1] for _ in range(library.MAX_ATTEMPTS)]
    assert states == ["retry", "retry", "failed"]
    assert cat.spent_today() == pytest.approx(3 * CALL)


def test_error_after_the_note_is_saved_does_not_count_the_cost_twice(tmp_path, monkeypatch):
    s = settings(tmp_path)
    cat = library.Catalog(s.catalog_path)
    lesson(s, cat, tmp_path)

    def broken(*a, **k):
        raise OSError("disk went away")

    monkeypatch.setattr(pipeline.shutil, "rmtree", broken)
    item, _ = attempt(s, cat, tmp_path)
    assert cat.get(item)["cost_usd"] == pytest.approx(CALL)


def test_retry_of_an_item_that_failed_on_an_earlier_day_counts_today(tmp_path, monkeypatch):
    s = settings(tmp_path)
    cat = library.Catalog(s.catalog_path)
    lesson(s, cat, tmp_path)
    item = cat.rows()[0]["id"]
    cat.update(item, status="failed", finished="2026-01-02T03:00:00+00:00")
    assert cat.retry_item(item)
    break_writes(monkeypatch, 1)
    assert attempt(s, cat, tmp_path) == (item, "retry")
    assert cat.spent_today() == pytest.approx(CALL)
