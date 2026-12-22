"""Passage selection rules without a database."""

from uuid import UUID

from app.retrieval import Passage, merge_passages


def passage(n, similarity, text="x"):
    return Passage(UUID(int=n), UUID(int=100), "f", f"page:{n}", text, similarity)


def test_orders_by_similarity_then_id_and_dedupes():
    got = merge_passages(
        [passage(3, 0.9), passage(1, 0.9)], [passage(2, 0.7), passage(3, 0.9)], 100
    )
    assert [p.fragment_id.int for p in got] == [1, 3, 2]


def test_budget_keeps_the_top_and_skips_extras_that_do_not_fit():
    top = [passage(1, 0.9, "a" * 60)]
    best = [passage(2, 0.6, "b" * 60), passage(3, 0.5, "c" * 30)]
    got = merge_passages(top, best, 100)
    assert [p.fragment_id.int for p in got] == [1, 3]


def test_first_passage_is_kept_even_over_budget():
    assert merge_passages([passage(1, 0.9, "a" * 500)], [], 10)[0].fragment_id.int == 1
