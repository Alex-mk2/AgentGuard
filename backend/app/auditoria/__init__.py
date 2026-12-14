"""Historial de auditoría (SPEC-0023). Lo público del módulo.

Escucha los loggers de auditoría y guarda lo mismo que va al log. Es solo para mirar: ninguna
decisión de seguridad lo lee. No importa ningún módulo de dominio: solo `app.base` y `app.core`.
"""

from app.auditoria.almacen import AlmacenHistorial, AlmacenHistorialPostgres, Filtros
from app.auditoria.cuentas import evento_de_cuenta
from app.auditoria.modelos import Evento
from app.auditoria.rutas import crear_router
from app.auditoria.servicio import Historial

__all__ = [
    "AlmacenHistorial",
    "AlmacenHistorialPostgres",
    "Evento",
    "Filtros",
    "Historial",
    "crear_router",
    "evento_de_cuenta",
]
