"""Todos los días el bot te manda por Telegram los fragmentos nuevos, con una vista previa y botones:
Publicar ya / Programar / Descartar. Lo que elijas lo atiende responder.py."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from nucleo import CFG, abrir, ahora, bases_en_cola, cargar_estado, chat_id, guardar_estado, tg


def minutos(meta: dict) -> str:
    seg = meta.get("hasta_s", 0) - meta.get("desde_s", 0)
    return f"{seg // 60}:{seg % 60:02d}"


def vista_previa(d, base: str, tmp: Path) -> Path:
    """Clip corto (del medio del fragmento) para ver de qué trata sin bajar el video entero."""
    carp = CFG["carpetas"]
    prev = f"{d.raiz}/{carp['cola']}/{base}_prev.mp4".lower()
    destino = tmp / f"{base}_prev.mp4"
    try:
        return d.bajar(prev, destino)
    except Exception:
        pass
    completo = d.bajar(f"{d.raiz}/{carp['cola']}/{base}.mp4".lower(), tmp / f"{base}.mp4")
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                str(completo)], capture_output=True, text=True, check=True).stdout)
    n = CFG["preview_segundos"]
    ini = max(0.0, dur / 2 - n / 2)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{ini:.1f}", "-i", str(completo), "-t", str(n),
                    "-vf", "scale=-2:360", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-c:a", "aac",
                    "-b:a", "64k", "-movflags", "+faststart", str(destino)], check=True)
    d.subir(destino, carp["cola"])
    completo.unlink()
    return destino


def main() -> None:
    d = abrir()
    e = cargar_estado(d)
    hoy = ahora().date().isoformat()
    bases = bases_en_cola(d)
    for b in bases:  # los que se propusieron otro día y no se contestaron vuelven a quedar como nuevos
        f = e["fragmentos"].get(b, {})
        if f.get("estado") == "propuesto" and f.get("propuesto_el") != hoy:
            f["estado"] = "nuevo"
    nuevos = [b for b in bases if e["fragmentos"].get(b, {}).get("estado", "nuevo") == "nuevo"]
    programados = sorted((f for f in e["fragmentos"].values() if f.get("estado") == "aprobado"), key=lambda f: f["fecha"])
    elegidos = nuevos[:CFG["propuestas_por_dia"]]

    cabecera = []
    if elegidos:
        cabecera.append(f"Armé {len(nuevos)} fragmento{'s' if len(nuevos) != 1 else ''} nuevo{'s' if len(nuevos) != 1 else ''}; "
                        f"te muestro {len(elegidos)}.")
    else:
        cabecera.append("Hoy no tengo fragmentos nuevos para mostrarte.")
    if programados:
        cabecera.append(f"Programados: {len(programados)} (el próximo sale el {programados[0]['fecha']} a las 19:07).")
    else:
        cabecera.append("No hay nada programado.")
    if len(nuevos) + len(programados) <= CFG["avisar_cola_baja"]:
        cabecera.append("Se está acabando el material: subí otro directo a «0 Entrada».")
    tg("sendMessage", chat_id=chat_id(), text="\n".join(cabecera))

    tmp = Path(tempfile.mkdtemp())
    try:
        for b in elegidos:
            meta = d.leer_json(f"{CFG['carpetas']['cola']}/{b}.json", {"titulo": b})
            clip = vista_previa(d, b, tmp)
            botones = {"inline_keyboard": [[{"text": "▶️ Publicar ya", "callback_data": f"ya:{b}"},
                                            {"text": "🗓 Programar", "callback_data": f"prog:{b}"},
                                            {"text": "🗑 Descartar", "callback_data": f"no:{b}"}]]}
            texto = f"{meta['titulo']}\nDuración: {minutos(meta)} · del vivo {meta.get('origen', '?')} " \
                    f"({meta.get('desde_s', 0) // 60} a {meta.get('hasta_s', 0) // 60} min)\n(vista previa de {CFG['preview_segundos']} s)"
            m = tg("sendVideo", archivo=clip, chat_id=chat_id(), caption=texto, reply_markup=json.dumps(botones),
                   supports_streaming="true")
            e["fragmentos"][b] = {"estado": "propuesto", "propuesto_el": hoy, "msg": m["message_id"]}
            guardar_estado(d, e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    guardar_estado(d, e)


if __name__ == "__main__":
    main()
