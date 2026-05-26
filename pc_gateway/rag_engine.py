import os
from langchain_community.document_loaders import PyPDFLoader, DirectoryLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_community.vectorstores import Chroma

# Configuration
DOCUMENTS_PATH = "documents/Educanet"
VECTORDB_PATH = "chroma_db"
COLLECTION_NAME = "educanet_docs"

def initialize_rag():
    """Indexes the documents if the vector database doesn't exist."""
    embeddings = HuggingFaceEmbeddings(model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    
    if os.path.exists(VECTORDB_PATH):
        print(f"Loading existing vector database from {VECTORDB_PATH}...")
        vectorstore = Chroma(persist_directory=VECTORDB_PATH, embedding_function=embeddings)
        return vectorstore.as_retriever(search_kwargs={"k": 3})

    print("Building new vector database...")
    
    # Load Markdown files
    md_loader = DirectoryLoader(DOCUMENTS_PATH, glob="**/*.md", loader_cls=TextLoader)
    md_docs = md_loader.load()
    
    # Load PDF files
    pdf_loader = DirectoryLoader(DOCUMENTS_PATH, glob="**/*.pdf", loader_cls=PyPDFLoader)
    pdf_docs = pdf_loader.load()
    
    all_docs = md_docs + pdf_docs
    print(f"Loaded {len(all_docs)} documents.")

    # Split documents into chunks
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    splits = text_splitter.split_documents(all_docs)
    print(f"Created {len(splits)} chunks.")

    vectorstore = Chroma.from_documents(
        documents=splits,
        embedding=embeddings,
        persist_directory=VECTORDB_PATH
    )
    
    print("Vector database built and persisted.")
    return vectorstore.as_retriever(search_kwargs={"k": 3})

if __name__ == "__main__":
    # Test initialization
    retriever = initialize_rag()
    query = "Jaké jsou maturitní témata pro IT?"
    results = retriever.invoke(query)
    print(f"\nTest Query: {query}")
    for i, doc in enumerate(results):
        print(f"--- Result {i+1} (Source: {doc.metadata.get('source')}) ---")
        print(doc.page_content[:300] + "...")
