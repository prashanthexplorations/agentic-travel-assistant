import os
from dotenv import load_dotenv

# Load environment variables from .env in the project root
load_dotenv()

from azure.core.credentials import AzureKeyCredential
from azure.identity import DefaultAzureCredential
from azure.search.documents.indexes import SearchIndexClient, SearchIndexerClient
from azure.search.documents.indexes.models import (
    AzureOpenAIEmbeddingSkill,
    AzureOpenAIVectorizer,
    AzureOpenAIVectorizerParameters,
    HnswAlgorithmConfiguration,
    IndexProjectionMode,
    InputFieldMappingEntry,
    OutputFieldMappingEntry,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    SearchIndexer,
    SearchIndexerDataContainer,
    SearchIndexerDataSourceConnection,
    SearchIndexerIndexProjection,
    SearchIndexerIndexProjectionSelector,
    SearchIndexerIndexProjectionsParameters,
    SearchIndexerSkillset,
    SearchableField,
    SimpleField,
    SplitSkill,
    VectorSearch,
    VectorSearchProfile,
)

SEARCH_ENDPOINT = os.environ["AZURE_SEARCH_ENDPOINT"]
STORAGE_CONN = os.environ["AZURE_STORAGE_CONNECTION_STRING"]
CONTAINER_NAME = os.getenv("AZURE_STORAGE_CONTAINER", "travel-policies")
AOAI_ENDPOINT = os.environ["AZURE_OPENAI_ENDPOINT"]
AOAI_API_KEY = os.getenv("AZURE_OPENAI_API_KEY")
EMBED_DEPLOYMENT = os.getenv("AZURE_OPENAI_EMBED_DEPLOYMENT", "text-embedding-3-small")
EMBED_DIM = int(os.getenv("AZURE_OPENAI_EMBED_DIM", "1536"))

INDEX_NAME = "travel-policies-idx"
DS_NAME = "travel-policies-blob-ds"
SKILLSET_NAME = "travel-policies-skillset"
INDEXER_NAME = "travel-policies-indexer"


def _credential():
    key = os.getenv("AZURE_SEARCH_KEY") or os.getenv("AZURE_SEARCH_API_KEY")
    return AzureKeyCredential(key) if key else DefaultAzureCredential()


def setup_integrated_vectorization() -> None:
    cred = _credential()
    index_client = SearchIndexClient(endpoint=SEARCH_ENDPOINT, credential=cred)
    indexer_client = SearchIndexerClient(endpoint=SEARCH_ENDPOINT, credential=cred)

    # 1. Data source pointing to Azure Blob Storage container
    data_source = SearchIndexerDataSourceConnection(
        name=DS_NAME,
        type="azureblob",
        connection_string=STORAGE_CONN,
        container=SearchIndexerDataContainer(name=CONTAINER_NAME),
    )
    indexer_client.create_or_update_data_source_connection(data_source)

    # 2. Index with HNSW vector field + query-time Azure OpenAI vectorizer
    fields = [
        SearchField(
            name="chunk_id",
            type=SearchFieldDataType.String,
            key=True,
            analyzer_name="keyword",
        ),
        SimpleField(name="parent_id", type=SearchFieldDataType.String, filterable=True),
        SearchableField(name="title", type=SearchFieldDataType.String, filterable=True),
        SearchableField(name="chunk", type=SearchFieldDataType.String),
        SearchField(
            name="text_vector",
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=EMBED_DIM,
            vector_search_profile_name="policy-hnsw-profile",
        ),
    ]
    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name="policy-hnsw")],
        profiles=[
            VectorSearchProfile(
                name="policy-hnsw-profile",
                algorithm_configuration_name="policy-hnsw",
                vectorizer_name="policy-aoai-vectorizer",
            )
        ],
        vectorizers=[
            AzureOpenAIVectorizer(
                vectorizer_name="policy-aoai-vectorizer",
                parameters=AzureOpenAIVectorizerParameters(
                    resource_url=AOAI_ENDPOINT,
                    deployment_name=EMBED_DEPLOYMENT,
                    model_name=EMBED_DEPLOYMENT,
                    api_key=AOAI_API_KEY,
                ),
            )
        ],
    )
    index_client.create_or_update_index(
        SearchIndex(name=INDEX_NAME, fields=fields, vector_search=vector_search)
    )

    # 3. Skillset: SplitSkill (chunking) -> AzureOpenAIEmbeddingSkill -> Index Projections
    split_skill = SplitSkill(
        description="Split policy documents into overlapping chunks",
        text_split_mode="pages",
        context="/document",
        maximum_page_length=2000,
        page_overlap_length=300,
        inputs=[InputFieldMappingEntry(name="text", source="/document/content")],
        outputs=[OutputFieldMappingEntry(name="textItems", target_name="pages")],
    )
    embed_skill = AzureOpenAIEmbeddingSkill(
        description="Generate embeddings via Azure OpenAI",
        context="/document/pages/*",
        resource_url=AOAI_ENDPOINT,
        deployment_name=EMBED_DEPLOYMENT,
        model_name=EMBED_DEPLOYMENT,
        api_key=AOAI_API_KEY,
        inputs=[InputFieldMappingEntry(name="text", source="/document/pages/*")],
        outputs=[OutputFieldMappingEntry(name="embedding", target_name="text_vector")],
    )
    index_projections = SearchIndexerIndexProjection(
        selectors=[
            SearchIndexerIndexProjectionSelector(
                target_index_name=INDEX_NAME,
                parent_key_field_name="parent_id",
                source_context="/document/pages/*",
                mappings=[
                    InputFieldMappingEntry(name="chunk", source="/document/pages/*"),
                    InputFieldMappingEntry(name="text_vector", source="/document/pages/*/text_vector"),
                    InputFieldMappingEntry(name="title", source="/document/metadata_storage_name"),
                ],
            )
        ],
        parameters=SearchIndexerIndexProjectionsParameters(
            projection_mode=IndexProjectionMode.SKIP_INDEXING_PARENT_DOCUMENTS
        ),
    )
    indexer_client.create_or_update_skillset(
        SearchIndexerSkillset(
            name=SKILLSET_NAME,
            description="Policy chunking and embedding skillset",
            skills=[split_skill, embed_skill],
            index_projection=index_projections,
        )
    )

    # 4. Indexer connecting Blob Storage -> Skillset -> Index
    indexer = SearchIndexer(
        name=INDEXER_NAME,
        data_source_name=DS_NAME,
        target_index_name=INDEX_NAME,
        skillset_name=SKILLSET_NAME,
    )
    indexer_client.create_or_update_indexer(indexer)
    indexer_client.run_indexer(INDEXER_NAME)
    print(f"Indexer '{INDEXER_NAME}' started successfully.")


if __name__ == "__main__":
    setup_integrated_vectorization()