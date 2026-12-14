# Política de seguridad

## Cómo reportar una falla

**No abras un issue ni un PR público.** Usa el reporte privado de GitHub: pestaña **Security** →
[**Report a vulnerability**](https://github.com/Alex-mk2/AgentGuard/security/advisories/new).

Incluye:

- el commit o la etiqueta de la imagen que probaste;
- los pasos para reproducirlo, con la configuración que haga falta;
- qué logra un atacante con la falla;
- si la tienes, una idea de arreglo.

No incluyas secretos ni datos reales.

## Qué esperar

Es un proyecto mantenido por una persona: no hay plazos garantizados ni recompensas. Se confirma la
recepción y los detalles se publican después de que el arreglo esté en `main`.

## Versiones con soporte

Solo `main` y la imagen que se publica de ella (`ghcr.io/alex-mk2/agentguard:main`).

## Qué interesa especialmente

- Que un secreto llegue al modelo, a una respuesta o a un log.
- Salir hacia un destino no permitido o hacia una red interna.
- Ejecutar una acción con efecto desde una sesión contaminada sin aprobación, reutilizar un boleto o
  saltarse la firma de quien aprueba.
- Entrar al dashboard sin cuenta o pasar de `lector` a `aprobador`.

## Fuera de alcance

Los límites ya descritos en [Estado y límites](README.md#estado-y-límites) y la configuración de
desarrollo de `docker-compose.yml`. Prueba solo contra instalaciones tuyas.
