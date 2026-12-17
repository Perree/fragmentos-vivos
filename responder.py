"""Lee lo que tocaste en Telegram (cada pocos minutos) y lo hace: publicar ya, programar o descartar."""
from __future__ import annotations

import json

from nucleo import (CFG, abrir, avisar, cargar_estado, chat_id, fecha_libre, guardar_estado, publicar_uno, tg)


def cerrar_mensaje(msg: dict, texto: str) -> None:
    """Le saca los botones y le agrega el resultado al texto."""
    try:
        base = msg["caption"] if "caption" in msg else msg.get("text", "")
        tg("editMessageCaption", chat_id=chat_id(), message_id=msg["message_id"], caption=f"{base}\n\n{texto}",
           reply_markup=json.dumps({"inline_keyboard": []}))
    except RuntimeError as ex:
        print(f"no pude editar el mensaje: {ex}")


def aplicar(d, e: dict, accion: str, base: str, cq: dict) -> None:
    f = e["fragmentos"].setdefault(base, {})
    msg = cq["message"]
    carp = CFG["carpetas"]
    if f.get("estado") in ("publicado", "descartado"):
        tg("answerCallbackQuery", callback_query_id=cq["id"], text=f"Ya estaba: {f['estado']}")
        return
    if f.get("estado") == "aprobado" and accion != "ya":
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Ya estaba programado")
        return
    if accion == "ya":
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Publicando, dame un minuto…")
        link = publicar_uno(d, e, base)
        cerrar_mensaje(msg, f"✅ Publicado: {link}")
    elif accion == "prog":
        f.update(estado="aprobado", fecha=fecha_libre(e))
        guardar_estado(d, e)
        tg("answerCallbackQuery", callback_query_id=cq["id"], text=f"Programado para el {f['fecha']}")
        cerrar_mensaje(msg, f"🗓 Programado: sale el {f['fecha']} a las 19:07")
    elif accion == "no":
        for ext in (".mp4", ".json", "_prev.mp4"):
            try:
                d.mover(f"{d.raiz}/{carp['cola']}/{base}{ext}".lower(), carp["descartados"])
            except RuntimeError:
                pass
        f["estado"] = "descartado"
        guardar_estado(d, e)
        tg("answerCallbackQuery", callback_query_id=cq["id"], text="Descartado")
        cerrar_mensaje(msg, "🗑 Descartado (quedó en «4 Descartados»)")


def main() -> None:
    d = abrir()
    e = cargar_estado(d)
    novedades = tg("getUpdates", offset=e["offset"], timeout=0, allowed_updates=json.dumps(["callback_query"]))
    if not novedades:
        print("Nada nuevo en Telegram.")
        return
    e["offset"] = novedades[-1]["update_id"] + 1
    guardar_estado(d, e)  # primero se anota lo leído: si algo falla, no se repite una publicación
    for u in novedades:
        cq = u.get("callback_query")
        if not cq or str(cq["from"]["id"]) != chat_id():
            continue  # solo te hago caso a vos
        try:
            accion, base = cq["data"].split(":", 1)
            aplicar(d, e, accion, base, cq)
        except Exception as ex:
            avisar(f"No pude hacer «{cq.get('data')}»: {ex}")
            try:
                tg("answerCallbackQuery", callback_query_id=cq["id"], text="Falló, mirá el aviso")
            except RuntimeError:
                pass


if __name__ == "__main__":
    main()
