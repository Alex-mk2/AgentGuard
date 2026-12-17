# SPEC-0025 — Bandeja de aprobación al día

> Estado: **aprobada** (2026-12-16, P-1 A; E7 y E16 ajustados al aprobar el plan) · Autor: Alex · Fecha: 2026-12-16

## Objetivo
Que quien aprueba vea lo que espera su decisión **sin recargar ni pulsar nada**, sin que esa
actualización le haga decidir la solicitud equivocada, y corregir dos tropiezos que aparecieron
en la demo (SPEC-0024 T12).

## Situación actual
- La bandeja se carga al abrirla. Solo se vuelve a pedir sola mientras el modelo de la segunda
  opinión no responde (SPEC-0022). Una solicitud nueva aparece en el contador del menú (cada
  30 s), pero no en la lista hasta pulsar «Actualizar».
- El tiempo que le queda a cada solicitud queda fijo en el que tenía al cargar.
- La cifra «Vencidas» suma las canceladas por sesión cerrada: tras negar una solicitud en la demo
  dice «Vencidas 1» sin que nadie haya dejado vencer nada.
- En el ingreso, la clave de 24 caracteres de la demo se copia a ciegas.
- La sesión vence a los 30 min sin uso (SPEC-0009 E3), pero cualquier consulta la renueva, también
  la automática del contador (E20). **Con una pestaña abierta, hoy solo vence a las 12 h.**

## Historias de usuario

### H1 (P1) — La bandeja se actualiza sola
- **E1.** Con la pantalla Aprobación visible, una solicitud nueva aparece en la lista en 5 s o
  menos, sin intervención.
- **E2.** El estado, las cifras, «Últimas decididas», el tiempo restante y el contador del menú
  quedan al día con la misma frecuencia. El contador y la lista no se contradicen.
- **E3.** Con la pestaña oculta la pantalla no consulta la bandeja. Al volver, la actualiza de
  inmediato.
- **E4.** La actualización es silenciosa: no muestra el esqueleto, no deshabilita botones, no
  mueve el foco ni el desplazamiento y no borra la nota que se está escribiendo.
- **E5.** Sirve igual para un `lector`.

### H2 (P1) — Actualizar no hace decidir lo que no se quería
- **E6.** Una actualización automática **no quita ni reordena tarjetas**. Las nuevas se agregan
  al final.
- **E7.** Si una solicitud en pantalla deja de estar pendiente (venció, se canceló o la decidió
  otra persona), su tarjeta se queda **igual y en su lugar**: dice qué pasó y quién donde decía
  cuánto faltaba, y sus botones, la nota y el enlace de firma quedan deshabilitados. No cambia de
  tamaño. Sale al pulsar «Actualizar» o al volver a entrar a la pantalla. *(Cambiado con el plan:
  quitar los botones encogía la tarjeta y subía la siguiente.)*
- **E8.** Una solicitud que la propia persona acaba de decidir sale de las pendientes como hoy.
- **E9.** Si una actualización falla, se conserva lo que había y la pantalla dice que puede estar
  desactualizada y desde qué hora. El aviso desaparece con la siguiente que funcione.
- **E16.** Los botones de una tarjeta que llega por una actualización automática se activan 1 s
  después de aparecer: un clic que ya iba en camino no la decide. *(Agregado con el plan.)*
- **E17.** Mientras haya una solicitud pendiente a la vista, una actualización automática no
  cambia de lugar sus botones: ni porque llega la opinión del modelo o la página de firma, ni por
  un aviso nuevo encima de la lista. *(Agregado tras la evaluación independiente.)*

### H3 (P2) — «Vencidas» cuenta solo lo que venció
- **E10.** La cifra «Vencidas» cuenta solo las solicitudes vencidas.
- **E11.** Las canceladas por sesión cerrada, si hay, se informan aparte en el detalle de esa
  cifra, sin sumarse.

### H4 (P3) — Ver la clave al ingresar
- **E12.** Junto a la clave hay un botón «Mostrar» / «Ocultar», operable con teclado y que informa
  su estado a un lector de pantalla.
- **E13.** La clave empieza oculta y vuelve a ocultarse al enviar el formulario.

## Requisitos funcionales
- **RF-01.** La actualización automática solo lee. Nunca decide, anuncia ni firma.
- **RF-02.** No hay dos actualizaciones de la bandeja a la vez, y una respuesta atrasada no
  reemplaza datos más nuevos.
- **RF-03.** Abrir un enlace del aviso (`?solicitud=`, SPEC-0021) resalta y enfoca la tarjeta una
  sola vez; las actualizaciones no repiten el desplazamiento.
- **RF-04.** La lógica nueva va en archivos sin JSX y con pruebas (`context.md` §3).
- **RF-05.** Sin dependencias nuevas en el frontend.

## Casos borde
- La sesión vence o la cuenta se desactiva mientras la pantalla está abierta → ingreso (como hoy).
- La base cae (`503`) → aviso de E9 con los datos anteriores; no se vacía la bandeja.
- Se decide una solicitud mientras hay una actualización en camino → no reaparece como pendiente.
- Aprobar da error (`409 sin_firma`, broker caído) → el mensaje sigue en la tarjeta tras las
  actualizaciones siguientes.
- Llegan muchas solicitudes juntas → se agregan al final; el anuncio a lectores de pantalla es uno,
  con la cantidad, no uno por solicitud.
- La primera carga falla → como hoy (error y sin datos); las automáticas reintentan.

## Criterios de éxito
- **CE-1.** En la demo, la solicitud del paso 3 aparece en la bandeja abierta sin tocar nada.
- **CE-2.** Con una nota a medio escribir y una solicitud anterior que vence, la nota y los botones
  de la tarjeta escrita no cambian de lugar.
- **CE-3.** Tras negar en la demo y cerrarse la sesión, «Vencidas» dice 0 y el detalle menciona
  la cancelada.
- **CE-4.** La clave de la demo se puede pegar y revisar antes de entrar.
- **CE-5.** Las 5 capas en verde.

## Supuestos
- 5 s es suficiente: una solicitud dura minutos y cada pestaña abierta suma unas 30 lecturas por
  minuto (bandeja y estado) y sus líneas en el log de acceso. Hay pocas personas aprobando.
- Basta con consultar cada cierto tiempo; no se abre una conexión permanente con el servidor.
- E2 a E4 y E6 a E8 se ven en el navegador: el proyecto no tiene pruebas de componentes, así que
  la evaluación independiente podrá probar la lógica, y la pantalla se valida a mano.

## Fuera de alcance
- El ruido del historial mientras el agente reintenta (hallazgo de SPEC-0024).
- Refresco automático en las demás pantallas y refactor de la carga repetida o de `estilos.css`.
- Sonido, notificaciones del navegador o número en el título de la pestaña.
- Cambios en cómo se decide o se firma.

## Decisiones
- **P-1 = A (2026-12-16).** Las consultas automáticas (contador del menú y bandeja) **no renuevan
  la sesión**:
  - **E14.** Una consulta marcada como automática responde igual, pero no cuenta como uso: la
    sesión vence a los 30 min sin uso aunque la pestaña siga abierta.
  - **E15.** Abrir una pantalla, pulsar un botón y decidir siguen renovando la sesión.
  - **RF-06.** La marca solo puede acortar una sesión, nunca alargarla ni saltarse una
    comprobación.
