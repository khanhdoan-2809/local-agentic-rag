"""Retrieval: the index and how it is searched.

embeddings.py - embed text with Sentence Transformers (LocalEmbedder)
store.py      - ChromaDB vector store (ChromaStore)
bm25.py       - keyword index (BM25Index)
reranking.py  - cross-encoder reranker (CrossEncoderReranker)
hybrid.py     - dense + BM25 search, RRF fusion, rerank (HybridRetriever)
index_sync.py - reload the index when another process changed it (IndexVersionSync)
"""

from .bm25 import BM25Index
from .embeddings import LocalEmbedder
from .hybrid import HybridRetriever, reciprocal_rank_fusion, tokenize
from .index_sync import IndexVersionSync
from .reranking import CrossEncoderReranker
from .store import ChromaStore

__all__ = [
    "BM25Index",
    "ChromaStore",
    "CrossEncoderReranker",
    "HybridRetriever",
    "IndexVersionSync",
    "LocalEmbedder",
    "reciprocal_rank_fusion",
    "tokenize",
]
