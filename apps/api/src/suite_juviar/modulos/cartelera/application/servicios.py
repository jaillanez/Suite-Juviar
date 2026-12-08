"""Cartelera del personal: RRHH publica un aviso, le llega a cada persona por WhatsApp o por mail
(uno por persona: no hay grupos) y cada una confirma que lo leyó (infra/056).

* Por WhatsApp va a quien tiene el celular activo en «Personal en el bot»; por mail, a quien tiene
  mail (el de su legajo o el del Excel de Nexus) y no celular. El orden se elige en Parámetros.
* El WhatsApp lo deja Gestión en la cola de mensajes al personal de la DMZ y lo manda el worker del
  bot; el mail sale desde la casilla de RRHH. Los dos llevan un enlace personal (código largo, sólo
  se guarda su SHA-256 en la DMZ) que muestra el aviso completo con su adjunto.
* Salen de a poco: nunca más que el tope por hora de Parámetros. Lo demás espera la hora siguiente.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..domain import modelos as m
from ..domain.puertos import PuertaDMZ, RepositorioCartelera

_registro = logging.getLogger(__name__)
ZONA = ZoneInfo("America/Argentina/San_Juan")
CLAVE_PARAMETROS = "general"
# Hasta cuántos días después de vencido se sigue leyendo el estado en la DMZ (entregas tardías).
DIAS_SEGUIMIENTO = 30
MUESTRA_VISTA_PREVIA = 300

# (destino, asunto, cuerpo) → False si no hay casilla de RRHH configurada.
EnviarCorreo = Callable[[str, str, str], bool]
# Personal activo: legajo, empresa, nombre, sector, puesto y correo.
FuentePersonal = Callable[[], Iterable[Mapping[str, Any]]]


def _ahora() -> datetime:
    return datetime.now(UTC)


def _iso(valor: datetime | None) -> str | None:
    return valor.isoformat() if valor else None


def _fecha(valor: Any) -> datetime | None:
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor if valor.tzinfo else valor.replace(tzinfo=UTC)
    try:
        momento = datetime.fromisoformat(str(valor))
    except ValueError:
        return None
    return momento if momento.tzinfo else momento.replace(tzinfo=UTC)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class GestionarCartelera:
    def __init__(self, repo: RepositorioCartelera, dmz: PuertaDMZ, personal: FuentePersonal,
                 enviar_correo: EnviarCorreo | None = None, ahora: Callable[[], datetime] = _ahora) -> None:
        self.repo = repo
        self.dmz = dmz
        self._personal = personal
        self._enviar_correo = enviar_correo
        self._ahora = ahora
        self._datos = threading.RLock()  # cambios en lo guardado (cortos)
        self._envio = threading.Lock()  # un solo despacho a la vez

    def _hoy(self) -> date:
        return self._ahora().astimezone(ZONA).date()

    # --- Parámetros --------------------------------------------------------------------------

    def parametros(self) -> dict[str, Any]:
        return m.parametros_completos(self.repo.parametros.get(CLAVE_PARAMETROS))

    def cambiar_parametros(self, datos: Mapping[str, Any], actor: str) -> dict[str, Any]:
        limpios = m.validar_parametros(datos)
        with self._datos:
            self.repo.parametros[CLAVE_PARAMETROS] = {**limpios, "actualizado_por": actor,
                                                      "actualizado_en": self._ahora().isoformat()}
        return self.parametros()

    # --- Personal y contactos ---------------------------------------------------------------

    def _personas(self) -> list[dict[str, Any]]:
        personas = []
        for p in self._personal():
            legajo, empresa = str(p.get("legajo") or "").strip(), str(p.get("empresa") or "").strip().upper()
            if not legajo or not empresa:
                continue
            personas.append({"legajo": legajo, "empresa": empresa, "nombre": str(p.get("nombre") or legajo),
                             "sector": str(p.get("sector") or ""), "puesto": str(p.get("puesto") or ""),
                             "correo": str(p.get("correo") or "").strip() or None})
        return personas

    def _celulares(self) -> dict[str, str]:
        try:
            return self.dmz.celulares()
        except Exception as exc:
            _registro.warning("No se pudieron leer los celulares de «Personal en el bot».", exc_info=True)
            raise RuntimeError("No se pudo leer «Personal en el bot» (la base de la fila). Probá en un rato.") from exc

    def _con_contacto(self, personas: Iterable[dict[str, Any]], celulares: Mapping[str, str],
                      preferido: str) -> list[dict[str, Any]]:
        resultado = []
        for p in personas:
            telefono = celulares.get(m.clave_persona(p["empresa"], p["legajo"]))
            canal = m.canal_para(preferido, telefono, p.get("correo"))
            resultado.append({**p, "telefono": telefono if canal == m.WHATSAPP else None,
                              "correo": p.get("correo") if canal == m.MAIL else None, "canal": canal})
        return resultado

    def opciones(self) -> dict[str, list[str]]:
        personas = self._personas()

        def distintos(clave: str) -> list[str]:
            vistos: dict[str, str] = {}
            for p in personas:
                valor = " ".join(str(p.get(clave) or "").split())
                if valor:
                    vistos.setdefault(m.comparable(valor), valor)
            return sorted(vistos.values(), key=m.comparable)

        return {"empresas": distintos("empresa"), "sectores": distintos("sector"), "puestos": distintos("puesto")}

    def buscar_personas(self, texto: str) -> list[dict[str, Any]]:
        buscado = m.comparable(texto)
        if len(buscado) < 2:
            return []
        encontradas = [p for p in self._personas()
                       if buscado in m.comparable(p["nombre"]) or buscado == m.comparable(p["legajo"])]
        return [{"clave": m.clave_persona(p["empresa"], p["legajo"]), "legajo": p["legajo"], "empresa": p["empresa"],
                 "nombre": p["nombre"], "sector": p["sector"], "puesto": p["puesto"]} for p in encontradas[:20]]

    def vista_previa(self, criterios: Mapping[str, Any]) -> dict[str, Any]:
        """Cuántas personas lo van a recibir y por dónde, antes de publicar."""
        limpios = m.validar_criterios(criterios)
        elegidas = self._con_contacto(m.elegir(self._personas(), limpios), self._celulares(),
                                      str(self.parametros()["canal_preferido"]))
        cuenta = m.resumen(elegidas, True)
        return {"total": cuenta["destinatarios"], "por_whatsapp": cuenta["por_whatsapp"],
                "por_mail": cuenta["por_mail"], "sin_contacto": cuenta["sin_contacto"],
                "personas": [self._fila_persona(p) for p in elegidas[:MUESTRA_VISTA_PREVIA]]}

    @staticmethod
    def _fila_persona(p: Mapping[str, Any]) -> dict[str, Any]:
        return {"legajo": p["legajo"], "empresa": p["empresa"], "nombre": p["nombre"], "sector": p.get("sector", ""),
                "puesto": p.get("puesto", ""), "canal": p["canal"]}

    # --- Publicar ---------------------------------------------------------------------------

    def publicar(self, datos: Mapping[str, Any], adjunto: tuple[str, bytes] | None, actor: str) -> dict[str, Any]:
        parametros = self.parametros()
        desde, hasta = datos["desde"], datos["hasta"]
        titulo, texto = m.validar_aviso(datos.get("titulo", ""), datos.get("texto", ""), desde, hasta, self._hoy())
        criterios = m.validar_criterios(datos.get("criterios") or {})
        nombre_adjunto = tipo_adjunto = None
        if adjunto is not None:
            nombre_adjunto, tipo_adjunto = m.validar_adjunto(adjunto[0], adjunto[1], int(parametros["adjunto_max_mb"]))
        elegidas = self._con_contacto(m.elegir(self._personas(), criterios), self._celulares(),
                                      str(parametros["canal_preferido"]))
        if not elegidas:
            raise ValueError("Con lo elegido no le llega a nadie.")
        aviso_id = uuid4().hex
        momento = self._ahora().isoformat()
        aviso = {
            "id": aviso_id, "titulo": titulo, "texto": texto, "remitente": str(parametros["remitente"]),
            "desde": desde.isoformat(), "hasta": hasta.isoformat(),
            "pide_confirmacion": bool(datos.get("pide_confirmacion", True)), "criterios": criterios,
            "adjunto_nombre": nombre_adjunto, "adjunto_tipo": tipo_adjunto,
            "adjunto_tamano": len(adjunto[1]) if adjunto else 0, "creado_por": actor, "creado_en": momento,
            "en_dmz": False, "error_dmz": None, "retirado_por": None, "retirado_en": None,
        }
        destinatarios = {
            m.clave_persona(p["empresa"], p["legajo"]): {
                **self._fila_persona(p), "telefono": p.get("telefono"), "correo": p.get("correo"),
                "estado": m.SIN_CONTACTO if p["canal"] == m.SIN_CONTACTO else m.POR_ENVIAR,
                "envios": 0, "ultimo_envio_en": None, "enviado_en": None, "entregado_en": None,
                "leido_en": None, "leido_por": None, "error": None,
            } for p in elegidas
        }
        with self._datos:
            if adjunto is not None:
                self.repo.adjuntos[aviso_id] = adjunto[1]
            self.repo.destinatarios[aviso_id] = destinatarios
            self.repo.avisos[aviso_id] = aviso
        self._publicar_en_dmz(aviso_id)
        return self.detalle(aviso_id)

    def _publicar_en_dmz(self, aviso_id: str) -> bool:
        aviso = self.repo.avisos[aviso_id]
        if aviso.get("en_dmz"):
            return True
        try:
            self.dmz.publicar(aviso_id, aviso["remitente"], aviso["titulo"], aviso["texto"],
                              self.repo.adjuntos.get(aviso_id) if aviso.get("adjunto_tipo") else None,
                              aviso.get("adjunto_tipo"), aviso.get("adjunto_nombre"),
                              date.fromisoformat(aviso["desde"]), date.fromisoformat(aviso["hasta"]),
                              bool(aviso["pide_confirmacion"]), aviso["creado_por"])
            error = None
        except ValueError as exc:  # la base rechazó el aviso: no tiene sentido reintentar solo
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - sin la DMZ, se reintenta en la próxima vuelta
            _registro.warning("No se pudo publicar el aviso %s en la DMZ.", aviso_id, exc_info=True)
            error = f"Todavía no se pudo dejar en la base de la fila: se reintenta solo ({exc.__class__.__name__})."
        with self._datos:
            aviso = self.repo.avisos[aviso_id]
            self.repo.avisos[aviso_id] = {**aviso, "en_dmz": error is None, "error_dmz": error}
        return error is None

    # --- Consultar -----------------------------------------------------------------------------

    def _vigente(self, aviso: Mapping[str, Any]) -> bool:
        return not aviso.get("retirado_en") and aviso["desde"] <= self._hoy().isoformat() <= aviso["hasta"]

    def _vista(self, aviso: Mapping[str, Any]) -> dict[str, Any]:
        destinatarios = self.repo.destinatarios.get(aviso["id"], {})
        hoy = self._hoy().isoformat()
        estado = ("dado_de_baja" if aviso.get("retirado_en") else "vencido" if aviso["hasta"] < hoy
                  else "programado" if aviso["desde"] > hoy else "vigente")
        return {**{k: v for k, v in aviso.items() if k != "criterios"}, "criterios": aviso.get("criterios"),
                "estado": estado, "resumen": m.resumen(destinatarios.values(), bool(aviso["pide_confirmacion"]))}

    def listar(self, desde: date, hasta: date) -> list[dict[str, Any]]:
        """Los avisos cuya vigencia toca el período (o que se publicaron en él), del más nuevo al más viejo."""
        if hasta < desde:
            raise ValueError("El período termina antes de empezar.")
        resultado = []
        for aviso in list(self.repo.avisos.values()):
            creado = (_fecha(aviso.get("creado_en")) or self._ahora()).astimezone(ZONA).date()
            toca = aviso["desde"] <= hasta.isoformat() and aviso["hasta"] >= desde.isoformat()
            if toca or desde <= creado <= hasta:
                resultado.append(self._vista(aviso))
        return sorted(resultado, key=lambda a: str(a["creado_en"]), reverse=True)

    def _aviso(self, aviso_id: str) -> dict[str, Any]:
        aviso = self.repo.avisos.get(aviso_id)
        if aviso is None:
            raise LookupError("Ese aviso no existe.")
        return aviso

    def detalle(self, aviso_id: str) -> dict[str, Any]:
        aviso = self._aviso(aviso_id)
        destinatarios = sorted(self.repo.destinatarios.get(aviso_id, {}).values(),
                               key=lambda d: (str(d.get("nombre")), str(d["legajo"])))
        return {**self._vista(aviso), "destinatarios": [
            {**{k: v for k, v in d.items() if k not in {"telefono"}}, "celular": m.celular_oculto(d.get("telefono"))}
            for d in destinatarios]}

    def adjunto(self, aviso_id: str) -> tuple[bytes, str, str]:
        aviso = self._aviso(aviso_id)
        contenido = self.repo.adjuntos.get(aviso_id)
        if not aviso.get("adjunto_tipo") or contenido is None:
            raise LookupError("Ese aviso no tiene adjunto.")
        return contenido, aviso["adjunto_tipo"], aviso["adjunto_nombre"]

    def csv(self, aviso_id: str) -> tuple[str, str]:
        """(nombre del archivo, contenido) con cada persona y cómo va."""
        aviso = self._aviso(aviso_id)
        salida = io.StringIO()
        escritor = csv.writer(salida, delimiter=";")
        escritor.writerow(["Empresa", "Legajo", "Apellido y nombre", "Sector", "Puesto", "Canal", "Contacto",
                           "Estado", "Enviado", "Entregado", "Leído", "Confirmó por", "Detalle"])

        def momento(valor: Any) -> str:
            fecha = _fecha(valor)
            return fecha.astimezone(ZONA).strftime("%d/%m/%Y %H:%M") if fecha else ""

        for d in self.detalle(aviso_id)["destinatarios"]:
            contacto = d.get("celular") if d.get("canal") == m.WHATSAPP else d.get("correo") or ""
            escritor.writerow([m.celda_csv(v) for v in (
                d["empresa"], d["legajo"], d["nombre"], d.get("sector", ""), d.get("puesto", ""),
                m.CANALES.get(d.get("canal", ""), ""), contacto, m.ESTADOS.get(d.get("estado", ""), ""),
                momento(d.get("enviado_en")), momento(d.get("entregado_en")), momento(d.get("leido_en")),
                {"whatsapp": "WhatsApp", "enlace": "Enlace"}.get(d.get("leido_por") or "", ""), d.get("error") or "")])
        return f"cartelera_{aviso['desde'].replace('-', '')}_{aviso_id[:8]}.csv", "﻿" + salida.getvalue()

    # --- Reenviar y dar de baja -------------------------------------------------------------------

    def reenviar(self, aviso_id: str, actor: str) -> dict[str, Any]:
        """Vuelve a mandar el aviso a quien no lo leyó (con su contacto de hoy: si cargaron el celular
        o el mail después, ahora le llega). El enlace anterior deja de servir."""
        aviso = self._aviso(aviso_id)
        if not self._vigente(aviso):
            raise ValueError("Sólo se reenvía un aviso vigente.")
        celulares = self._celulares()
        actuales = {m.clave_persona(p["empresa"], p["legajo"]): p for p in self._personas()}
        preferido = str(self.parametros()["canal_preferido"])
        cuantos = 0
        with self._datos:
            destinatarios = dict(self.repo.destinatarios.get(aviso_id, {}))
            for clave, d in destinatarios.items():
                if d.get("leido_en") or d.get("estado") == m.POR_ENVIAR:
                    continue
                persona = actuales.get(clave, d)
                [con] = self._con_contacto([{**d, "correo": persona.get("correo")}], celulares, preferido)
                destinatarios[clave] = {**d, "canal": con["canal"], "telefono": con["telefono"], "correo": con["correo"],
                                        "estado": m.SIN_CONTACTO if con["canal"] == m.SIN_CONTACTO else m.POR_ENVIAR,
                                        "error": None}
                cuantos += con["canal"] != m.SIN_CONTACTO
            self.repo.destinatarios[aviso_id] = destinatarios
            self.repo.avisos[aviso_id] = {**aviso, "reenviado_por": actor, "reenviado_en": self._ahora().isoformat()}
        return {"reenviados": cuantos, "aviso": self.detalle(aviso_id)}

    def retirar(self, aviso_id: str, actor: str) -> dict[str, Any]:
        aviso = self._aviso(aviso_id)
        if aviso.get("retirado_en"):
            return self.detalle(aviso_id)
        if aviso.get("en_dmz"):
            self.dmz.retirar(aviso_id, actor)  # sin la DMZ no se da de baja: el enlace seguiría andando
        with self._datos:
            destinatarios = {clave: ({**d, "estado": m.CANCELADO} if d.get("estado") in {m.POR_ENVIAR, m.EN_COLA} else d)
                             for clave, d in self.repo.destinatarios.get(aviso_id, {}).items()}
            self.repo.destinatarios[aviso_id] = destinatarios
            self.repo.avisos[aviso_id] = {**self.repo.avisos[aviso_id], "retirado_por": actor,
                                          "retirado_en": self._ahora().isoformat()}
        return self.detalle(aviso_id)

    # --- Envío y seguimiento ----------------------------------------------------------------

    def sincronizar(self) -> int:
        """Lee en la DMZ cómo va cada persona y manda lo que corresponde. Devuelve cuántos salieron."""
        self._leer_estado()
        return self.despachar()

    def _leer_estado(self) -> None:
        limite = (self._hoy() - timedelta(days=DIAS_SEGUIMIENTO)).isoformat()
        refs = [a["id"] for a in list(self.repo.avisos.values()) if a.get("en_dmz") and a["hasta"] >= limite]
        for inicio in range(0, len(refs), 200):
            filas = self.dmz.estado(refs[inicio:inicio + 200])
            por_aviso: dict[str, list[dict[str, Any]]] = {}
            for fila in filas:
                por_aviso.setdefault(fila["aviso_ref"], []).append(fila)
            for ref, lista in por_aviso.items():
                with self._datos:
                    destinatarios = dict(self.repo.destinatarios.get(ref, {}))
                    cambio = False
                    for fila in lista:
                        clave = m.clave_persona(fila["empresa"], fila["legajo"])
                        d = destinatarios.get(clave)
                        if d is None:
                            continue
                        nuevo = self._aplicar_estado(d, fila)
                        if nuevo != d:
                            destinatarios[clave], cambio = nuevo, True
                    if cambio:
                        self.repo.destinatarios[ref] = destinatarios

    @staticmethod
    def _aplicar_estado(d: dict[str, Any], fila: Mapping[str, Any]) -> dict[str, Any]:
        nuevo = dict(d)
        if fila.get("leido_en") and not d.get("leido_en"):
            nuevo["leido_en"], nuevo["leido_por"] = _iso(_fecha(fila["leido_en"])), fila.get("leido_por")
        # Lo del WhatsApp sólo si es el último envío (un reenvío pendiente no se pisa con el anterior).
        if d.get("canal") != m.WHATSAPP or fila.get("canal") != m.WHATSAPP or fila.get("envios") != d.get("envios") \
                or d.get("estado") not in {m.EN_COLA, m.ENVIADO, m.ERROR}:
            return nuevo
        if fila.get("entregado_en"):
            nuevo["entregado_en"] = _iso(_fecha(fila["entregado_en"]))
        if fila.get("enviado_en"):
            nuevo.update(estado=m.ENVIADO, enviado_en=_iso(_fecha(fila["enviado_en"])), error=None)
        elif fila.get("fallo"):
            nuevo.update(estado=m.ERROR, error=str(fila.get("error") or "El WhatsApp no salió.")[:300])
        return nuevo

    def _cupos(self, parametros: Mapping[str, Any]) -> dict[str, int]:
        hace_una_hora = self._ahora() - timedelta(hours=1)
        usados = {m.WHATSAPP: 0, m.MAIL: 0}
        for lista in list(self.repo.destinatarios.values()):
            for d in lista.values():
                momento = _fecha(d.get("ultimo_envio_en"))
                if momento and momento > hace_una_hora and d.get("canal") in usados:
                    usados[d["canal"]] += 1
        return {m.WHATSAPP: max(0, int(parametros["tope_whatsapp_hora"]) - usados[m.WHATSAPP]),
                m.MAIL: max(0, int(parametros["tope_mail_hora"]) - usados[m.MAIL])}

    def despachar(self) -> int:
        """Manda lo que está por enviar de los avisos vigentes, sin pasar el tope por hora."""
        if not self._envio.acquire(blocking=False):
            return 0
        try:
            parametros = self.parametros()
            cupos = self._cupos(parametros)
            enviados = 0
            for aviso in sorted(self.repo.avisos.values(), key=lambda a: str(a["creado_en"])):
                if not self._vigente(aviso) or not any(cupos.values()):
                    continue
                pendientes = [clave for clave, d in self.repo.destinatarios.get(aviso["id"], {}).items()
                              if d.get("estado") == m.POR_ENVIAR and cupos.get(d.get("canal"), 0) > 0]
                if not pendientes or not self._publicar_en_dmz(aviso["id"]):
                    continue
                for clave in pendientes:
                    d = self.repo.destinatarios[aviso["id"]][clave]
                    if cupos.get(d["canal"], 0) <= 0:
                        continue
                    cupos[d["canal"]] -= 1
                    if self._enviar_uno(aviso, clave, d, str(parametros["url_enlace"])):
                        enviados += 1
            return enviados
        finally:
            self._envio.release()

    def _enviar_uno(self, aviso: Mapping[str, Any], clave: str, d: Mapping[str, Any], url_base: str) -> bool:
        token = secrets.token_urlsafe(32)
        url = m.enlace(url_base, token)
        cambios: dict[str, Any] = {"ultimo_envio_en": self._ahora().isoformat(), "entregado_en": None}
        try:
            numero = self.dmz.destinatario(aviso["id"], d["empresa"], d["legajo"], d["nombre"], d["canal"],
                                           d.get("telefono"), _hash(token))
            # Cada alta o reenvío en la DMZ suma uno: así se sabe qué estado es del último envío.
            cambios["envios"] = int(d.get("envios") or 0) + 1
            if d["canal"] == m.WHATSAPP:
                self.dmz.encolar(
                    numero,
                    m.texto_whatsapp(aviso["remitente"], aviso["titulo"], aviso["texto"], url,
                                     bool(aviso["pide_confirmacion"])),
                    m.parametros_whatsapp(aviso["remitente"], aviso["titulo"], token))
                cambios.update(estado=m.EN_COLA, error=None)
            else:
                ok = bool(self._enviar_correo and self._enviar_correo(
                    str(d["correo"]), m.asunto_mail(aviso["remitente"], aviso["titulo"]),
                    m.cuerpo_mail(d["nombre"], aviso["remitente"], aviso["titulo"], aviso["texto"], url,
                                  bool(aviso["pide_confirmacion"]), date.fromisoformat(aviso["hasta"]),
                                  bool(aviso.get("adjunto_tipo")))))
                if not ok:
                    raise RuntimeError("Falta cargar la casilla de correo de RRHH en Parámetros.")
                cambios.update(estado=m.ENVIADO, enviado_en=self._ahora().isoformat(), error=None)
        except Exception as exc:  # noqa: BLE001 - una persona que falla no frena al resto
            _registro.warning("No salió el aviso %s a %s.", aviso["id"], clave, exc_info=True)
            cambios.update(estado=m.ERROR, error=str(exc)[:300] or exc.__class__.__name__)
        with self._datos:
            destinatarios = dict(self.repo.destinatarios.get(aviso["id"], {}))
            destinatarios[clave] = {**destinatarios[clave], **cambios}
            self.repo.destinatarios[aviso["id"]] = destinatarios
        return cambios["estado"] in {m.EN_COLA, m.ENVIADO}


def iniciar(servicio: GestionarCartelera, cada_segundos: int) -> threading.Thread:
    """Cada tanto lee cómo va cada aviso en la DMZ y manda lo que falta (respetando el tope por hora)."""
    def ciclo() -> None:
        while True:
            threading.Event().wait(cada_segundos)
            try:
                servicio.sincronizar()
            except Exception:  # noqa: BLE001 - el ciclo no se corta por un error puntual
                _registro.exception("No se pudo sincronizar la cartelera con la base de la fila.")

    hilo = threading.Thread(target=ciclo, name="cartelera", daemon=True)
    hilo.start()
    return hilo
