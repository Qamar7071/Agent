"""Group trip planner for Skardu and Gilgit-Baltistan (hierarchical multi-agent).

User input -> Manager (JSON step plan) -> specialist agents (via tools) -> Writer -> Critic loop.

Modules:
- kb.py        local knowledge base loader (data/skardu_knowledge.json)
- sandbox.py   safe execution of generated Python (used by the Budget agent)
- tools.py     the five single-purpose tools with timeouts and fallbacks
"""
