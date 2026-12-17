"""Toma un directo de "0 Entrada", lo corta en fragmentos de hasta 15 min y los deja en "1 Cola".

Sin IA para decidir: cortes en silencios (ffmpeg), descarta tramos muertos, título por plantilla.
Whisper (opcional) solo sirve para sumarle al título una palabra clave de la lista de config.json.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

from nucleo import CFG, abrir, avisar

C = CFG["corte"]
EXT = {".mp4", ".mkv", ".mov", ".flv", ".ts", ".webm"}


def correr(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{cmd[0]} falló: {r.stderr[-400:]}")
    return r.stderr + r.stdout


def duracion(ruta: Path) -> float:
    return float(correr(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(ruta)]).strip())


def silencios(ruta: Path) -> list[tuple[float, float]]:
    """Tramos silenciosos (inicio, fin) del audio."""
    out = correr(["ffmpeg", "-nostats", "-i", str(ruta), "-vn", "-ac", "1", "-ar", "16000",
                  "-af", f"silencedetect=noise={C['silencio_db']}dB:d={C['silencio_minimo_s']}", "-f", "null", "-"])
    ini = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", out)]
    fin = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", out)]
    res = []
    for i, a in enumerate(ini):
        res.append((max(a, 0.0), fin[i] if i < len(fin) else float("inf")))
    return res


def actividad(sil: list[tuple[float, float]], a: float, b: float) -> float:
    """Fracción del tramo [a, b] que NO es silencio."""
    mudo = sum(max(0.0, min(f, b) - max(i, a)) for i, f in sil)
    return 1 - mudo / max(b - a, 1e-9)


def planear(total: float, sil: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Partes de hasta max_segundos, cortando en el medio de un silencio cuando se puede."""
    cortes, ini = [], 0.0
    while total - ini > C["max_segundos"]:
        lo, hi = ini + C["min_segundos"], ini + C["max_segundos"]
        buenos = [(a + min(b, total)) / 2 for a, b in sil if lo <= (a + min(b, total)) / 2 <= hi]
        fin = max(buenos) if buenos else hi
        cortes.append((ini, fin))
        ini = fin
    if total - ini >= C["sobrante_minimo_segundos"]:
        cortes.append((ini, total))
    return cortes


def sin_tildes(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def palabra_clave(ruta: Path, modelo) -> tuple[str | None, str]:
    """(palabra clave más dicha o None, primeras palabras que se oyen)."""
    import numpy as np
    pcm = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(ruta), "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    audio = np.frombuffer(pcm, dtype=np.float32)  # evita el decodificador interno (av) de faster-whisper
    segs, _ = modelo.transcribe(audio, language="es", vad_filter=True)
    hablado = " ".join(s.text.strip() for s in segs).strip()
    texto = sin_tildes(hablado)
    bonita = {}  # la versión con tilde, si la lista la tiene ("melodía" y no "melodia")
    for p in CFG["palabras_clave"]:
        if sin_tildes(p) not in bonita or p != sin_tildes(p):
            bonita[sin_tildes(p)] = p
    cuenta = {}
    for p in CFG["palabras_clave"]:
        n = len(re.findall(r"\b" + re.escape(sin_tildes(p)) + r"\b", texto))
        if n:
            cuenta[sin_tildes(p)] = cuenta.get(sin_tildes(p), 0) + n
    return (bonita[max(cuenta, key=cuenta.get)] if cuenta else None), hablado[:200]


def main() -> None:
    d = abrir()
    carp = CFG["carpetas"]
    pendientes = [f for f in d.listar(carp["entrada"]) if Path(f["nombre"]).suffix.lower() in EXT]
    if not pendientes:
        print("No hay directos nuevos en la entrada.")
        return
    f = pendientes[0]  # uno por corrida; el siguiente entra en la próxima
    estado = d.leer_json("estado.json", {"contador": 0})
    tmp = Path(tempfile.mkdtemp())
    try:
        print(f"Bajando {f['nombre']} ({f['tam'] / 1e9:.1f} GB)...")
        src = d.bajar(f["ruta"], tmp / ("origen" + Path(f["nombre"]).suffix))
        total = duracion(src)
        sil = silencios(src)
        partes = planear(total, sil)
        modelo = None
        if CFG["transcribir"]:
            from faster_whisper import WhisperModel
            modelo = WhisperModel(CFG["modelo_whisper"], device="cpu", compute_type="int8")
        v = CFG["video"]
        hechos = descartados = 0
        for a, b in partes:
            if actividad(sil, a, b) < C["actividad_minima"]:
                descartados += 1
                print(f"  descarto {a:.0f}-{b:.0f}s (casi todo silencio)")
                continue
            salida = tmp / "frag.mp4"
            correr(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{a:.2f}", "-i", str(src), "-t", f"{b - a:.2f}",
                    "-vf", f"scale=-2:'min({v['alto_max']},ih)'", "-c:v", "libx264", "-preset", v["preset"],
                    "-crf", str(v["crf"]), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                    "-movflags", "+faststart", str(salida)])
            estado["contador"] += 1
            n = estado["contador"]
            clave, habla = palabra_clave(salida, modelo) if modelo else (None, "")
            titulo = f"{CFG['serie']} {n}" + (f" ({clave})" if clave else "")
            base = f"{n:04d}"
            meta = {"titulo": titulo, "descripcion": CFG["descripcion"], "origen": f["nombre"], "clave": clave, "habla": habla,
                    "desde_s": round(a), "hasta_s": round(b)}
            (tmp / f"{base}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            d.subir(salida, carp["cola"], f"{base}.mp4")
            d.subir(tmp / f"{base}.json", carp["cola"])
            d.guardar_json("estado.json", estado)  # el contador se guarda en cada fragmento
            salida.unlink()
            hechos += 1
            print(f"  listo {base}: {titulo}")
        d.mover(f["ruta"], carp["procesados"])
        avisar(f"Procesé «{f['nombre']}» ({total / 60:.0f} min): {hechos} fragmentos a la cola, {descartados} descartados. Te los muestro en el resumen de las 12.")
    except Exception as e:
        avisar(f"Falló el procesado de «{f['nombre']}»: {e}")
        raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
