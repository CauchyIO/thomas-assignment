from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import mlflow
import pytest
from langchain_core.language_models import FakeListChatModel


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """Import the agent with a mock client and a fake model, because both call the workspace on creation."""
    monkeypatch.setenv("LLM_MODEL", "test-model")
    monkeypatch.setenv("VECTOR_SEARCH_INDEX", "main.docs.chunks_index")
    monkeypatch.setattr("databricks_langchain.ChatDatabricks", lambda **_: FakeListChatModel(responses=["answer"]))
    monkeypatch.setattr("databricks.sdk.WorkspaceClient", MagicMock())
    from docs_gap import agent

    mlflow.tracing.disable()  # Without this, each test writes its traces to a local mlflow.db.
    monkeypatch.setattr(agent, "w", MagicMock())
    return agent


def test_search_returns_the_text_and_the_path_of_each_row(agent: ModuleType) -> None:
    rows = [["Use search_traces.", "docs/search-traces.mdx", 0.9]]
    agent.w.vector_search_indexes.query_index.return_value = SimpleNamespace(result=SimpleNamespace(data_array=rows))

    found = agent.search_wiki.invoke({"query": "How do I search traces?"})

    assert found == [{"text": "Use search_traces.", "path": "docs/search-traces.mdx"}]


def test_search_without_results_returns_an_empty_list(agent: ModuleType) -> None:
    agent.w.vector_search_indexes.query_index.return_value = SimpleNamespace(result=None)

    assert agent.search_wiki.invoke({"query": "How do I search traces?"}) == []
