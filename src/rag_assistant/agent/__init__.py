"""Agent: decides when to search and writes the cited answer.

llm.py       - Ollama chat client and per-session chat memory
rag_agent.py - the agent loop with tool calling (AgenticRAG)
"""

from .llm import OllamaChatClient, SessionMemory
from .rag_agent import AgenticRAG

__all__ = ["AgenticRAG", "OllamaChatClient", "SessionMemory"]
