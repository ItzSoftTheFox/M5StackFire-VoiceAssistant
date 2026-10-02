import hashlib
import json
from pathlib import Path
import tempfile

from langchain_community.document_loaders import PyPDFLoader, DirectoryLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma
from langchain_community.retrievers import BM25Retriever
from langchain_classic.retrievers import EnsembleRetriever
from langchain_core.documents import Document

BASE_PATH = Path(__file__).resolve().parent
DOCUMENTS_PATH = BASE_PATH / "documents" / "Educanet"
VECTORDB_PATH = BASE_PATH / "chroma_db"
# Preserve legacy pickle files; JSON does not require loading Python objects.
CACHE_FILE = BASE_PATH / "splits_cache_v2.json"
COLLECTION_NAME = "educanet_docs"
EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200
CACHE_VERSION = 2


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def _corpus_fingerprint():
    root = Path(DOCUMENTS_PATH)
    if not root.is_dir():
        raise FileNotFoundError(f"RAG documents directory does not exist: {root}")
    files = sorted(
        path for path in root.rglob("*")
        if path.is_file() and path.suffix in {".md", ".pdf"}
        and not any(part.startswith(".") for part in path.relative_to(root).parts)
    )
    if not files:
        raise ValueError(f"No Markdown or PDF documents found in {root}")
    return _digest({
        "version": CACHE_VERSION,
        "root": str(root.resolve()),
        "model": EMBEDDING_MODEL,
        "normalize_embeddings": False,
        "chunk_size": CHUNK_SIZE,
        "chunk_overlap": CHUNK_OVERLAP,
        "files": [
            [str(path.relative_to(root)), hashlib.sha256(path.read_bytes()).hexdigest()]
            for path in files
        ],
    })


def _load_splits(fingerprint):
    cache_path = Path(CACHE_FILE)
    try:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if (
            cached["version"] == CACHE_VERSION
            and cached["fingerprint"] == fingerprint
            and cached["splits"]
            and cached["splits_digest"] == _digest(cached["splits"])
        ):
            print(f"Loading document splits from {cache_path}...")
            return [Document(**item) for item in cached["splits"]]
    except (OSError, ValueError, KeyError, TypeError):
        pass  # A missing, invalid or obsolete cache is rebuilt from source files.

    print("Loading and processing RAG documents...")
    md_docs = DirectoryLoader(
        str(DOCUMENTS_PATH), glob="**/*.md", loader_cls=TextLoader,
        loader_kwargs={"encoding": "utf-8"},
    ).load()
    pdf_docs = DirectoryLoader(
        str(DOCUMENTS_PATH), glob="**/*.pdf", loader_cls=PyPDFLoader,
    ).load()
    all_docs = sorted(
        md_docs + pdf_docs,
        key=lambda doc: (doc.metadata.get("source", ""), doc.metadata.get("page", 0)),
    )
    splits = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP,
    ).split_documents(all_docs)
    if not splits:
        raise ValueError("RAG documents contain no extractable text")
    # Avoid publishing a snapshot if documents changed while they were loaded.
    if _corpus_fingerprint() != fingerprint:
        raise RuntimeError("RAG documents changed during indexing; restart the gateway")

    data = [{"page_content": doc.page_content, "metadata": doc.metadata} for doc in splits]
    payload = {
        "version": CACHE_VERSION, "fingerprint": fingerprint,
        "splits": data, "splits_digest": _digest(data),
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=cache_path.parent,
        prefix=cache_path.name, suffix=".tmp", delete=False,
    ) as temporary:
        temporary_path = Path(temporary.name)
        try:
            json.dump(payload, temporary, ensure_ascii=False)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
    try:
        temporary_path.replace(cache_path)
    finally:
        temporary_path.unlink(missing_ok=True)
    print(f"Created {len(splits)} document chunks.")
    return splits


def initialize_rag():
    """Return hybrid retrieval over one consistent, content-versioned snapshot."""
    fingerprint = _corpus_fingerprint()
    splits = _load_splits(fingerprint)
    split_data = [{"page_content": doc.page_content, "metadata": doc.metadata} for doc in splits]
    snapshot = _digest([fingerprint, split_data])
    # Never reuse the unversioned legacy collection: its source version is unknown.
    # Old collections remain intact; changed documents get a separate collection.
    collection_name = f"{COLLECTION_NAME}_{snapshot[:24]}"
    print("Initializing embedding model (first run may download it from Hugging Face)...")
    embeddings = HuggingFaceEmbeddings(
        model_name=EMBEDDING_MODEL,
        model_kwargs={"device": "cpu"},
        encode_kwargs={"normalize_embeddings": False},
    )
    vectorstore = Chroma(
        collection_name=collection_name,
        persist_directory=str(VECTORDB_PATH),
        embedding_function=embeddings,
    )
    ids = [f"{snapshot}-{index}" for index in range(len(splits))]
    existing_ids = set(vectorstore.get(include=[])["ids"])
    if existing_ids - set(ids):
        raise RuntimeError(f"Unexpected documents in RAG collection {collection_name}")
    # Complete a partially written collection without duplicate IDs or deletions.
    missing = [(doc_id, doc) for doc_id, doc in zip(ids, splits) if doc_id not in existing_ids]
    for start in range(0, len(missing), 100):
        batch = missing[start:start + 100]
        vectorstore.add_documents(
            documents=[doc for _, doc in batch], ids=[doc_id for doc_id, _ in batch],
        )
    if set(vectorstore.get(include=[])["ids"]) != set(ids):
        raise RuntimeError("RAG vector index is incomplete; restart the gateway")

    vector_retriever = vectorstore.as_retriever(search_kwargs={"k": 3})
    bm25_retriever = BM25Retriever.from_documents(splits)
    bm25_retriever.k = 3
    ensemble_retriever = EnsembleRetriever(
        retrievers=[vector_retriever, bm25_retriever], weights=[0.5, 0.5],
    )
    print(f"Hybrid RAG initialized: {collection_name} ({len(splits)} chunks).")
    return ensemble_retriever


if __name__ == "__main__":
    retriever = initialize_rag()
    query = "Jaké jsou maturitní témata pro IT?"
    results = retriever.invoke(query)
    print(f"\nTest Query: {query}")
    for index, doc in enumerate(results, 1):
        print(f"--- Result {index} (Source: {doc.metadata.get('source')}) ---")
        print(doc.page_content[:300] + "...")
