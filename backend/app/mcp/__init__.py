"""Servidor MCP (SPEC-0007). Lo público del paquete.

Cualquier cliente MCP se conecta a AgentGuard como a un servidor más (JSON-RPC sobre Streamable
HTTP) y cada `tools/call` pasa por los 5 módulos igual que la API REST. Ningún módulo lo importa.
"""

from app.mcp.rutas import router
from app.mcp.servidor import ServidorMcp, crear_servidor_mcp

__all__ = ["ServidorMcp", "crear_servidor_mcp", "router"]
