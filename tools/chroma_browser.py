"""Read-only browser for the local Chroma index.

Run from the project root:
    uv run --extra tools streamlit run tools/chroma_browser.py --server.port 8502

Chroma runs embedded here (a local folder, no server), so this page opens
CHROMA_PATH directly, like a SQL client opening a SQLite file. It only reads:
nothing on this page writes, deletes or re-embeds.
"""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")

import numpy as np
import pandas as pd
import streamlit as st

from rag_assistant.config import Settings

PREVIEW_CHARS = 160
PAGE_SIZE = 50

st.set_page_config(page_title="Chroma browser", layout="wide")


@st.cache_resource
def open_client(path: str):
    import chromadb

    return chromadb.PersistentClient(path=path)


@st.cache_data
def load_records(path: str, collection_name: str) -> pd.DataFrame:
    """All chunks of one collection, without embeddings (those load per chunk)."""
    data = open_client(path).get_collection(collection_name).get(
        include=["documents", "metadatas"]
    )
    rows = []
    for chunk_id, text, meta in zip(
        data["ids"], data["documents"], data["metadatas"], strict=True
    ):
        meta = meta or {}
        text = text or ""
        rows.append(
            {
                "id": chunk_id,
                "source": meta.get("source", ""),
                "page": meta.get("page"),
                "chunk_index": meta.get("chunk_index"),
                "words": len(text.split()),
                "text": text,
            }
        )
    return pd.DataFrame(rows)


settings = Settings.from_env()

# ---------- Sidebar: connection ----------

st.sidebar.header("Connection")
path = st.sidebar.text_input("CHROMA_PATH", str(settings.chroma_path))

if st.sidebar.button("Reload from disk", help="Read again after an ingest"):
    st.cache_resource.clear()
    st.cache_data.clear()

# Opening a missing path would create an empty index, so check first.
if not (Path(path) / "chroma.sqlite3").exists():
    st.info(
        f"No Chroma index at `{path}` yet. Ingest documents on the chat page "
        "(**Nạp tài liệu**), then press **Reload from disk**."
    )
    st.stop()

client = open_client(path)
collections = sorted(c.name for c in client.list_collections())

if not collections:
    st.info("The index exists but has no collections yet.")
    st.stop()

default = (
    collections.index(settings.chroma_collection)
    if settings.chroma_collection in collections
    else 0
)
collection_name = st.sidebar.selectbox("Collection", collections, index=default)
collection = client.get_collection(collection_name)

st.sidebar.caption("Collection metadata")
st.sidebar.json(collection.metadata or {})

# ---------- Overview ----------

st.title("Chroma browser")
st.caption(f"`{path}` · collection `{collection_name}` · read-only")

records = load_records(path, collection_name)

col1, col2, col3 = st.columns(3)
col1.metric("Chunks", len(records))
col2.metric("Files", records["source"].nunique() if len(records) else 0)
col3.metric(
    "Avg words per chunk", int(records["words"].mean()) if len(records) else 0
)

if records.empty:
    st.info("This collection is empty.")
    st.stop()

st.subheader("Chunks per file")
per_source = (
    records.groupby("source")
    .agg(
        chunks=("id", "count"),
        pages=("page", "nunique"),
        avg_words=("words", "mean"),
    )
    .round({"avg_words": 0})
    .sort_values("chunks", ascending=False)
)
st.dataframe(per_source, use_container_width=True)

# ---------- Browse chunks ----------

st.subheader("Browse chunks")

filter_col, search_col = st.columns([1, 2])
source_filter = filter_col.selectbox(
    "File", ["(all files)", *sorted(records["source"].unique())]
)
text_filter = search_col.text_input(
    "Text contains", placeholder="e.g. vốn tự có (exact text, not semantic)"
)

view = records
if source_filter != "(all files)":
    view = view[view["source"] == source_filter]
if text_filter.strip():
    view = view[view["text"].str.contains(text_filter.strip(), case=False, regex=False)]

view = view.sort_values(["source", "page", "chunk_index"])

st.caption(f"{len(view)} matching chunks")

pages = max(1, -(-len(view) // PAGE_SIZE))
page_number = st.number_input("Page", 1, pages, 1) if pages > 1 else 1
page_view = view.iloc[(page_number - 1) * PAGE_SIZE : page_number * PAGE_SIZE].copy()
page_view["preview"] = page_view["text"].str.slice(0, PREVIEW_CHARS)

selection = st.dataframe(
    page_view[["id", "source", "page", "chunk_index", "words", "preview"]],
    use_container_width=True,
    hide_index=True,
    on_select="rerun",
    selection_mode="single-row",
)

# ---------- Chunk detail ----------

selected_rows = selection.selection.rows
if not selected_rows:
    st.caption("Select a row to see the full chunk and its vector.")
    st.stop()

row = page_view.iloc[selected_rows[0]]

st.subheader("Chunk detail")
st.code(row["id"], language=None)

text_col, meta_col = st.columns([2, 1])
text_col.text_area("Text", row["text"], height=320, disabled=True)

item = collection.get(ids=[row["id"]], include=["embeddings", "metadatas"])
vector = np.asarray(item["embeddings"][0], dtype=np.float32)

meta_col.json(item["metadatas"][0] or {})
meta_col.metric("Dimensions", vector.shape[0])
meta_col.metric("L2 norm", f"{np.linalg.norm(vector):.4f}", help="~1.0 = normalized")
meta_col.caption("First 8 values")
meta_col.code(np.array2string(vector[:8], precision=4), language=None)
