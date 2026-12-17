"""Lo común: Dropbox, estado, avisos por Telegram y subida a YouTube."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import requests

API = "https://api.dropboxapi.com"
CONTENIDO = "https://content.dropboxapi.com/2"
CFG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))


class Dropbox:
    def __init__(self, raiz: str):
        self.raiz = raiz.rstrip("/")
        r = requests.post(f"{API}/oauth2/token", timeout=30, data={
            "grant_type": "refresh_token", "refresh_token": os.environ["DROPBOX_REFRESH_TOKEN"],
            "client_id": os.environ["DROPBOX_APP_KEY"], "client_secret": os.environ["DROPBOX_APP_SECRET"]})
        r.raise_for_status()
        self.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _rpc(self, ruta: str, cuerpo: dict, ok_si: str | None = None):
        r = requests.post(f"{API}/2/{ruta}", json=cuerpo, headers=self.h, timeout=60)
        if ok_si and r.status_code == 409 and ok_si in r.text:
            return None
        if not r.ok:
            raise RuntimeError(f"Dropbox {ruta}: {r.status_code} {r.text[:300]}")
        return r.json()

    def crear(self, carpeta: str) -> None:
        self._rpc("files/create_folder_v2", {"path": f"{self.raiz}/{carpeta}"}, ok_si="conflict")

    def listar(self, carpeta: str) -> list[dict]:
        j = self._rpc("files/list_folder", {"path": f"{self.raiz}/{carpeta}"})
        e = j["entries"]
        while j["has_more"]:
            j = self._rpc("files/list_folder/continue", {"cursor": j["cursor"]})
            e += j["entries"]
        return sorted(({"nombre": x["name"], "ruta": x["path_lower"], "tam": x.get("size", 0)}
                       for x in e if x[".tag"] == "file"), key=lambda x: x["nombre"])

    def bajar(self, ruta: str, destino: Path) -> Path:
        with requests.post(f"{CONTENIDO}/files/download", stream=True, timeout=(30, 900),
                           headers={**self.h, "Dropbox-API-Arg": json.dumps({"path": ruta})}) as r:
            r.raise_for_status()
            with open(destino, "wb") as f:
                for t in r.iter_content(1 << 20):
                    f.write(t)
        return destino

    def subir(self, archivo: Path, carpeta: str, nombre: str | None = None) -> None:
        destino = "/".join(x for x in (self.raiz, carpeta, nombre or archivo.name) if x)
        arg = lambda extra: {**self.h, "Content-Type": "application/octet-stream", "Dropbox-API-Arg": json.dumps(extra)}
        trozo = 32 << 20
        with open(archivo, "rb") as f:
            r = requests.post(f"{CONTENIDO}/files/upload_session/start", headers=arg({"close": False}),
                              data=f.read(trozo), timeout=(30, 600))
            r.raise_for_status()
            sid, pos = r.json()["session_id"], min(trozo, archivo.stat().st_size)
            while True:
                datos = f.read(trozo)
                cur = {"session_id": sid, "offset": pos}
                if len(datos) < trozo:  # último trozo
                    r = requests.post(f"{CONTENIDO}/files/upload_session/finish", timeout=(30, 600), data=datos,
                                      headers=arg({"cursor": cur, "commit": {"path": destino, "mode": "overwrite"}}))
                    r.raise_for_status()
                    return
                r = requests.post(f"{CONTENIDO}/files/upload_session/append_v2", timeout=(30, 600), data=datos,
                                  headers=arg({"cursor": cur, "close": False}))
                r.raise_for_status()
                pos += len(datos)

    def eliminar(self, ruta: str) -> None:
        """Lo manda a «Archivos eliminados» de Dropbox (se puede recuperar), no lo borra para siempre."""
        self._rpc("files/delete_v2", {"path": ruta})

    def mover(self, ruta: str, carpeta: str) -> None:
        self._rpc("files/move_v2", {"from_path": ruta, "to_path": f"{self.raiz}/{carpeta}/{Path(ruta).name}",
                                    "autorename": True})

    def leer_json(self, nombre: str, defecto):
        r = requests.post(f"{CONTENIDO}/files/download", headers={
            **self.h, "Dropbox-API-Arg": json.dumps({"path": f"{self.raiz}/{nombre}"})}, timeout=60)
        if r.status_code == 409:
            return defecto
        r.raise_for_status()
        return r.json()

    def guardar_json(self, nombre: str, datos) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=1)
        self.subir(Path(f.name), "", nombre)
        os.unlink(f.name)


def abrir() -> Dropbox:
    d = Dropbox(CFG["raiz_dropbox"])
    d._rpc("files/create_folder_v2", {"path": d.raiz}, ok_si="conflict")
    for c in CFG["carpetas"].values():
        d.crear(c)
    return d


def avisar(texto: str) -> None:
    token, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    print(texto)
    if not (token and chat):
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=30,
                      data={"chat_id": chat, "text": texto})
    except requests.RequestException as e:
        print(f"no pude mandar el Telegram ({type(e).__name__})")


def subir_a_youtube(ruta: Path, titulo: str, descripcion: str) -> str:
    r = requests.post("https://oauth2.googleapis.com/token", timeout=30, data={
        "client_id": os.environ["GOOGLE_CLIENT_ID"], "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": os.environ["GOOGLE_REFRESH_TOKEN"], "grant_type": "refresh_token"})
    if not r.ok:
        raise RuntimeError(f"Google rechazó el permiso ({r.status_code}): hay que conectar YouTube de nuevo")
    access = r.json()["access_token"]
    tam = ruta.stat().st_size
    cuerpo = {"snippet": {"title": titulo[:100], "description": descripcion, "categoryId": CFG["categoria_youtube"]},
              "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos", timeout=60, json=cuerpo,
                      params={"uploadType": "resumable", "part": "snippet,status"},
                      headers={"Authorization": f"Bearer {access}", "X-Upload-Content-Type": "video/mp4",
                               "X-Upload-Content-Length": str(tam)})
    if not r.ok:
        raise RuntimeError(f"YouTube {r.status_code}: {r.text[:300]}")
    with open(ruta, "rb") as f:
        r = requests.put(r.headers["Location"], data=f, timeout=(30, 3600),
                         headers={"Content-Type": "video/mp4", "Content-Length": str(tam)})
    if r.status_code not in (200, 201):
        raise RuntimeError(f"YouTube respondió {r.status_code} al subir")
    return r.json()["id"]


# ---------------------------------------------------------------- Telegram interactivo y estado por fragmento
import datetime as _dt
from zoneinfo import ZoneInfo

ZONA = ZoneInfo("America/Argentina/Buenos_Aires")
HORA_PUBLICACION = _dt.time(19, 7)


def tg(metodo: str, archivo: Path | None = None, **datos) -> dict:
    token = os.environ["TELEGRAM_TOKEN"]
    files = {"video": open(archivo, "rb")} if archivo else None
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", data=datos, files=files, timeout=120)
    finally:
        if files:
            files["video"].close()
    j = r.json()
    if not j.get("ok"):
        raise RuntimeError(f"Telegram {metodo}: {j.get('description')}")
    return j["result"]


def chat_id() -> str:
    return os.environ["TELEGRAM_CHAT_ID"]


def cargar_estado(d: Dropbox) -> dict:
    e = d.leer_json("estado.json", {})
    e.setdefault("contador", 0)
    e.setdefault("offset", 0)
    e.setdefault("fragmentos", {})
    return e


def guardar_estado(d: Dropbox, e: dict) -> None:
    d.guardar_json("estado.json", e)


def ahora() -> _dt.datetime:
    return _dt.datetime.now(ZONA)


def fecha_libre(e: dict) -> str:
    """Primer día (19:07) sin nada programado: hoy si todavía no pasó la hora, si no mañana."""
    ocupadas = {f["fecha"] for f in e["fragmentos"].values() if f.get("estado") == "aprobado"}
    dia = ahora().date()
    if ahora().time() >= HORA_PUBLICACION:
        dia += _dt.timedelta(days=1)
    while dia.isoformat() in ocupadas:
        dia += _dt.timedelta(days=1)
    return dia.isoformat()


def bases_en_cola(d: Dropbox) -> list[str]:
    return [Path(f["nombre"]).stem for f in d.listar(CFG["carpetas"]["cola"])
            if f["nombre"].endswith(".mp4") and not f["nombre"].endswith("_prev.mp4")]


def publicar_uno(d: Dropbox, e: dict, base: str) -> str:
    """Sube a YouTube el fragmento `base` de la cola y lo pasa a Publicados. Devuelve el link."""
    import shutil
    import tempfile
    carp = CFG["carpetas"]
    ruta = f"{d.raiz}/{carp['cola']}/{base}".lower()
    if e.get("subiendo"):
        raise RuntimeError(f"la subida de {e['subiendo']} quedó a medias: revisá YouTube y borrá 'subiendo' de estado.json")
    meta = d.leer_json(f"{carp['cola']}/{base}.json", {"titulo": f"{CFG['serie']} {base}", "descripcion": CFG["descripcion"]})
    tmp = Path(tempfile.mkdtemp())
    try:
        video = d.bajar(ruta + ".mp4", tmp / f"{base}.mp4")
        e["subiendo"] = base
        guardar_estado(d, e)
        titulo = e["fragmentos"].get(base, {}).get("titulo") or meta["titulo"]
        vid = subir_a_youtube(video, titulo, meta["descripcion"])
        e.pop("subiendo")
        f = e["fragmentos"].setdefault(base, {})
        f.update(estado="publicado", video=vid, publicado=ahora().isoformat(timespec="minutes"))
        guardar_estado(d, e)
        for ext in (".mp4", ".json", "_prev.mp4"):
            try:
                d.mover(ruta + ext, carp["publicados"])
            except RuntimeError:
                pass
        return f"https://youtu.be/{vid}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- títulos, teclado y texto del mensaje
# Un "tema" por directo: todos sus fragmentos salen como «<tema> – Parte N». Los temas elegidos quedan en el historial.
import re as _re

_PARTE = _re.compile(r"\s*[–—-]\s*Parte\s+\d+\s*$", _re.I)
HISTORIAL = "historial_titulos.json"


def quitar_parte(t: str) -> str:
    return _PARTE.sub("", t).strip()


def meta_de(d: Dropbox, base: str) -> dict | None:
    """El .json de un fragmento, esté en la cola, publicado o descartado."""
    for c in ("cola", "publicados", "descartados"):
        m = d.leer_json(f"{CFG['carpetas'][c]}/{base}.json", None)
        if m:
            return m
    return None


def partes_de(e: dict, origen: str) -> list[str]:
    return sorted(b for b, f in e["fragmentos"].items() if f.get("origen") == origen)


def titulo_de_parte(e: dict, origen: str, base: str, tema: str) -> str:
    bs = partes_de(e, origen)
    if len(bs) < 2 or base not in bs:
        return tema[:100]
    suf = f" – Parte {bs.index(base) + 1}"
    return tema[:100 - len(suf)] + suf


def fijar_tema(d: Dropbox, e: dict, origen: str, tema: str) -> list[str]:
    """El directo queda con este tema: se lo pongo a todos sus fragmentos sin publicar y lo anoto en el historial."""
    tema = quitar_parte(tema)[:90]
    e.setdefault("directos", {})[origen] = {"tema": tema}
    cambiados = []
    for b in partes_de(e, origen):
        f = e["fragmentos"][b]
        if f.get("estado") not in ("publicado", "descartado"):
            f["titulo"] = titulo_de_parte(e, origen, b, tema)
            cambiados.append(b)
    h = [x for x in d.leer_json(HISTORIAL, []) if x.get("origen") != origen]
    h.append({"tema": tema, "origen": origen, "fecha": ahora().date().isoformat()})
    d.guardar_json(HISTORIAL, h[-200:])
    return cambiados


def asegurar_origen(d: Dropbox, e: dict) -> None:
    """Completa de qué directo es cada fragmento y aprende de los títulos que ya elegiste."""
    e.setdefault("directos", {})
    for b in set(e["fragmentos"]) | set(bases_en_cola(d)):
        f = e["fragmentos"].setdefault(b, {})
        if "origen" not in f:
            m = meta_de(d, b)
            if m:
                f["origen"], f["desde_s"] = m.get("origen"), m.get("desde_s", 0)
    for b, f in sorted(e["fragmentos"].items()):
        o = f.get("origen")
        if o and f.get("titulo") and o not in e["directos"]:
            fijar_tema(d, e, o, f["titulo"])


def opciones_titulo(meta: dict, base: str, e: dict, historial: list[dict]) -> list[str]:
    """Hasta 3 títulos: primero los temas tuyos (el de este directo y los últimos que usaste), después plantillas."""
    import re
    origen = meta.get("origen", "")
    temas: list[str] = []
    actual = e.get("directos", {}).get(origen, {}).get("tema")
    if actual:
        temas.append(actual)
    for h in reversed(historial):
        if h["tema"] not in temas and len(temas) < 2:
            temas.append(h["tema"])
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", origen)
    datos = {"serie": CFG["serie"], "fecha": f"{m.group(3)}/{m.group(2)}" if m else "",
             "clave": (meta.get("clave") or "").capitalize()}
    for p in CFG["plantillas_titulo"]:
        if ("{clave}" in p and not datos["clave"]) or ("{fecha}" in p and not datos["fecha"]):
            continue
        temas.append(p.format(**datos))
    salida: list[str] = []
    for t in temas:
        titulo = titulo_de_parte(e, origen, base, t)
        if titulo not in salida:
            salida.append(titulo)
    return salida[:3]


def teclado(base: str, n_opciones: int) -> str:
    fila_titulos = [{"text": f"📝 {i + 1}", "callback_data": f"t{i + 1}:{base}"} for i in range(n_opciones)]
    fila_titulos.append({"text": "✏️ Escribir el mío", "callback_data": f"tm:{base}"})
    return json.dumps({"inline_keyboard": [fila_titulos, [
        {"text": "▶️ Publicar ya", "callback_data": f"ya:{base}"},
        {"text": "🗓 Programar", "callback_data": f"prog:{base}"},
        {"text": "🗑 Descartar", "callback_data": f"no:{base}"}]]})


def texto_mensaje(meta: dict, f: dict) -> str:
    seg = meta.get("hasta_s", 0) - meta.get("desde_s", 0)
    lineas = [f"Título: {f.get('titulo') or meta['titulo']}", ""]
    if f.get("opciones"):
        lineas += ["Opciones (tocá 1, 2 o 3):"] + [f"{i + 1}) {t}" for i, t in enumerate(f["opciones"])] + [""]
    lineas.append(f"Duración {seg // 60}:{seg % 60:02d} · del vivo {meta.get('origen', '?')} "
                  f"({meta.get('desde_s', 0) // 60} a {meta.get('hasta_s', 0) // 60} min)")
    if meta.get("habla"):
        lineas.append(f"Se escucha: «{meta['habla'][:150]}»")
    return "\n".join(lineas)[:1000]


def limpiar_vivos(d: Dropbox, e: dict) -> None:
    """Borra de Dropbox los directos ya usados: los que tienen todos sus fragmentos publicados o descartados."""
    if CFG.get("borrar_vivos") != "al_terminar":
        return
    try:
        guardados = {f["nombre"]: f for f in d.listar(CFG["carpetas"]["procesados"])}
        for origen in sorted({f.get("origen") for f in e["fragmentos"].values() if f.get("origen")}):
            if origen not in guardados:
                continue
            estados = [f.get("estado") for f in e["fragmentos"].values() if f.get("origen") == origen]
            if all(x in ("publicado", "descartado") for x in estados):
                d.eliminar(guardados[origen]["ruta"])
                avisar(f"Borré de Dropbox el directo «{origen}» ({guardados[origen]['tam'] / 1e9:.1f} GB): "
                       f"ya se usaron sus {len(estados)} fragmentos. Queda unos días en «Archivos eliminados» de Dropbox por si lo necesitás.")
    except Exception as ex:  # limpiar es secundario: nunca debe frenar la publicación
        print(f"No pude limpiar los directos usados: {ex}")


VIDEO_EXT = {".mp4", ".mkv", ".mov", ".flv", ".ts", ".webm"}


def avisar_material(d: Dropbox, e: dict) -> None:
    """Te avisa por Telegram cuando se acaba el material: sin directos esperando y con pocos fragmentos (o ninguno).
    Una vez por día como mucho, y mientras siga la situación."""
    try:
        esperando = [f for f in d.listar(CFG["carpetas"]["entrada"]) if Path(f["nombre"]).suffix.lower() in VIDEO_EXT]
        n = len(bases_en_cola(d))
        hoy = ahora().date().isoformat()
        if esperando or n > CFG["avisar_cola_baja"]:
            e.pop("aviso_material", None)  # hay material de sobra: se reinicia el aviso
            return
        nivel = "cero" if n == 0 else "bajo"
        if e.get("aviso_material") == {"nivel": nivel, "fecha": hoy}:
            return  # ya te avisé hoy
        if nivel == "cero":
            avisar("🚨 Se acabó el material: no quedan directos en «0 Entrada» ni fragmentos en la cola. "
                   "Desde mañana no sale nada. Subí un directo a Dropbox → Fragmentos de vivos → 0 Entrada.")
        else:
            avisar(f"⚠️ Te quedan {n} fragmento{'s' if n != 1 else ''} (alcanzan para unos {n} día{'s' if n != 1 else ''}) "
                   f"y no hay ningún directo esperando en «0 Entrada». Subí otro para no quedarte sin contenido.")
        e["aviso_material"] = {"nivel": nivel, "fecha": hoy}
        guardar_estado(d, e)
    except Exception as ex:  # un aviso nunca debe frenar lo demás
        print(f"No pude revisar el material: {ex}")
