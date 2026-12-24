"""Ingestion: turn files into indexed chunks.

loaders.py  - read PDF, DOCX, TXT and Markdown files
normalize.py - clean the text: Unicode, page headers, split document numbers
chunking.py - split documents into overlapping chunks
articles.py - split laws by article (Điều) and clause (khoản)
pipeline.py - load, normalize, chunk, embed and store (IngestionPipeline)
"""

from .articles import chunk_by_article
from .chunking import chunk_documents
from .loaders import SUPPORTED_EXTENSIONS, DocumentLoader
from .normalize import normalize_documents
from .pipeline import IngestionPipeline

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "DocumentLoader",
    "IngestionPipeline",
    "chunk_by_article",
    "chunk_documents",
    "normalize_documents",
]
