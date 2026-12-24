"""Chat with the MLflow docs in the terminal."""

from docs_gap.agent import agent


def main() -> None:
    """Entry point for `uv run chat`: answer questions until the user enters an empty line."""
    messages = []
    while question := input("\nYou: ").strip():
        messages.append({"role": "user", "content": question})
        messages = agent.invoke({"messages": messages})["messages"]
        print(f"\nDocs: {messages[-1].text}")
