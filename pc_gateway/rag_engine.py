import os
from langchain_community.document_loaders import PyPDFLoader, DirectoryLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_chroma import Chroma
from langchain_community.retrievers import BM25Retriever
from langchain_classic.retrievers import EnsembleRetriever

# Configuration
DOCUMENTS_PATH = "documents/Educanet"
VECTORDB_PATH = "chroma_db"
COLLECTION_NAME = "educanet_docs"

def initialize_rag():
    """Indexes the documents and sets up a Hybrid (Vector + Keyword) search."""
    embeddings = HuggingFaceEmbeddings(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    
    # We always need the documents to initialize BM25 (it's typically in-memory)
    # or we can cache the splits. For simplicity and robustness, we load/split if not cached.
    
    print("Loading and processing documents...")
    # Load Markdown files
    md_loader = DirectoryLoader(DOCUMENTS_PATH, glob="**/*.md", loader_cls=TextLoader)
    md_docs = md_loader.load()
    
    # Load PDF files
    pdf_loader = DirectoryLoader(DOCUMENTS_PATH, glob="**/*.pdf", loader_cls=PyPDFLoader)
    pdf_docs = pdf_loader.load()
    
    all_docs = md_docs + pdf_docs
    
    # Split documents into chunks
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    splits = text_splitter.split_documents(all_docs)
    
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
    # weights=[0.5, 0.5] means equal importance to both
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

