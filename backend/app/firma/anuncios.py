"""Anuncios y firmas en memoria del broker (SPEC-0015 P-03 a P-05, D-02).

Lo que la página muestra, lo que la persona firma y lo que el broker ejecuta salen de un mismo
`Anuncio`:
- `anunciar`: el broker ya validó los parámetros con **su** configuración; aquí se calcula la huella
  y queda el registro, con topes y un vencimiento acotado;
- `vista`: lo que ve la página y el desafío que firma el navegador;
- `firmar`: verifica la aserción con los orígenes de la **página** (RF-03) y guarda solo quién
  firmó, nunca la aserción;
- `consumir`: al ejecutar, exige el anuncio firmado, el mismo agente y la misma huella, y lo marca
  usado.

Todo es síncrono a propósito: entre comprobar y marcar no hay `await`, así dos pedidos simultáneos
no pasan los dos (como el `Verificador` de SPEC-0014). Vive en memoria (SPEC-0014 D-03): al
reiniciar el broker se pierde, y el principal vuelve a anunciar cuando el agente reintenta.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from app.firma.canonico import desafio, huella, instante
from app.firma.modelos import Asercion, EstadoVerificacion, VistaAnuncio
from app.firma.verificador import MAX_FIRMA, TOLERANCIA, FirmaInvalida, Verificador
from app.firma.webauthn import (
    MAX_AUTENTICADOR,
    MAX_CLIENTE,
    FirmaNoVerifica,
    b64url,
    de_b64url,
    verificar_asercion,
)

MAX_TOTAL = 500
MAX_POR_AGENTE = 50
# El máximo de `minutos_decision` (1440) más el de `minutos_boleto` (60), más la tolerancia.
MAX_VIGENCIA = timedelta(minutes=1500) + TOLERANCIA
# Un anuncio vencido se conserva un rato para responder `vencida` (o `usada`) y no `desconocida`.
RETENCION = timedelta(minutes=5)

MotivoAnuncio = Literal["config", "distinto", "tope", "vencido"]
Reloj = Callable[[], datetime]


def _ahora() -> datetime:
    return datetime.now(UTC)


class AnuncioRechazado(Exception):
    """El broker no guarda el anuncio. `motivo` va al log y al principal; nunca los datos."""

    def __init__(self, motivo: MotivoAnuncio) -> None:
        super().__init__(motivo)
        self.motivo: MotivoAnuncio = motivo


@dataclass
class Anuncio:
    solicitud: str
    agente: str
    accion: str
    metodo: str
    host: str
    descripcion: str
    valores: dict[str, Any]
    huella: bytes
    pedido: str  # el vencimiento tal como lo pidió el principal, para comparar duplicados
    vence: datetime
    firmante: str | None = None
    credencial: str | None = None
    usado: bool = False

    @property
    def desafio(self) -> bytes:
        return desafio(self.huella, self.agente, self.solicitud, self.vence)


class Anuncios:
    def __init__(
        self,
        verificador: Verificador,
        reloj: Reloj = _ahora,
        max_total: int = MAX_TOTAL,
        max_por_agente: int = MAX_POR_AGENTE,
    ) -> None:
        self.verificador, self.reloj = verificador, reloj
        self.max_total, self.max_por_agente = max_total, max_por_agente
        self._anuncios: dict[str, Anuncio] = {}

    # --- lo que usa el canal (con el token del principal)

    def anunciar(
        self,
        solicitud: str,
        agente: str,
        accion: str,
        metodo: str,
        valores: Mapping[str, Any],
        vence: datetime,
        host: str = "",
        descripcion: str = "",
    ) -> bool:
        """`True` si es nuevo; `False` si ya estaba con los mismos datos. Si no, lanza
        `AnuncioRechazado`. `valores`: los que validó el broker con su configuración."""
        if not self._configurado():
            raise AnuncioRechazado("config")
        ahora = self.reloj()
        self._purgar(ahora)
        if vence + TOLERANCIA < ahora:
            raise AnuncioRechazado("vencido")
        valores = dict(valores)
        nueva = huella({"accion": accion, "metodo": metodo, "valores": valores})
        previo = self._anuncios.get(solicitud)
        if previo is not None:
            if (previo.huella, previo.agente, previo.pedido) == (nueva, agente, instante(vence)):
                return False
            raise AnuncioRechazado("distinto")
        if len(self._anuncios) >= self.max_total or (
            sum(a.agente == agente for a in self._anuncios.values()) >= self.max_por_agente
        ):
            raise AnuncioRechazado("tope")
        self._anuncios[solicitud] = Anuncio(
            solicitud=solicitud,
            agente=agente,
            accion=accion,
            metodo=metodo,
            host=host,
            descripcion=descripcion,
            valores=valores,
            huella=nueva,
            pedido=instante(vence),
            vence=min(vence, ahora + MAX_VIGENCIA).replace(microsecond=0),
        )
        return True

    def firmante(self, solicitud: str) -> tuple[bool, str | None]:
        """(¿lo conoce?, quién lo firmó). Para que el principal apruebe (E6)."""
        anuncio = self._vigente(solicitud)
        return (anuncio is not None, None if anuncio is None else anuncio.firmante)

    def consumir(self, solicitud: str | None, agente: str, huella_accion: bytes) -> str:
        """Al ejecutar una `siempre` (E8): devuelve quién firmó y marca el anuncio usado. Si no,
        lanza `FirmaInvalida`. `huella_accion`: la que calculó el broker con lo recibido."""
        if not self._configurado():
            raise FirmaInvalida("config")
        if solicitud is None:
            raise FirmaInvalida("sin-firma")
        ahora = self.reloj()
        self._purgar(ahora)
        anuncio = self._anuncios.get(solicitud)
        if anuncio is None:
            raise FirmaInvalida("desconocida")
        if anuncio.usado:
            raise FirmaInvalida("usada")
        if anuncio.vence + TOLERANCIA < ahora:
            raise FirmaInvalida("vencida")
        if anuncio.firmante is None:
            raise FirmaInvalida("sin-firma")
        if anuncio.agente != agente or anuncio.huella != huella_accion:
            raise FirmaInvalida("desafio")
        anuncio.usado = True
        return anuncio.firmante

    # --- lo que usa la página (el navegador de la persona)

    def vista(self, solicitud: str) -> VistaAnuncio:
        """E3. Desconocido, vencido o usado: `FirmaInvalida("desconocida")` (la página no
        distingue)."""
        anuncio = self._vigente(solicitud)
        aprobadores = self.verificador.aprobadores
        if anuncio is None or anuncio.usado or aprobadores is None:
            raise FirmaInvalida("desconocida")
        return VistaAnuncio(
            agente=anuncio.agente,
            accion=anuncio.accion,
            descripcion=anuncio.descripcion,
            metodo=anuncio.metodo,
            host=anuncio.host,
            parametros=anuncio.valores,
            vence=anuncio.vence,
            desafio=b64url(anuncio.desafio),
            rp_id=aprobadores.rp_id,
            credenciales=sorted(aprobadores.credenciales),
            firmante=anuncio.firmante,
        )

    def firmar(self, solicitud: str, asercion: Asercion) -> str:
        """E4, E5: devuelve el usuario que firmó. Si no, `FirmaInvalida` con `desconocida`,
        `ya-firmada`, `credencial`, `origen`, `desafio` o `firma`. Un rechazo no gasta nada."""
        aprobadores = self.verificador.aprobadores
        if not self._configurado() or aprobadores is None:
            raise FirmaInvalida("config")
        anuncio = self._vigente(solicitud)
        if anuncio is None or anuncio.usado:
            raise FirmaInvalida("desconocida")
        if anuncio.firmante is not None:
            raise FirmaInvalida("ya-firmada")
        credencial = aprobadores.credenciales.get(asercion.credencial)
        if credencial is None:
            raise FirmaInvalida("credencial")
        try:
            verificar_asercion(
                credencial.clave,
                credencial.algoritmo,
                de_b64url(asercion.autenticador, MAX_AUTENTICADOR),
                de_b64url(asercion.cliente, MAX_CLIENTE),
                de_b64url(asercion.firma, MAX_FIRMA),
                anuncio.desafio,
                aprobadores.rp_id,
                aprobadores.origenes,
            )
        except FirmaNoVerifica as error:
            raise FirmaInvalida(error.motivo) from None
        except ValueError:
            raise FirmaInvalida("firma") from None
        anuncio.firmante, anuncio.credencial = credencial.usuario, asercion.credencial
        return credencial.usuario

    # --- estado (E11)

    def estado(self, acciones_siempre: Iterable[str]) -> EstadoVerificacion:
        self._purgar(self.reloj())
        vigentes = [a for a in self._anuncios.values() if not a.usado]
        return self.verificador.estado(
            acciones_siempre,
            anuncios=len(vigentes),
            firmas=sum(a.firmante is not None for a in vigentes),
        )

    def _configurado(self) -> bool:
        return self.verificador.aprobadores is not None and self.verificador.error is None

    def _vigente(self, solicitud: str) -> Anuncio | None:
        ahora = self.reloj()
        self._purgar(ahora)
        anuncio = self._anuncios.get(solicitud)
        if anuncio is None or anuncio.vence + TOLERANCIA < ahora:
            return None
        return anuncio

    def _purgar(self, ahora: datetime) -> None:
        limite = ahora - TOLERANCIA - RETENCION
        for solicitud in [s for s, a in self._anuncios.items() if a.vence < limite]:
            del self._anuncios[solicitud]
