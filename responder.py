"""Lee lo que tocaste o escribiste en Telegram (cada pocos minutos) y lo hace:
elegir un título sugerido, escribir el tuyo, publicar ya, programar o descartar."""
from __future__ import annotations

import json
import time

from nucleo import (CFG, HISTORIAL, avisar_material, limpiar_vivos, abrir, opciones_titulo, asegurar_origen, avisar, cargar_estado, chat_id, fecha_libre, fijar_tema, guardar_estado,
                    publicar_uno, quitar_parte, teclado, texto_mensaje, tg)


def refrescar(d, f: dict, base: str, msg_id: int, extra: str = "", con_botones: bool = True) -> None:
    """Reescribe el texto del mensaje del fragmento (título actual y opciones)."""
    meta = d.leer_json(f"{CFG['carpetas']['cola']}/{base}.json", {"titulo": base})
    texto = texto_mensaje(meta, f) + (f"\n\n{extra}" if extra else "")
    marcado = teclado(base, len(f.get("opciones", []))) if con_botones else json.dumps({"inline_keyboard": []})
    try:
        tg("editMessageCaption", chat_id=chat_id(), message_id=msg_id, caption=texto[:1024], reply_markup=marcado)
    except RuntimeError as ex:
        print(f"no pude editar el mensaje: {ex}")


def cerrar(d, f: dict, base: str, msg_id: int, texto: str) -> None:
    refrescar(d, f, base, msg_id, extra=texto, con_botones=False)


def responder_callback(d, e: dict, cq: dict) -> None:
    accion, base = cq["data"].split(":", 1)
    f = e["fragmentos"].setdefault(base, {})
    msg_id = cq["message"]["message_id"]
    carp = CFG["carpetas"]
    def ack(t: str) -> None:
        try:
            tg("answerCallbackQuery", callback_query_id=cq["id"], text=t)
        except RuntimeError as ex:  # el botón se tocó hace rato y Telegram ya no deja contestarlo: no importa
            print(f"ack tarde: {ex}")

    if f.get("estado") in ("publicado", "descartado"):
        ack(f"Ya estaba: {f['estado']}")
        return
    if accion in ("t1", "t2", "t3"):
        i = int(accion[1]) - 1
        if i < len(f.get("opciones", [])):
            ack("Título elegido para todo el directo")
            aplicar_tema(d, e, base, f["opciones"][i])
        return
    if accion == "tm":
        e["esperando_titulo"] = base
        guardar_estado(d, e)
        ack("Escribime el título")
        tg("sendMessage", chat_id=chat_id(), text=f"Mandame el título que querés para el fragmento {int(base)} "
           f"(escribilo y envialo como mensaje, hasta 100 caracteres).")
        return
    if f.get("estado") == "aprobado" and accion != "ya":
        ack("Ya estaba programado")
        return
    if accion == "ya":
        ack("Publicando, dame un minuto…")
        link = publicar_uno(d, e, base)
        cerrar(d, f, base, msg_id, f"✅ Publicado: {link}")
    elif accion == "prog":
        f.update(estado="aprobado", fecha=fecha_libre(e))
        guardar_estado(d, e)
        ack(f"Programado para el {f['fecha']}")
        cerrar(d, f, base, msg_id, f"🗓 Programado: sale el {f['fecha']} a las 19:07")
    elif accion == "no":
        for ext in (".mp4", ".json", "_prev.mp4"):
            try:
                d.mover(f"{d.raiz}/{carp['cola']}/{base}{ext}".lower(), carp["descartados"])
            except RuntimeError:
                pass
        f["estado"] = "descartado"
        guardar_estado(d, e)
        ack("Descartado")
        cerrar(d, f, base, msg_id, "🗑 Descartado (quedó en «4 Descartados»)")


def renovar_mensaje(d, e: dict, b: str) -> None:
    """Recalcula las opciones de título de un fragmento propuesto y reescribe su mensaje."""
    g = e["fragmentos"][b]
    if g.get("estado") != "propuesto" or not g.get("msg"):
        return
    meta = d.leer_json(f"{CFG['carpetas']['cola']}/{b}.json", {"titulo": b})
    g["opciones"] = opciones_titulo(meta, b, e, d.leer_json(HISTORIAL, []))
    refrescar(d, g, b, g["msg"])


def aplicar_tema(d, e: dict, base: str, tema: str) -> list[str]:
    """Fija el tema del directo de este fragmento, lo pone en todos sus fragmentos y actualiza los mensajes abiertos."""
    f = e["fragmentos"].setdefault(base, {})
    cambiados = fijar_tema(d, e, f.get("origen", base), tema)
    guardar_estado(d, e)
    for b in cambiados:
        renovar_mensaje(d, e, b)
    guardar_estado(d, e)
    return cambiados


def responder_texto(d, e: dict, texto: str) -> None:
    base = e.pop("esperando_titulo", None)
    if not base:
        return  # un mensaje suelto: no estaba esperando nada
    cambiados = aplicar_tema(d, e, base, texto.strip())
    f = e["fragmentos"][base]
    extra = f" Lo apliqué a {len(cambiados)} fragmentos del mismo directo." if len(cambiados) > 1 else ""
    tg("sendMessage", chat_id=chat_id(), text=f"Listo: el directo queda como «{quitar_parte(f['titulo'])}».{extra}")


def atender(d, e: dict, novedades: list) -> None:
    for u in novedades:
        cq, msg = u.get("callback_query"), u.get("message")
        origen = cq["from"]["id"] if cq else (msg or {}).get("from", {}).get("id")
        if str(origen) != chat_id():
            continue  # solo te hago caso a vos
        try:
            if cq:
                responder_callback(d, e, cq)
            elif msg and msg.get("text") and not msg["text"].startswith("/"):
                responder_texto(d, e, msg["text"])
        except Exception as ex:
            avisar(f"No pude hacer «{(cq or {}).get('data') or (msg or {}).get('text', '')[:40]}»: {ex}")


def main() -> None:
    d = abrir()
    e = cargar_estado(d)
    antes = {b: f.get("titulo") for b, f in e["fragmentos"].items()}
    asegurar_origen(d, e)  # aprende de lo ya elegido; si cambió algún título, actualiza los mensajes abiertos
    for b, f in e["fragmentos"].items():
        if f.get("titulo") != antes.get(b):
            renovar_mensaje(d, e, b)
    guardar_estado(d, e)
    limpiar_vivos(d, e)
    fin = None  # después de atenderte, sigo escuchando un rato por si mandás el título o tocás otro botón
    while True:
        novedades = tg("getUpdates", offset=e["offset"], timeout=0 if fin is None else 20,
                       allowed_updates=json.dumps(["callback_query", "message"]))
        if not novedades:
            if fin is None or time.time() > fin:
                break
            continue
        e["offset"] = novedades[-1]["update_id"] + 1
        guardar_estado(d, e)  # primero se anota lo leído: si algo falla, no se repite una publicación
        atender(d, e, novedades)
        limpiar_vivos(d, e)
        avisar_material(d, e)
        fin = time.time() + 180
    print("Listo.")


if __name__ == "__main__":
    main()
