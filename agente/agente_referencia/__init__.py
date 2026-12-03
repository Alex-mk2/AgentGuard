"""Agente de referencia de AgentGuard (SPEC-0012).

Un agente con LLM que solo habla con AgentGuard por MCP, más la batería de ataques que demuestra
que, aunque el modelo caiga en una inyección, la Tríada Letal no se cierra.

Es un cliente aparte: no importa nada de `backend/app` (RF-01).
"""
