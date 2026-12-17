"""Publica en YouTube el próximo fragmento de "1 Cola" (uno por corrida; el cron lo llama una vez por día)."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from nucleo import CFG, abrir, avisar, subir_a_youtube


def main() -> None:
    d = abrir()
    carp = CFG["carpetas"]
    estado = d.leer_json("estado.json", {"contador": 0})
    if estado.get("subiendo"):
        avisar(f"Frené: la subida de {estado['subiendo']} quedó a medias. Revisá YouTube y borrá 'subiendo' de estado.json.")
        sys.exit(1)
    cola = [f for f in d.listar(carp["cola"]) if f["nombre"].endswith(".mp4")]
    if not cola:
        avisar("La cola de fragmentos está vacía: no hay nada para publicar hoy.")
        return
    f = cola[0]
    base = Path(f["nombre"]).stem
    meta = d.leer_json(f"{carp['cola']}/{base}.json", {"titulo": f"{CFG['serie']} {base}", "descripcion": CFG["descripcion"]})
    tmp = Path(tempfile.mkdtemp())
    try:
        video = d.bajar(f["ruta"], tmp / f["nombre"])
        estado["subiendo"] = f["nombre"]
        d.guardar_json("estado.json", estado)
        vid = subir_a_youtube(video, meta["titulo"], meta["descripcion"])
        estado.pop("subiendo")
        d.guardar_json("estado.json", estado)
        d.mover(f["ruta"], carp["publicados"])
        d.mover(f["ruta"].rsplit(".", 1)[0] + ".json", carp["publicados"])
        quedan = len(cola) - 1
        avisar(f"Publicado: {meta['titulo']} → https://youtu.be/{vid} (quedan {quedan} en cola).")
        if quedan <= CFG["avisar_cola_baja"]:
            avisar(f"Ojo: quedan solo {quedan} fragmentos en la cola. Subí otro directo a '0 Entrada'.")
    except Exception as e:
        avisar(f"Falló la publicación de {f['nombre']}: {e}")
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
