"""Ingestion: turn files into indexed chunks.

loaders.py  - read PDF, DOCX, TXT and Markdown files
chunking.py - split documents into overlapping chunks
pipeline.py - load, chunk, embed and store (IngestionPipeline)
"""

from .chunking import chunk_documents
from .loaders import SUPPORTED_EXTENSIONS, DocumentLoader
from .pipeline import IngestionPipeline

__all__ = ["SUPPORTED_EXTENSIONS", "DocumentLoader", "IngestionPipeline", "chunk_documents"]
