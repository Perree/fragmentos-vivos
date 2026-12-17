"""Publicación diaria (19:07): sube a YouTube el próximo fragmento que APROBASTE con «Programar»."""
from __future__ import annotations

import sys

from nucleo import abrir, avisar, avisar_material, cargar_estado, limpiar_vivos, publicar_uno


def main() -> None:
    d = abrir()
    e = cargar_estado(d)
    aprobados = sorted(((f["fecha"], b) for b, f in e["fragmentos"].items() if f.get("estado") == "aprobado"))
    if not aprobados:
        print("No hay ningún fragmento programado para hoy.")
        return
    _, base = aprobados[0]
    try:
        link = publicar_uno(d, e, base)
    except Exception as ex:
        avisar(f"Falló la publicación de {base}: {ex}")
        raise
    limpiar_vivos(d, e)
    avisar_material(d, e)
    quedan = len(aprobados) - 1
    avisar(f"Publicado {base}: {link} (quedan {quedan} programado{'s' if quedan != 1 else ''}).")


if __name__ == "__main__":
    main()
