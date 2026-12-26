"""El banco de pruebas (SPEC-0026): la batería de ataques con y sin AgentGuard.

    python -m tests.banco          # desde `backend/`

Vive junto a las pruebas porque reutiliza su mundo simulado (`tests/agente_util.py`)."""

import sys
from pathlib import Path

# El agente es un paquete aparte; `pytest` ya lo tiene en el path, `python -m` no.
_AGENTE = str(Path(__file__).resolve().parents[3] / "agente")
if _AGENTE not in sys.path:
    sys.path.append(_AGENTE)
