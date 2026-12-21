"""Agent: decides when to search and writes the cited answer.

llm.py          - Ollama chat client and per-session chat memory (in this process)
redis_memory.py - per-session chat memory in Redis (shared by every worker)
rag_agent.py    - the agent loop with tool calling (AgenticRAG)
"""

from .llm import OllamaChatClient, SessionMemory
from .rag_agent import AgenticRAG
from .redis_memory import RedisSessionMemory

__all__ = ["AgenticRAG", "OllamaChatClient", "RedisSessionMemory", "SessionMemory"]
