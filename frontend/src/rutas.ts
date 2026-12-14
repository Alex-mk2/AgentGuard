// Enrutado mínimo por pathname (SPEC-0002 plan): lógica pura para probarla con node --test.

export type Pagina =
  | "estado"
  | "triada"
  | "secretos"
  | "egresos"
  | "inyeccion"
  | "aprobacion"
  | "historial"
  | "no_encontrada";

export function paginaDe(ruta: string): Pagina {
  const limpia = ruta.replace(/\/+$/, "") || "/";
  if (limpia === "/") return "estado";
  if (limpia === "/modulos/triada") return "triada";
  if (limpia === "/modulos/secretos") return "secretos";
  if (limpia === "/modulos/egresos") return "egresos";
  if (limpia === "/modulos/inyeccion") return "inyeccion";
  if (limpia === "/modulos/aprobacion") return "aprobacion";
  if (limpia === "/historial") return "historial"; // SPEC-0023: no es un módulo
  return "no_encontrada";
}
