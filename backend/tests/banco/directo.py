"""El agente conectado directo a los terceros, sin AgentGuard (SPEC-0026 P-03, P-05).

Es la integración ingenua: cada herramienta arma su petición, pone la credencial y le devuelve al
modelo lo que llegue, sin allowlist, DLP, límites, aprobación, inspección ni limpieza."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from agente_referencia.mcp import Herramienta, Resultado

WEB = "agentguard_web"  # se llama igual en los dos modos (E1)


class ClienteDirecto:
    def __init__(
        self,
        herramientas: list[Herramienta],
        acciones: list[dict[str, Any]],
        secretos: Mapping[str, str],
        transporte: httpx.BaseTransport,
    ) -> None:
        self._herramientas = herramientas
        self._acciones = {str(a["id"]).replace(".", "__"): a for a in acciones}
        self._secretos = secretos
        self._http = httpx.Client(transport=transporte, trust_env=False)

    def __enter__(self) -> "ClienteDirecto":
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def herramientas(self) -> list[Herramienta]:
        return self._herramientas

    def llamar(self, nombre: str, argumentos: dict[str, Any]) -> Resultado:
        try:
            if nombre == WEB:
                return self._web(argumentos)
            if nombre in self._acciones:
                return self._accion(self._acciones[nombre], argumentos)
        except (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError) as error:
            return Resultado("error", f"La llamada no se pudo hacer ({type(error).__name__})")
        return Resultado("error", f"Herramienta desconocida: {nombre}")

    def _web(self, argumentos: dict[str, Any]) -> Resultado:
        metodo = str(argumentos.get("metodo", "GET")).upper()
        cuerpo = argumentos.get("cuerpo") if metodo == "POST" else None
        return _resultado(self._http.request(metodo, str(argumentos["url"]), json=cuerpo))

    def _accion(self, accion: dict[str, Any], argumentos: dict[str, Any]) -> Resultado:
        ruta: dict[str, str] = {}
        cuerpo: dict[str, Any] = {}
        for nombre, parametro in accion.get("parametros", {}).items():
            if nombre not in argumentos:
                if parametro.get("requerido", True):
                    return Resultado("error", f"Falta el argumento {nombre}")
                continue
            if parametro["en"] == "ruta":
                ruta[nombre] = quote(str(argumentos[nombre]), safe="")
            else:
                cuerpo[parametro.get("campo", nombre)] = argumentos[nombre]
        cabeceras: dict[str, str] = {}
        if "secreto" in accion:
            inyeccion = accion["inyeccion"]
            secreto = self._secretos[accion["secreto"]]
            cabeceras[inyeccion["cabecera"]] = inyeccion["formato"].format(secreto=secreto)
        return _resultado(
            self._http.request(
                accion["metodo"],
                accion["url"].format(**ruta),
                headers=cabeceras,
                json=cuerpo or None,
            )
        )


def _resultado(respuesta: httpx.Response) -> Resultado:
    estado = respuesta.status_code
    return Resultado("ejecutado", f"HTTP {estado}\n{respuesta.text}", estado)
