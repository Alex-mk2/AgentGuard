"""Los secretos del broker desde un gestor externo: Vault u OpenBao (SPEC-0011).

`FuenteVault` cumple `FuenteSecretos` sin cambiarla (RF-01) y `FuenteRotativa`:
- **Lectura** (P-01): KV v2 (`GET /v1/<mount>/data/<ruta>`, clave dentro de `data.data`), con
  caché por secreto de `ttl_s`. Una sola lectura por secreto a la vez (las demás la esperan), y
  tras una falla ese secreto espera 5 s antes de volver a pedirse (E10).
- **Falla cerrado** (E8, D-03): si la caché venció y la relectura falla, el valor se borra y la
  acción responde `503`. Nunca se usa un valor vencido.
- **Identidad** (P-04): AppRole (`role_id` y `secret_id`), y un token del gestor que vive solo en
  memoria. Una tarea de fondo lo renueva a los 2/3 de su vida, vuelve a hacer login si no puede
  (esperando 1, 2, 4… hasta 60 s) y reintenta los secretos que no se pudieron leer.
- **Sin filtraciones** (E4): ni los logs, ni los errores, ni el `repr`, ni el estado traen un
  valor, el token, el `secret_id` ni las rutas del gestor. El canal es `ClienteInterno` (P-02).
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pydantic import SecretStr

from app.egresos import CanalCaido, ClienteInterno, TransporteInterno, validar_url
from app.secretos.canal import EstadoFuente
from app.secretos.config_vault import ConfiguracionVault, ConfiguracionVaultInvalida
from app.secretos.fuentes import MINIMO_CARACTERES

logger = logging.getLogger("agentguard.secretos.vault")

VARIABLE_ROLE_ID = "AGENTGUARD_VAULT_ROLE_ID"
# B105: es el nombre de la variable de entorno, no un valor.
VARIABLE_SECRET_ID = "AGENTGUARD_VAULT_SECRET_ID"  # nosec B105
MAX_CREDENCIAL = 512
MAX_BYTES = 64 * 1024  # una respuesta KV o de login no necesita más
TIMEOUT_S = 5.0
ESPERA_TRAS_FALLA_S = 5.0  # E10
ESPERA_LOGIN_MAX_S = 60.0  # caso borde: secret_id vencido
REINTENTO_FALTANTES_S = 30.0  # E7: los no leídos se reintentan solos
SIN_VENCIMIENTO_S = 300.0  # token sin vencimiento: solo se revisan los faltantes

NO_RESPONDE = "el gestor no responde"
SIN_ACCESO = "sin acceso al gestor"


def leer_credenciales(entorno: Mapping[str, str]) -> tuple[SecretStr, SecretStr]:
    """`role_id` y `secret_id`, retirados del entorno si se puede (como los secretos). Los
    `_FILE` ya los resolvió `app.arranque`. Los errores nombran solo las variables."""
    variables = (VARIABLE_ROLE_ID, VARIABLE_SECRET_ID)
    valores = [entorno.get(variable, "") for variable in variables]
    if isinstance(entorno, MutableMapping):
        for variable in variables:  # las dos, aunque una sea inválida
            entorno.pop(variable, None)
    for variable, valor in zip(variables, valores, strict=True):
        if not valor or len(valor) > MAX_CREDENCIAL or "\n" in valor or "\r" in valor:
            raise ConfiguracionVaultInvalida(f"{variable} falta o no es válido")
    return SecretStr(valores[0]), SecretStr(valores[1])


@dataclass
class _Entrada:
    valor: SecretStr | None = None
    leido_en: float | None = None  # reloj monotónico
    leido_utc: datetime | None = None
    fallo_en: float | None = None
    candado: asyncio.Lock = field(default_factory=asyncio.Lock)


class FuenteVault:
    def __init__(
        self,
        config: ConfiguracionVault,
        declarados: frozenset[str],
        role_id: SecretStr,
        secret_id: SecretStr,
        transporte: TransporteInterno | None = None,
        http_local: bool = False,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        url = validar_url(config.url, "vault.url", solo_https=True, http_permitido=http_local)
        self._canal = ClienteInterno(
            url, None, transporte, max_bytes=MAX_BYTES, ca=config.ca, validada=True
        )
        self._config = config
        self._role_id, self._secret_id = role_id, secret_id
        self._reloj = reloj
        self._entradas = {nombre: _Entrada() for nombre in sorted(declarados)}
        self.version = 0
        self.alcanzable: bool | None = None
        self.error: str | None = None
        self._token: SecretStr | None = None
        self._vida_s = 0.0
        self._renovable = False
        self._renovar_en: float | None = None
        self._espera_login = 1.0
        self._despertar: asyncio.Event | None = None
        self._tarea: asyncio.Task[None] | None = None
        self.ignorados: list[str] = []  # E1: los fija el broker
        for nombre in config.sobrantes(declarados):
            logger.warning("vault.rutas trae «%s», que ninguna acción usa", nombre)

    # --- FuenteSecretos ---

    async def obtener(self, nombre: str) -> SecretStr | None:
        entrada = self._entradas.get(nombre)
        if entrada is None:
            return None
        valor = self._vigente(entrada)
        if valor is not None or self._esperando(entrada):
            return valor
        async with entrada.candado:
            # Si otra lectura terminó mientras se esperaba el candado, se usa la suya.
            valor = self._vigente(entrada)
            if valor is not None or self._esperando(entrada):
                return valor
            return await self._leer(nombre, entrada)

    def nombres(self) -> frozenset[str]:
        """Los declarados con la última lectura correcta (vigente o por renovar)."""
        return frozenset(n for n, e in self._entradas.items() if e.valor is not None)

    # --- FuenteRotativa ---

    def en_cache(self, nombre: str) -> SecretStr | None:
        entrada = self._entradas.get(nombre)
        return entrada.valor if entrada else None

    # --- Ciclo de vida ---

    async def iniciar(self) -> None:
        """E7: login y lectura de todos antes de la primera petición. Si el gestor no responde,
        el broker arranca igual, sin secretos, y la tarea de fondo reintenta."""
        self._despertar = asyncio.Event()
        espera = await self.ciclo()
        self._tarea = asyncio.create_task(self._mantener(espera), name="vault-renovacion")

    async def cerrar(self) -> None:
        if self._tarea is not None:
            self._tarea.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._tarea
            self._tarea = None
        await self._canal.cerrar()

    async def ciclo(self) -> float:
        """Una vuelta de la tarea de fondo: asegura el token, reintenta los secretos que faltan y
        devuelve cuántos segundos esperar hasta la próxima."""
        if self._token is None:
            if not await self._login():
                espera = self._espera_login
                self._espera_login = min(espera * 2, ESPERA_LOGIN_MAX_S)
                return espera
            self._espera_login = 1.0
        elif self._renovar_en is not None and self._reloj() >= self._renovar_en:
            if not (self._renovable and await self._renovar()):
                self._token = None
                return 0.0  # login ya, en la próxima vuelta
        for nombre, entrada in self._entradas.items():
            if entrada.valor is None:
                await self.obtener(nombre)
        if self._renovar_en is None:
            espera = SIN_VENCIMIENTO_S
        else:
            espera = max(0.0, self._renovar_en - self._reloj())
        if any(e.valor is None for e in self._entradas.values()):
            espera = min(espera, REINTENTO_FALTANTES_S)
        return espera

    async def _mantener(self, espera: float) -> None:
        despertar = self._despertar or asyncio.Event()  # lo crea iniciar()
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(despertar.wait(), espera)
            despertar.clear()
            try:
                espera = await self.ciclo()
            except Exception:  # la tarea no puede morir: sin ella, el token vence y no vuelve
                logger.exception("Falla inesperada en la renovación del gestor")
                espera = ESPERA_LOGIN_MAX_S

    # --- Gestor ---

    async def _login(self) -> bool:
        cuerpo = {
            "role_id": self._role_id.get_secret_value(),
            "secret_id": self._secret_id.get_secret_value(),
        }
        respuesta = await self._pedir("POST", "/v1/auth/approle/login", cuerpo)
        if respuesta is None:
            return False
        if not self._tomar_token(respuesta):
            self._token = None
            self.error = SIN_ACCESO
            logger.warning("El broker no pudo entrar al gestor (AppRole)")
            return False
        self.error = None
        return True

    async def _renovar(self) -> bool:
        respuesta = await self._pedir("POST", "/v1/auth/token/renew-self", {}, con_token=True)
        return respuesta is not None and self._tomar_token(respuesta)

    def _tomar_token(self, respuesta: tuple[int, Any]) -> bool:
        estado, datos = respuesta
        auth = datos.get("auth") if estado == 200 and isinstance(datos, dict) else None
        token = auth.get("client_token") if isinstance(auth, dict) else None
        if not isinstance(auth, dict) or not isinstance(token, str) or not token:
            return False
        vida = auth.get("lease_duration")
        self._token = SecretStr(token)
        self._vida_s = float(vida) if isinstance(vida, int) and vida > 0 else 0.0
        self._renovable = auth.get("renewable") is True
        self._renovar_en = self._reloj() + self._vida_s * 2 / 3 if self._vida_s else None
        return True

    async def _leer(self, nombre: str, entrada: _Entrada) -> SecretStr | None:
        if self._token is None:
            return self._fallo(entrada)
        ruta = self._config.ruta(nombre)
        respuesta = await self._pedir(
            "GET", f"/v1/{self._config.mount}/data/{ruta.ruta}", con_token=True
        )
        if respuesta is None:
            return self._fallo(entrada)
        estado, datos = respuesta
        if estado == 403:
            # Token revocado o política sin lectura: se despierta a la tarea para volver a entrar.
            self._token = None
            if self._despertar is not None:
                self._despertar.set()
            logger.warning("El gestor negó la lectura de «%s»", nombre)
            return self._fallo(entrada)
        valor = _valor_kv(datos, ruta.clave) if estado == 200 else None
        if valor is None:
            logger.warning("El secreto «%s» no está en el gestor", nombre)
            return self._fallo(entrada)
        if len(valor) < MINIMO_CARACTERES or "\r" in valor or "\n" in valor:
            logger.warning("Se ignora «%s» del gestor: muy corto o con saltos de línea", nombre)
            return self._fallo(entrada)
        if entrada.valor is None or entrada.valor.get_secret_value() != valor:
            self.version += 1  # P-05: el ejecutor suma sus variantes al DLP
        entrada.valor = SecretStr(valor)
        entrada.leido_en = self._reloj()
        entrada.leido_utc = datetime.now(UTC)
        entrada.fallo_en = None
        return entrada.valor

    async def _pedir(
        self, metodo: str, ruta: str, cuerpo: Any = None, con_token: bool = False
    ) -> tuple[int, Any] | None:
        cabeceras = None
        if con_token:
            if self._token is None:
                return None
            cabeceras = {"X-Vault-Token": self._token.get_secret_value()}
        try:
            respuesta = await self._canal.pedir(metodo, ruta, cuerpo, TIMEOUT_S, cabeceras)
        except CanalCaido:
            self.alcanzable = False
            self.error = NO_RESPONDE
            return None
        self.alcanzable = True
        if self.error == NO_RESPONDE:
            self.error = None
        return respuesta.estado, respuesta.datos

    # --- Caché ---

    def _vigente(self, entrada: _Entrada) -> SecretStr | None:
        if entrada.valor is None or entrada.leido_en is None:
            return None
        if self._reloj() - entrada.leido_en < self._config.ttl_s:
            return entrada.valor
        return None

    def _esperando(self, entrada: _Entrada) -> bool:
        return (
            entrada.fallo_en is not None and self._reloj() - entrada.fallo_en < ESPERA_TRAS_FALLA_S
        )

    def _fallo(self, entrada: _Entrada) -> SecretStr | None:
        entrada.valor = None  # D-03: nunca un valor vencido
        entrada.fallo_en = self._reloj()
        return None

    # --- Estado ---

    def estado(self) -> EstadoFuente:
        return EstadoFuente(
            tipo="vault",
            alcanzable=self.alcanzable,
            error=self.error,
            lecturas={
                nombre: e.leido_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
                for nombre, e in self._entradas.items()
                if e.leido_utc is not None
            },
            no_leidos=[n for n, e in self._entradas.items() if e.valor is None],
            ignorados=self.ignorados,
        )

    def __repr__(self) -> str:
        return f"FuenteVault(nombres={sorted(self.nombres())})"


def _valor_kv(datos: Any, clave: str) -> str | None:
    """KV v2: `{"data": {"data": {clave: valor}, "metadata": {...}}}`."""
    if not isinstance(datos, dict):
        return None
    interno = datos.get("data")
    valores = interno.get("data") if isinstance(interno, dict) else None
    valor = valores.get(clave) if isinstance(valores, dict) else None
    return valor if isinstance(valor, str) and valor else None


class FuenteSinGestor:
    """`SECRETOS_FUENTE=vault` con la configuración o las credenciales inválidas: el broker arranca
    sin secretos y con el motivo en el estado. Nunca cae a la fuente de entorno (P-03)."""

    version = 0

    def __init__(self, motivo: str) -> None:
        self.motivo = motivo
        self.ignorados: list[str] = []

    async def obtener(self, nombre: str) -> SecretStr | None:
        return None

    def nombres(self) -> frozenset[str]:
        return frozenset()

    def en_cache(self, nombre: str) -> SecretStr | None:
        return None

    async def iniciar(self) -> None:
        return None

    async def cerrar(self) -> None:
        return None

    def estado(self) -> EstadoFuente:
        return EstadoFuente(
            tipo="vault", alcanzable=None, error=self.motivo, ignorados=self.ignorados
        )

    def __repr__(self) -> str:
        return "FuenteSinGestor()"
