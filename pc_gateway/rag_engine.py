import os
import pickle

# Disable Hugging Face online checks to speed up startup
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['HF_HUB_OFFLINE'] = '1'

from langchain_community.document_loaders import PyPDFLoader, DirectoryLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma
from langchain_community.retrievers import BM25Retriever
from langchain_classic.retrievers import EnsembleRetriever

# Configuration
DOCUMENTS_PATH = "documents/Educanet"
VECTORDB_PATH = "chroma_db"
CACHE_FILE = "splits_cache.pkl"
COLLECTION_NAME = "educanet_docs"

def initialize_rag():
    """Indexes the documents and sets up a Hybrid (Vector + Keyword) search with caching."""
    splits = None
    
    # Check if cache exists
    if os.path.exists(CACHE_FILE):
        print(f"Loading document splits from cache: {CACHE_FILE}...")
        try:
            with open(CACHE_FILE, 'rb') as f:
                splits = pickle.load(f)
        except Exception as e:
            print(f"Failed to load cache: {e}. Rebuilding...")

    if not splits:
        print("Loading and processing documents (this may take a while)...")
        # ... document loading code ...
        md_loader = DirectoryLoader(DOCUMENTS_PATH, glob="**/*.md", loader_cls=TextLoader)
        md_docs = md_loader.load()
        
        pdf_loader = DirectoryLoader(DOCUMENTS_PATH, glob="**/*.pdf", loader_cls=PyPDFLoader)
        pdf_docs = pdf_loader.load()
        
        all_docs = md_docs + pdf_docs
        print(f"Loaded {len(all_docs)} documents.")
        
        text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
        splits = text_splitter.split_documents(all_docs)
        print(f"Created {len(splits)} chunks.")
        
        print(f"Saving splits to cache: {CACHE_FILE}...")
        with open(CACHE_FILE, 'wb') as f:
            pickle.dump(splits, f)
    
    # Initialize embeddings only when needed for Chroma
    print("Initializing embedding model...")
    embeddings = HuggingFaceEmbeddings(
        model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        model_kwargs={'device': 'cpu'},
        encode_kwargs={'normalize_embeddings': False}
    )
    
    # 1. Setup Vector Store (Chroma)
    if os.path.exists(VECTORDB_PATH):
        print(f"Loading existing vector database from {VECTORDB_PATH}...")
        vectorstore = Chroma(persist_directory=VECTORDB_PATH, embedding_function=embeddings)
    else:
        print("Building new vector database...")
        vectorstore = Chroma.from_documents(
            documents=splits,
            embedding=embeddings,
            persist_directory=VECTORDB_PATH
        )
    
    vector_retriever = vectorstore.as_retriever(search_kwargs={"k": 3})

    # 2. Setup Keyword Search (BM25)
    print("Initializing BM25 keyword search...")
    bm25_retriever = BM25Retriever.from_documents(splits)
    bm25_retriever.k = 3

    # 3. Combine into Hybrid Search (Ensemble)
    ensemble_retriever = EnsembleRetriever(
        retrievers=[vector_retriever, bm25_retriever],
        weights=[0.5, 0.5]
    )
    
    print("Hybrid RAG system initialized.")
    return ensemble_retriever

if __name__ == "__main__":
    # Test initialization
    retriever = initialize_rag()
    query = "Jaké jsou maturitní témata pro IT?"
    results = retriever.invoke(query)
    print(f"\nTest Query: {query}")
    for i, doc in enumerate(results):
        print(f"--- Result {i+1} (Source: {doc.metadata.get('source')}) ---")
        print(doc.page_content[:300] + "...")

