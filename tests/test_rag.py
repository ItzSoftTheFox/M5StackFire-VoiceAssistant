"""Exercise RAG snapshots offline, replacing only third-party integrations."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


RAG_SOURCE = Path(__file__).resolve().parents[1] / "pc_gateway" / "rag_engine.py"


class DocumentStub:
    def __init__(self, page_content, metadata):
        if not isinstance(page_content, str) or not isinstance(metadata, dict):
            raise ValueError("Invalid document")
        self.page_content = page_content
        self.metadata = metadata


class DirectoryLoaderStub:
    calls = []

    def __init__(self, path, glob, loader_cls, loader_kwargs=None):
        self.path = Path(path)
        self.glob = glob
        self.loader_kwargs = loader_kwargs
        self.calls.append(self)

    def load(self):
        return [
            DocumentStub(path.read_text(encoding="utf-8"), {"source": str(path)})
            for path in sorted(self.path.glob(self.glob))
            if not any(part.startswith(".") for part in path.relative_to(self.path).parts)
        ]


class SplitterStub:
    def __init__(self, chunk_size, chunk_overlap):
        pass

    def split_documents(self, documents):
        return [doc for doc in documents if doc.page_content.strip()]


class EmbeddingsStub:
    calls = []

    def __init__(self, **kwargs):
        self.calls.append(kwargs)


class RetrieverStub:
    def __init__(self, documents):
        self.documents = documents
        self.k = None


class BM25Stub:
    @classmethod
    def from_documents(cls, documents):
        return RetrieverStub(documents)


class ChromaStub:
    collections = {}
    instances = []
    added_batches = []

    def __init__(self, collection_name, persist_directory, embedding_function):
        self.key = (persist_directory, collection_name)
        self.documents = self.collections.setdefault(self.key, {})
        self.instances.append(self)

    def get(self, include):
        return {"ids": list(self.documents)}

    def add_documents(self, documents, ids):
        self.added_batches.append(list(ids))
        self.documents.update(zip(ids, documents))

    def as_retriever(self, search_kwargs):
        return RetrieverStub(list(self.documents.values()))


class EnsembleStub:
    def __init__(self, retrievers, weights):
        self.retrievers = retrievers
        self.weights = weights

    def invoke(self, query):
        return self.retrievers[0].documents

    async def ainvoke(self, query):
        return self.invoke(query)


def load_rag():
    integrations = {
        "langchain_community.document_loaders": {
            "PyPDFLoader": object, "DirectoryLoader": DirectoryLoaderStub,
            "TextLoader": object,
        },
        "langchain_text_splitters": {"RecursiveCharacterTextSplitter": SplitterStub},
        "langchain_huggingface": {"HuggingFaceEmbeddings": EmbeddingsStub},
        "langchain_chroma": {"Chroma": ChromaStub},
        "langchain_community.retrievers": {"BM25Retriever": BM25Stub},
        "langchain_classic.retrievers": {"EnsembleRetriever": EnsembleStub},
        "langchain_core.documents": {"Document": DocumentStub},
    }
    modules = {}
    for name, attributes in integrations.items():
        module = types.ModuleType(name)
        module.__dict__.update(attributes)
        modules[name] = module
    spec = importlib.util.spec_from_file_location("rag_under_test", RAG_SOURCE)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


class RagSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.docs = self.root / "documents"
        self.docs.mkdir()
        (self.docs / "school.md").write_text("Škola nabízí IT.", encoding="utf-8")
        # The PDF loader is a stub; this fixture tests file tracking, not PDF parsing.
        (self.docs / "dates.pdf").write_text("Maturita v květnu.", encoding="utf-8")
        DirectoryLoaderStub.calls = []
        EmbeddingsStub.calls = []
        ChromaStub.collections = {}
        ChromaStub.instances = []
        ChromaStub.added_batches = []
        self.rag = load_rag()
        self.rag.DOCUMENTS_PATH = self.docs
        self.rag.VECTORDB_PATH = self.root / "chroma_db"
        self.rag.CACHE_FILE = self.root / "splits_cache_v2.json"
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def assert_consistent(self, retriever, expected_contents):
        for branch in retriever.retrievers:
            self.assertEqual({doc.page_content for doc in branch.documents}, expected_contents)

    def test_paths_are_anchored_to_module_even_from_another_working_directory(self):
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            rag = load_rag()
            self.assertEqual(rag.DOCUMENTS_PATH, RAG_SOURCE.parent / "documents" / "Educanet")
            self.assertEqual(rag.VECTORDB_PATH, RAG_SOURCE.parent / "chroma_db")
            self.assertEqual(rag.CACHE_FILE.parent, RAG_SOURCE.parent)
            self.assert_consistent(self.rag.initialize_rag(), {"Škola nabízí IT.", "Maturita v květnu."})
        finally:
            os.chdir(previous)

    def test_import_preserves_user_offline_settings_and_does_not_initialize(self):
        for settings in ({}, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}):
            with self.subTest(settings=settings), patch.dict(os.environ, settings, clear=True):
                load_rag()
                self.assertEqual(dict(os.environ), settings)
        self.assertFalse(EmbeddingsStub.calls)
        self.assertFalse(ChromaStub.instances)

    def test_initialization_builds_both_branches_and_warm_restart_reuses_index(self):
        first = self.rag.initialize_rag()
        self.assert_consistent(first, {"Škola nabízí IT.", "Maturita v květnu."})
        self.assertEqual(first.weights, [0.5, 0.5])
        self.assertEqual(first.retrievers[1].k, 3)
        self.assertEqual(DirectoryLoaderStub.calls[0].loader_kwargs, {"encoding": "utf-8"})
        batches = len(ChromaStub.added_batches)
        second = self.rag.initialize_rag()
        self.assertEqual(len(DirectoryLoaderStub.calls), 2)
        self.assertEqual(len(ChromaStub.added_batches), batches)
        self.assertEqual(ChromaStub.instances[0].key, ChromaStub.instances[1].key)
        self.assertEqual(len(asyncio.run(second.ainvoke("IT"))), 2)

    def test_same_size_same_mtime_edit_invalidates_cache_and_preserves_old_collection(self):
        self.rag.initialize_rag()
        old_key = ChromaStub.instances[-1].key
        path = self.docs / "school.md"
        stat = path.stat()
        original_size = stat.st_size
        path.write_text("Škola nabízí EL.", encoding="utf-8")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(path.stat().st_size, original_size)
        retriever = self.rag.initialize_rag()
        self.assert_consistent(retriever, {"Škola nabízí EL.", "Maturita v květnu."})
        self.assertNotEqual(old_key, ChromaStub.instances[-1].key)
        self.assertEqual(len(ChromaStub.collections[old_key]), 2)

    def test_added_then_removed_document_updates_both_branches(self):
        self.rag.initialize_rag()
        extra = self.docs / "new.md"
        extra.write_text("Den otevřených dveří.", encoding="utf-8")
        added = self.rag.initialize_rag()
        self.assert_consistent(added, {"Škola nabízí IT.", "Maturita v květnu.", "Den otevřených dveří."})
        extra.unlink()
        removed = self.rag.initialize_rag()
        self.assert_consistent(removed, {"Škola nabízí IT.", "Maturita v květnu."})

    def test_partial_index_is_completed_without_duplicate_documents(self):
        self.rag.initialize_rag()
        collection = ChromaStub.instances[-1].documents
        missing_id, _ = collection.popitem()
        retriever = self.rag.initialize_rag()
        self.assertEqual(ChromaStub.added_batches[-1], [missing_id])
        self.assertEqual(len(collection), 2)
        self.assert_consistent(retriever, {"Škola nabízí IT.", "Maturita v květnu."})

    def test_existing_empty_database_directory_does_not_skip_indexing(self):
        self.rag.VECTORDB_PATH.mkdir()
        retriever = self.rag.initialize_rag()
        self.assert_consistent(retriever, {"Škola nabízí IT.", "Maturita v květnu."})

    def test_legacy_pickle_and_collection_are_preserved(self):
        legacy = self.root / "splits_cache.pkl"
        legacy.write_bytes(b"legacy pickle contents are never loaded")
        legacy_key = (str(self.rag.VECTORDB_PATH), "langchain")
        ChromaStub.collections[legacy_key] = {"old": DocumentStub("Old document", {})}
        self.rag.initialize_rag()
        self.assertEqual(legacy.read_bytes(), b"legacy pickle contents are never loaded")
        self.assertEqual(ChromaStub.collections[legacy_key]["old"].page_content, "Old document")
        self.assertTrue(ChromaStub.instances[-1].key[1].startswith("educanet_docs_"))

    def test_malformed_or_modified_cache_is_rebuilt(self):
        self.rag.initialize_rag()
        for corrupt in ("broken json", "[]", "null"):
            with self.subTest(corrupt=corrupt):
                self.rag.CACHE_FILE.write_text(corrupt, encoding="utf-8")
                self.assert_consistent(self.rag.initialize_rag(), {"Škola nabízí IT.", "Maturita v květnu."})
        cached = json.loads(self.rag.CACHE_FILE.read_text(encoding="utf-8"))
        cached["splits"][0]["page_content"] = "Stale content"
        self.rag.CACHE_FILE.write_text(json.dumps(cached), encoding="utf-8")
        self.assert_consistent(self.rag.initialize_rag(), {"Škola nabízí IT.", "Maturita v květnu."})

    def test_empty_or_missing_corpus_fails_before_loading_embedding_model(self):
        for path in self.docs.iterdir():
            path.unlink()
        with self.assertRaisesRegex(ValueError, "No Markdown or PDF"):
            self.rag.initialize_rag()
        self.rag.DOCUMENTS_PATH = self.root / "missing"
        with self.assertRaises(FileNotFoundError):
            self.rag.initialize_rag()
        self.assertFalse(EmbeddingsStub.calls)

    def test_documents_without_text_fail_before_loading_embedding_model(self):
        for path in self.docs.iterdir():
            path.write_text("\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no extractable text"):
            self.rag.initialize_rag()
        self.assertFalse(EmbeddingsStub.calls)

    def test_embedding_configuration_change_creates_new_snapshot(self):
        self.rag.initialize_rag()
        key = ChromaStub.instances[-1].key
        self.rag.EMBEDDING_MODEL = "different-local-model"
        self.rag.initialize_rag()
        self.assertNotEqual(key, ChromaStub.instances[-1].key)
        self.assertEqual(EmbeddingsStub.calls[-1]["model_name"], "different-local-model")

    def test_documents_changed_while_loading_do_not_publish_a_mixed_snapshot(self):
        original_load = DirectoryLoaderStub.load

        def load_and_change(loader):
            documents = original_load(loader)
            (self.docs / "school.md").write_text("Changed during loading", encoding="utf-8")
            return documents

        with patch.object(DirectoryLoaderStub, "load", load_and_change):
            with self.assertRaisesRegex(RuntimeError, "changed during indexing"):
                self.rag.initialize_rag()
        self.assertFalse(self.rag.CACHE_FILE.exists())
        self.assertFalse(EmbeddingsStub.calls)

    def test_unexpected_collection_ids_fail_without_deleting_documents(self):
        self.rag.initialize_rag()
        collection = ChromaStub.instances[-1].documents
        collection["foreign"] = DocumentStub("Unexpected document", {})
        with self.assertRaisesRegex(RuntimeError, "Unexpected documents"):
            self.rag.initialize_rag()
        self.assertIn("foreign", collection)


if __name__ == "__main__":
    unittest.main()
