import os
from dotenv import load_dotenv

load_dotenv()

from azure.core.credentials import AzureKeyCredential
from azure.identity import DefaultAzureCredential
from azure.search.documents import SearchClient
from azure.search.documents.models import VectorizableTextQuery
from langchain_core.tools import tool

SEARCH_ENDPOINT = os.environ["AZURE_SEARCH_ENDPOINT"]
INDEX_NAME = "travel-policies-idx"


def _credential():
    key = os.getenv("AZURE_SEARCH_KEY") or os.getenv("AZURE_SEARCH_API_KEY")
    return AzureKeyCredential(key) if key else DefaultAzureCredential()


@tool
def search_travel_policy(question: str, top_k: int = 3) -> dict:
    """Search employee travel policy PDFs stored in Azure Blob Storage via Azure AI Search."""
    with SearchClient(
        endpoint=SEARCH_ENDPOINT,
        index_name=INDEX_NAME,
        credential=_credential(),
    ) as client:
        results = client.search(
            search_text=question,
            vector_queries=[
                VectorizableTextQuery(
                    text=question,
                    k_nearest_neighbors=top_k,
                    fields="text_vector",
                )
            ],
            select=["title", "chunk"],
            top=top_k,
        )
        citations = [
            {
                "document": r["title"],
                "excerpt": r["chunk"],
                "score": round(r["@search.score"], 4),
            }
            for r in results
        ]
    return {"query": question, "citations": citations}