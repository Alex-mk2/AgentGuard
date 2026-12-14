"""Identidad de las personas del dashboard (SPEC-0009). Lo público del módulo.

Cada persona entra con su cuenta y su rol (`lector` o `aprobador`); su usuario queda en cada
decisión. No importa ningún módulo de dominio: solo `app.base` y `app.core` (y su línea de
comandos, `app.auditoria`, para anotar los cambios de cuentas; SPEC-0023).
"""

from app.identidad.almacen import ROLES, AlmacenPersonas, Persona, Rol
from app.identidad.almacen import AlmacenPostgres as AlmacenPersonasPostgres
from app.identidad.dependencias import (
    CABECERA_CSRF,
    COOKIE,
    SinCache,
    aprobador,
    lector,
    registrar,
    tiene_cookie,
)
from app.identidad.rutas import router
from app.identidad.servicio import Identidad

__all__ = [
    "CABECERA_CSRF",
    "COOKIE",
    "ROLES",
    "AlmacenPersonas",
    "AlmacenPersonasPostgres",
    "Identidad",
    "Persona",
    "Rol",
    "SinCache",
    "aprobador",
    "lector",
    "registrar",
    "router",
    "tiene_cookie",
]
