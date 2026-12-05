from __future__ import annotations

from rag_assistant.bm25 import BM25Index
from rag_assistant.retrieval import reciprocal_rank_fusion, tokenize


def test_tokenize_lowercases_and_keeps_hyphens_and_apostrophes():
    assert tokenize("Loan-to-Value, API's!") == ["loan-to-value", "api's"]


def test_bm25_ranks_the_document_with_the_query_term_first():
    index = BM25Index(
        [
            tokenize("loan to value ratio"),
            tokenize("api timeout retry"),
            tokenize("logging rules"),
        ]
    )

    scores = index.get_scores(tokenize("timeout"))

    assert scores.index(max(scores)) == 1
    assert scores[0] == 0.0


def test_bm25_rare_terms_weigh_more_than_common_terms():
    index = BM25Index(
        [
            tokenize("policy loan"),
            tokenize("policy api"),
            tokenize("policy logging"),
        ]
    )

    assert index.get_scores(["loan"])[0] > index.get_scores(["policy"])[0]


def test_bm25_handles_empty_query_and_empty_index():
    assert BM25Index([["a"], ["b"]]).get_scores([]) == [0.0, 0.0]
    assert BM25Index([]).get_scores(["a"]) == []


def test_rrf_puts_ids_found_by_both_retrievers_first():
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])

    assert [chunk_id for chunk_id, _ in fused] == ["b", "a", "c"]
