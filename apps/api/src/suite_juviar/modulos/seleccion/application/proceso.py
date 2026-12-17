"""El proceso de selección después del CV: etapas, postulación pública, avisos por WhatsApp,
entrevistas, evaluación del entrevistador, ingreso, métricas y retención de CV.

Todo lo operativo sale de Parámetros (con valores por defecto). Los datos personales nuevos
(nombre, celular, correo, respuestas, comentarios) se guardan cifrados con el protector.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..domain.modelos import ResultadoPostulante
from ..domain.proceso import (
    ETAPAS,
    NOMBRE_ETAPA,
    ORIGENES,
    ErrorProceso,
    Etapa,
    armar_preguntas,
    completar_texto,
    dias_entre,
    evaluar_respuestas,
    items_ingreso,
    preguntas_desde,
    promedio,
    resumen_dias,
    texto_respuesta,
    validar_evaluacion,
    validar_movimiento,
    validar_respuestas,
)
from ..domain.puertos import ProtectorDatos, PuertaAvisosPostulante

_registro = logging.getLogger(__name__)
ZONA = ZoneInfo("America/Argentina/San_Juan")
SIN_CLAVE = "Falta configurar SJ_CLAVE_PARAMETROS en el servidor (cifra los datos del postulante)."

TIPOS_AVISO = ("recibido", "entrevista", "recordatorio", "no_seleccionado")
PLANTILLAS = {
    "recibido": "seleccion_postulacion_recibida",
    "entrevista": "seleccion_entrevista_citada",
    "recordatorio": "seleccion_entrevista_recordatorio",
    "no_seleccionado": "seleccion_no_seleccionado",
    "evaluacion": "seleccion_evaluacion_entrevista",
}
ESTADOS_ENTREVISTA = ("CITADA", "CONFIRMADA", "PIDE_OTRO_HORARIO", "REALIZADA", "NO_ASISTIO", "CANCELADA")
ENTREVISTA_ABIERTA = frozenset({"CITADA", "CONFIRMADA", "PIDE_OTRO_HORARIO"})

POR_DEFECTO: dict[str, Any] = {
    "avisos": {
        "recibido": {"activo": True, "texto": (
            "Hola, {nombre}. Recibimos tu postulación para {busqueda}. Si avanzás en la búsqueda te vamos "
            "a escribir por este medio. Si no querés recibir más mensajes, respondé BAJA.")},
        "entrevista": {"activo": True, "texto": (
            "Hola, {nombre}. Te citamos a una entrevista para {busqueda} el {fecha} a las {hora} en {lugar}. "
            "¿Podés venir? Respondé «Confirmo» o «Necesito otro horario».")},
        "recordatorio": {"activo": True, "texto": (
            "Hola, {nombre}. Te recordamos la entrevista para {busqueda} mañana {fecha} a las {hora} en "
            "{lugar}. Si no podés venir, respondé «Necesito otro horario».")},
        "no_seleccionado": {"activo": True, "texto": (
            "Hola, {nombre}. Gracias por postularte para {busqueda}. En esta oportunidad seguimos con otros "
            "perfiles. Te vamos a tener en cuenta para próximas búsquedas.")},
    },
    "hora_recordatorio": 10,
    "criterios_evaluacion": ["Experiencia para el puesto", "Conocimientos técnicos", "Actitud y comunicación",
                             "Disponibilidad horaria", "Cuidado de la seguridad"],
    "dias_enlace_evaluacion": 7,
    "items_ingreso": ["Alta en Nexus", "Examen preocupacional", "Entrega de EPP", "Capacitación de inducción"],
    "consentimiento": (
        "Acepto que la empresa guarde y use mis datos y mi currículum sólo para esta búsqueda y para futuras "
        "búsquedas de personal, durante el plazo que fija su política de datos. Puedo pedir que los borren o "
        "corrijan escribiendo a Recursos Humanos (Ley 25.326 de Protección de Datos Personales)."),
    "retencion_activa": True,
    "retencion_meses": 12,
    "dias_vigencia_link": 60,
    "max_mb_postulacion": 5,
}

# Topes de la página pública (memoria del proceso; se reinician con el servicio).
MAX_POSTULACIONES_EQUIPO_HORA = 5
MAX_POSTULACIONES_BUSQUEDA_DIA = 300
MAX_FALLOS_EQUIPO = 20
FORMULARIO_MINIMO_S = 3
FORMULARIO_MAXIMO_S = 2 * 3600
_CORREO = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,100}\.[^@\s]{2,20}$")
_HORA = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class ErrorPublico(Exception):
    """Lo que ve quien entra por un link público. `motivo`: codigo, vencido, datos, demasiados."""

    def __init__(self, motivo: str, mensaje: str) -> None:
        super().__init__(mensaje)
        self.motivo = motivo


class LimiteIntentos:
    """Cuenta eventos por clave en una ventana de tiempo (memoria del proceso)."""

    def __init__(self, maximo: int, ventana_s: float, reloj: Callable[[], float] = time.monotonic) -> None:
        self.maximo, self.ventana_s, self._reloj = maximo, ventana_s, reloj
        self._eventos: dict[str, list[float]] = {}
        self._bloqueo = threading.Lock()

    def _recientes(self, clave: str, ahora: float) -> list[float]:
        return [t for t in self._eventos.get(clave, []) if ahora - t < self.ventana_s]

    def bloqueado(self, clave: str) -> bool:
        with self._bloqueo:
            return len(self._recientes(clave, self._reloj())) >= self.maximo

    def sumar(self, clave: str) -> None:
        ahora = self._reloj()
        with self._bloqueo:
            if len(self._eventos) > 5000:
                self._eventos = {k: v for k, v in self._eventos.items() if v and ahora - v[-1] < self.ventana_s}
            self._eventos[clave] = [*self._recientes(clave, ahora), ahora]


def tipo_archivo(contenido: bytes) -> str | None:
    """PDF o imagen por sus primeros bytes (no por el nombre)."""
    if contenido.startswith(b"%PDF-"):
        return "pdf"
    if contenido.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if contenido.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if contenido[:4] == b"RIFF" and contenido[8:12] == b"WEBP":
        return "webp"
    return None


def normalizar_celular(texto: str) -> str:
    """Celular argentino en el formato de WhatsApp (549 + área + número, 13 números). Vacío si no
    sirve (por ejemplo, con el 15 adelante del número: no se puede saber dónde termina el área)."""
    digitos = re.sub(r"\D", "", texto or "")
    digitos = digitos.removeprefix("00")
    digitos = digitos.removeprefix("54")
    if digitos.startswith("9") and len(digitos) == 11:
        digitos = digitos[1:]
    digitos = digitos.removeprefix("0")
    return f"549{digitos}" if re.fullmatch(r"[1-9]\d{9}", digitos) else ""


def restar_meses(dia: date, meses: int) -> date:
    total = dia.year * 12 + dia.month - 1 - meses
    anio, mes = divmod(total, 12)
    mes += 1
    for d in (dia.day, 30, 29, 28):
        try:
            return date(anio, mes, d)
        except ValueError:
            continue
    return date(anio, mes, 28)


def _resumen(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(momento: datetime) -> str:
    return momento.astimezone(UTC).isoformat()


def _desde_iso(texto: str) -> datetime:
    return datetime.fromisoformat(texto)


def _fecha_larga(dia: date) -> str:
    dias = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
    return f"{dias[dia.weekday()]} {dia:%d/%m}"


class ProcesoSeleccion:
    def __init__(
        self,
        almacen: Any,
        originales: Any,
        busquedas: Any,
        estados: Any,
        historial_estados: Any,
        fichas_ia: Any,
        datos_cv: Any,
        incorporar: Callable[[str, bytes, str], str],
        protector: ProtectorDatos | None,
        puerta: PuertaAvisosPostulante,
        url_publica: str = "https://juviar-enav.com.ar",
        legajo_por_dni: Callable[[str], str | None] | None = None,
        ahora: Callable[[], datetime] = lambda: datetime.now(ZONA),
    ) -> None:
        self._a = almacen
        self._originales = originales
        self._busquedas = busquedas
        self._estados = estados
        self._historial_estados = historial_estados
        self._fichas = fichas_ia
        self._datos_cv = datos_cv
        self._incorporar = incorporar
        self._protector = protector
        self._puerta = puerta
        self._url = url_publica.rstrip("/")
        self._legajo_por_dni = legajo_por_dni
        self._ahora = ahora
        self._fallos_equipo = LimiteIntentos(MAX_FALLOS_EQUIPO, 15 * 60)
        self._envios_equipo = LimiteIntentos(MAX_POSTULACIONES_EQUIPO_HORA, 3600)
        self._envios_busqueda = LimiteIntentos(MAX_POSTULACIONES_BUSQUEDA_DIA, 24 * 3600)
        self._bloqueo = threading.RLock()

    # --- Ayudas -----------------------------------------------------------------------------

    def _p(self) -> ProtectorDatos:
        if self._protector is None:
            raise RuntimeError(SIN_CLAVE)
        return self._protector

    def _busqueda(self, busqueda_id: str):
        busqueda = self._busquedas.get(busqueda_id)
        if busqueda is None:
            raise LookupError("Búsqueda inexistente")
        return busqueda

    @staticmethod
    def _clave(busqueda_id: str, cv_id: str) -> str:
        return f"{busqueda_id}:{cv_id}"

    def _ahora_utc(self) -> datetime:
        return self._ahora().astimezone(UTC)

    def _hoy(self) -> date:
        return self._ahora().astimezone(ZONA).date()

    def nombre_de(self, cv_id: str, busqueda_id: str | None = None) -> str:
        if busqueda_id and self._protector is not None:
            postulacion = self._a.postulaciones.get(self._clave(busqueda_id, cv_id))
            if postulacion and postulacion.get("nombre_cif"):
                return self._protector.descifrar(postulacion["nombre_cif"])
        ficha = self._fichas.get(cv_id) or {}
        if ficha.get("nombre_completo"):
            return str(ficha["nombre_completo"])
        original = self._originales.obtener_original(cv_id)
        if original is not None:
            return original.nombre_archivo
        return "CV borrado por la política de retención" if cv_id in self._a.retenidos else "Sin nombre"

    # --- Parámetros -------------------------------------------------------------------------

    def parametros(self) -> dict[str, Any]:
        guardados = self._a.parametros.get("general") or {}
        datos = {**json.loads(json.dumps(POR_DEFECTO)), **{k: v for k, v in guardados.items() if k in POR_DEFECTO}}
        datos["avisos"] = {t: {**POR_DEFECTO["avisos"][t], **(guardados.get("avisos") or {}).get(t, {})}
                           for t in TIPOS_AVISO}
        datos["actualizado_por"] = guardados.get("actualizado_por")
        datos["actualizado_en"] = guardados.get("actualizado_en")
        datos["por_defecto"] = POR_DEFECTO
        return datos

    def guardar_parametros(self, datos: Mapping[str, Any], actor: str) -> dict[str, Any]:
        avisos = {}
        for tipo in TIPOS_AVISO:
            crudo = (datos.get("avisos") or {}).get(tipo) or {}
            texto = " ".join(str(crudo.get("texto") or "").split())
            if not 10 <= len(texto) <= 1000:
                raise ErrorProceso(f"El texto del aviso «{tipo}» tiene que tener entre 10 y 1000 letras.")
            avisos[tipo] = {"activo": bool(crudo.get("activo")), "texto": texto}

        def entero(clave: str, minimo: int, maximo: int, etiqueta: str) -> int:
            try:
                valor = int(datos.get(clave))  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ErrorProceso(f"{etiqueta}: tiene que ser un número.") from exc
            if not minimo <= valor <= maximo:
                raise ErrorProceso(f"{etiqueta}: entre {minimo} y {maximo}.")
            return valor

        def lista(clave: str, maximo: int, etiqueta: str) -> list[str]:
            valores = [" ".join(str(v).split())[:80] for v in datos.get(clave) or [] if str(v).strip()]
            valores = list(dict.fromkeys(valores))
            if not 1 <= len(valores) <= maximo or any(len(v) < 3 for v in valores):
                raise ErrorProceso(f"{etiqueta}: entre 1 y {maximo}, de al menos 3 letras cada uno.")
            return valores

        consentimiento = " ".join(str(datos.get("consentimiento") or "").split())
        if not 30 <= len(consentimiento) <= 2000:
            raise ErrorProceso("El texto del consentimiento tiene que tener entre 30 y 2000 letras.")
        nuevo = {
            "avisos": avisos,
            "hora_recordatorio": entero("hora_recordatorio", 0, 23, "Hora del recordatorio"),
            "criterios_evaluacion": lista("criterios_evaluacion", 10, "Criterios de la evaluación"),
            "dias_enlace_evaluacion": entero("dias_enlace_evaluacion", 1, 60, "Días del enlace de evaluación"),
            "items_ingreso": lista("items_ingreso", 15, "Pasos del ingreso"),
            "consentimiento": consentimiento,
            "retencion_activa": bool(datos.get("retencion_activa")),
            "retencion_meses": entero("retencion_meses", 1, 120, "Meses de retención de CV"),
            "dias_vigencia_link": entero("dias_vigencia_link", 1, 365, "Días de vigencia del link"),
            "max_mb_postulacion": entero("max_mb_postulacion", 1, 10, "Tamaño máximo del CV (MB)"),
            "actualizado_por": actor, "actualizado_en": _iso(self._ahora_utc()),
        }
        self._a.parametros["general"] = nuevo
        return self.parametros()

    # --- Etapas -----------------------------------------------------------------------------

    def _estado_global(self, cv_id: str) -> dict[str, Any]:
        return self._estados.get(cv_id) or {"estado": "DISPONIBLE"}

    def _origen_cv(self, cv_id: str) -> str:
        original = self._originales.obtener_original(cv_id)
        if original is None:
            return "CORREO"
        if original.referencia_fuente.startswith("carga-manual:"):
            return "LOTE"
        return str(original.origen.value)

    def registro(self, busqueda_id: str, cv_id: str) -> dict[str, Any] | None:
        return self._a.proceso.get(self._clave(busqueda_id, cv_id))

    def mover(self, busqueda_id: str, cv_id: str, destino: str, motivo: str, actor: str,
              avisar: bool = True, origen: str | None = None) -> dict[str, Any]:
        busqueda = self._busqueda(busqueda_id)
        if self._originales.obtener_original(cv_id) is None:
            raise LookupError("CV inexistente")
        with self._bloqueo:
            etapa = validar_movimiento(destino, motivo, self._estado_global(cv_id)["estado"])
            clave = self._clave(busqueda_id, cv_id)
            anterior = self._a.proceso.get(clave)
            ahora = _iso(self._ahora_utc())
            if anterior and anterior["etapa"] == etapa and etapa != Etapa.DESCARTADO:
                return anterior
            nuevo = {
                "busqueda_id": busqueda_id, "cv_id": cv_id, "etapa": etapa.value,
                "motivo": motivo.strip()[:500] if etapa == Etapa.DESCARTADO else "",
                "por": actor, "en": ahora,
                "ingreso_en": (anterior or {}).get("ingreso_en") or ahora,
                "origen": (anterior or {}).get("origen") or origen or self._origen_cv(cv_id),
                "no_avisar": bool((anterior or {}).get("no_avisar")),
            }
            self._a.proceso[clave] = nuevo
            self._a.historial.append({"busqueda_id": busqueda_id, "cv_id": cv_id,
                                      "anterior": (anterior or {}).get("etapa"), "etapa": etapa.value,
                                      "motivo": nuevo["motivo"], "por": actor, "en": ahora})
            self._compatibilidad_global(busqueda, cv_id, anterior, etapa, actor, ahora)
            if etapa == Etapa.CONTRATADO and clave not in self._a.ingresos:
                self._a.ingresos[clave] = {"busqueda_id": busqueda_id, "cv_id": cv_id, "creado_en": ahora,
                                           "items": items_ingreso(self.parametros()["items_ingreso"])}
        if avisar and etapa == Etapa.DESCARTADO:
            self._avisar("no_seleccionado", busqueda_id, cv_id, {}, secrets.token_hex(16),
                         f"seleccion:{cv_id[:24]}:{busqueda_id[:12]}:descarte", actor)
        return nuevo

    def _compatibilidad_global(self, busqueda, cv_id, anterior, etapa, actor, ahora) -> None:
        """«Contratado» sigue siendo el estado global de siempre (sale de las búsquedas con IA)."""
        actual = self._estado_global(cv_id)
        if etapa == Etapa.CONTRATADO and actual["estado"] != "CONTRATADO":
            nuevo = {"estado": "CONTRATADO", "motivo": f"Contratado en la búsqueda «{busqueda.nombre}»",
                     "por": actor, "en": ahora, "busqueda_id": busqueda.id}
            self._estados[cv_id] = nuevo
            self._historial_estados.append({**nuevo, "cv_id": cv_id, "anterior": actual["estado"]})
        elif (anterior and anterior["etapa"] == Etapa.CONTRATADO and etapa != Etapa.CONTRATADO
              and actual.get("busqueda_id") == busqueda.id):
            nuevo = {"estado": "DISPONIBLE", "motivo": "", "por": actor, "en": ahora}
            self._estados[cv_id] = nuevo
            self._historial_estados.append({**nuevo, "cv_id": cv_id, "anterior": "CONTRATADO"})

    def historial(self, busqueda_id: str, cv_id: str) -> list[dict[str, Any]]:
        return [h for h in self._a.historial if h["busqueda_id"] == busqueda_id and h["cv_id"] == cv_id]

    def ajustar_resultado(self, busqueda_id: str, resultado: ResultadoPostulante | None):
        """Suma al ranking las respuestas a las preguntas filtro, si la búsqueda lo pide."""
        if resultado is None or self._protector is None:
            return resultado
        config = self._a.publico.get(busqueda_id) or {}
        if not config.get("ponderar"):
            return resultado
        respuestas = self.respuestas(busqueda_id, resultado.id_original)
        if respuestas is None:
            return resultado
        cumple, puntos, razones = evaluar_respuestas(preguntas_desde(config.get("preguntas") or []), respuestas)
        revisar = resultado.requiere_revision or any(r.startswith("REVISAR:") for r in razones)
        return replace(resultado, cumple=resultado.cumple and cumple and not revisar, requiere_revision=revisar,
                       puntaje=resultado.puntaje + puntos, razones=(*resultado.razones, *razones))

    def respuestas(self, busqueda_id: str, cv_id: str) -> dict[str, str] | None:
        postulacion = self._a.postulaciones.get(self._clave(busqueda_id, cv_id))
        if not postulacion or not postulacion.get("respuestas_cif") or self._protector is None:
            return None
        return json.loads(self._protector.descifrar(postulacion["respuestas_cif"]))

    def listar(self, busqueda_id: str, evaluar: Callable[[str], ResultadoPostulante | None]) -> list[dict[str, Any]]:
        self._busqueda(busqueda_id)
        filas = []
        evaluaciones = self._evaluaciones_por_cv(busqueda_id)
        for clave in list(self._a.proceso):
            if not str(clave).startswith(f"{busqueda_id}:"):
                continue
            registro = self._a.proceso.get(clave)
            if not registro:
                continue
            cv_id = registro["cv_id"]
            entrevistas = [e for e in self._entrevistas_de(busqueda_id, cv_id) if e["estado"] in ENTREVISTA_ABIERTA]
            ingreso = self._a.ingresos.get(clave)
            resultado = evaluar(cv_id) if self._originales.obtener_original(cv_id) else None
            notas = [promedio(e["puntajes"]) for e in evaluaciones.get(cv_id, [])]
            filas.append({
                "cv_id": cv_id, "nombre": self.nombre_de(cv_id, busqueda_id), "etapa": registro["etapa"],
                "etapa_desde": registro["en"], "motivo": registro.get("motivo", ""), "por": registro["por"],
                "origen": registro.get("origen"), "origen_nombre": ORIGENES.get(registro.get("origen") or "", "—"),
                "ingreso_en": registro["ingreso_en"], "resultado": self.ajustar_resultado(busqueda_id, resultado),
                "postulo_por_link": self._clave(busqueda_id, cv_id) in self._a.postulaciones,
                "proxima_entrevista": min(({"fecha": e["fecha"], "hora": e["hora"], "estado": e["estado"]}
                                           for e in entrevistas), key=lambda e: (e["fecha"], e["hora"]), default=None),
                "evaluacion_promedio": round(sum(n for n in notas if n) / len(notas), 1) if notas else None,
                "ingreso": ({"hechos": sum(1 for i in ingreso["items"] if i["hecho"]), "total": len(ingreso["items"])}
                            if ingreso else None),
                "estado_global": self._estado_global(cv_id)["estado"],
                "borrado": cv_id in self._a.retenidos,
            })
        return sorted(filas, key=lambda f: f["etapa_desde"], reverse=True)

    def detalle(self, busqueda_id: str, cv_id: str) -> dict[str, Any]:
        self._busqueda(busqueda_id)
        clave = self._clave(busqueda_id, cv_id)
        registro = self._a.proceso.get(clave)
        if registro is None:
            raise LookupError("Ese postulante no está en el proceso de esta búsqueda.")
        postulacion = self._a.postulaciones.get(clave)
        datos_postulacion = None
        if postulacion and self._protector is not None and postulacion.get("nombre_cif"):
            config = self._a.publico.get(busqueda_id) or {}
            preguntas = {p["id"]: p["texto"] for p in config.get("preguntas") or []}
            respuestas = self.respuestas(busqueda_id, cv_id) or {}
            datos_postulacion = {
                "nombre": self._protector.descifrar(postulacion["nombre_cif"]),
                "telefono": self._protector.descifrar(postulacion.get("telefono_cif")),
                "correo": self._protector.descifrar(postulacion.get("correo_cif")),
                "en": postulacion["en"], "consentimiento_en": postulacion.get("consentimiento_en"),
                "respuestas": [{"pregunta": preguntas.get(i, i), "respuesta": texto_respuesta(v)}
                               for i, v in respuestas.items()],
            }
        telefono = self.telefono_de(cv_id) if self._protector is not None else None
        avisos = [a for a in self._a.avisos if a["cv_id"] == cv_id and a.get("busqueda_id") == busqueda_id]
        self._estado_envios(avisos)
        return {
            **registro, "nombre": self.nombre_de(cv_id, busqueda_id), "historial": self.historial(busqueda_id, cv_id),
            "postulacion": datos_postulacion, "telefono": telefono,
            "dado_de_baja": bool(telefono and self._protector and self._protector.indice(telefono) in self._a.bajas),
            "entrevistas": [self._vista_entrevista(e) for e in self._entrevistas_de(busqueda_id, cv_id)],
            "ingreso": self._a.ingresos.get(clave), "avisos": avisos[-30:],
            "estado_global": self._estado_global(cv_id),
        }

    def _estado_envios(self, avisos: list[dict[str, Any]]) -> None:
        ids = [int(a["aviso_id"]) for a in avisos if a.get("aviso_id")]
        try:
            estados = {int(e["id"]): e for e in self._puerta.envios(ids)}
        except Exception:  # noqa: BLE001 - sin la DMZ se muestra lo que se sabe
            return
        for aviso in avisos:
            estado = estados.get(int(aviso.get("aviso_id") or 0))
            if estado:
                aviso["envio"] = "enviado" if estado.get("enviado_en") else "fallo" if estado.get("fallo") else "pendiente"

    # --- Contacto y avisos ------------------------------------------------------------------

    def telefono_de(self, cv_id: str) -> str | None:
        contacto = self._a.contactos.get(cv_id)
        if contacto and contacto.get("telefono_cif"):
            return self._p().descifrar(contacto["telefono_cif"]) or None
        original = self._originales.obtener_original(cv_id)
        if original is not None and original.referencia_fuente.startswith("whatsapp:"):
            telefono = original.referencia_fuente.split(":")[1]
            return telefono if re.fullmatch(r"\d{8,15}", telefono) else None
        return None

    def cargar_contacto(self, busqueda_id: str, cv_id: str, telefono: str, no_avisar: bool, actor: str) -> dict:
        registro = self.registro(busqueda_id, cv_id)
        if registro is None:
            raise LookupError("Ese postulante no está en el proceso de esta búsqueda.")
        if telefono.strip():
            normalizado = normalizar_celular(telefono)
            if not normalizado:
                raise ErrorProceso("El celular no es válido (código de área y número, sin el 15).")
            self._a.contactos[cv_id] = {"telefono_cif": self._p().cifrar(normalizado),
                                        "telefono_hmac": self._p().indice(normalizado), "por": actor,
                                        "en": _iso(self._ahora_utc())}
        self._a.proceso[self._clave(busqueda_id, cv_id)] = {**registro, "no_avisar": bool(no_avisar)}
        return self.detalle(busqueda_id, cv_id)

    def _avisar(self, tipo: str, busqueda_id: str, cv_id: str | None, datos: dict[str, str], ref: str, clave: str,
                actor: str, telefono: str | None = None, parametros: list[str] | None = None,
                texto: str | None = None) -> dict[str, Any]:
        """Deja el WhatsApp en la cola del bot. Nunca corta la operación: lo que no sale queda anotado."""
        aviso: dict[str, Any] = {"busqueda_id": busqueda_id, "cv_id": cv_id or "", "tipo": tipo,
                                 "en": _iso(self._ahora_utc()), "por": actor, "estado": "omitido", "detalle": "",
                                 "aviso_id": None}
        try:
            config = self.parametros()
            if tipo in TIPOS_AVISO and not config["avisos"][tipo]["activo"]:
                aviso["detalle"] = "aviso apagado en Parámetros"
            elif cv_id and (self.registro(busqueda_id, cv_id) or {}).get("no_avisar"):
                aviso["detalle"] = "RRHH marcó no enviarle avisos"
            else:
                telefono = telefono or (self.telefono_de(cv_id) if cv_id else None)
                if not telefono:
                    aviso["detalle"] = "sin celular cargado"
                elif self._p().indice(telefono) in self._a.bajas:
                    aviso["detalle"] = "pidió no recibir más mensajes (BAJA)"
                else:
                    busqueda = self._busqueda(busqueda_id)
                    nombre = self.nombre_de(cv_id, busqueda_id).split()[0] if cv_id else ""
                    valores = {"nombre": nombre, "busqueda": busqueda.nombre, **datos}
                    mensaje = texto or completar_texto(config["avisos"][tipo]["texto"], valores)
                    if parametros is None:
                        parametros = {
                            "recibido": [nombre, busqueda.nombre],
                            "no_seleccionado": [nombre, busqueda.nombre],
                            "entrevista": [nombre, busqueda.nombre, f"{datos.get('fecha')} a las {datos.get('hora')}",
                                           datos.get("lugar", "")],
                            "recordatorio": [nombre, busqueda.nombre, f"{datos.get('fecha')} a las {datos.get('hora')}",
                                             datos.get("lugar", "")],
                        }[tipo]
                    aviso["aviso_id"] = self._puerta.encolar(ref, telefono, mensaje[:1500], PLANTILLAS[tipo],
                                                             [str(p)[:200] or "-" for p in parametros], clave[:120])
                    aviso["estado"] = "encolado"
        except (ValueError, RuntimeError) as exc:
            aviso["estado"], aviso["detalle"] = "no_salio", str(exc)[:300]
        except Exception as exc:  # noqa: BLE001 - un aviso nunca frena la operación
            _registro.exception("No se pudo dejar el aviso de selección.")
            aviso["estado"], aviso["detalle"] = "no_salio", exc.__class__.__name__
        self._a.avisos.append(aviso)
        return aviso

    # --- Postulación pública -----------------------------------------------------------------

    def link(self, busqueda_id: str) -> dict[str, Any]:
        self._busqueda(busqueda_id)
        config = self._a.publico.get(busqueda_id)
        if not config:
            return {"configurado": False, "activo": False, "preguntas": [], "ponderar": False, "url": None,
                    "vence": (self._hoy() + timedelta(days=self.parametros()["dias_vigencia_link"])).isoformat()}
        token = self._p().descifrar(config["token_cif"])
        return {"configurado": True, "activo": config["activo"], "vence": config["vence"],
                "preguntas": config["preguntas"], "ponderar": config["ponderar"],
                "url": f"{self._url}/postular/?t={token}", "actualizado_por": config["actualizado_por"],
                "actualizado_en": config["actualizado_en"], "vigente": self._vigente(config)}

    def _vigente(self, config: Mapping[str, Any]) -> bool:
        return bool(config.get("activo")) and date.fromisoformat(config["vence"]) >= self._hoy()

    def configurar_link(self, busqueda_id: str, activo: bool, vence: date | None, preguntas: list[Mapping[str, object]],
                        ponderar: bool, actor: str) -> dict[str, Any]:
        self._busqueda(busqueda_id)
        armadas = armar_preguntas(preguntas)
        vence = vence or self._hoy() + timedelta(days=self.parametros()["dias_vigencia_link"])
        if vence < self._hoy():
            raise ErrorProceso("La fecha de vencimiento del link ya pasó.")
        if vence > self._hoy() + timedelta(days=365):
            raise ErrorProceso("El link puede durar hasta un año.")
        with self._bloqueo:
            config = self._a.publico.get(busqueda_id)
            if config is None:
                config = self._nuevo_token(busqueda_id)
            config.update({"activo": bool(activo), "vence": vence.isoformat(),
                           "preguntas": [p.a_dict() for p in armadas], "ponderar": bool(ponderar),
                           "actualizado_por": actor, "actualizado_en": _iso(self._ahora_utc())})
            self._a.publico[busqueda_id] = config
        return self.link(busqueda_id)

    def _nuevo_token(self, busqueda_id: str) -> dict[str, Any]:
        token = secrets.token_urlsafe(32)
        resumen = _resumen(token)
        self._a.tokens_publicos[resumen] = busqueda_id
        return {"token_cif": self._p().cifrar(token), "token_hash": resumen}

    def regenerar_link(self, busqueda_id: str, actor: str) -> dict[str, Any]:
        """El link anterior (y su QR) deja de servir."""
        with self._bloqueo:
            config = self._a.publico.get(busqueda_id)
            if config is None:
                raise LookupError("Primero configurá el link de esta búsqueda.")
            self._a.tokens_publicos.pop(config["token_hash"], None)
            config.update({**self._nuevo_token(busqueda_id), "actualizado_por": actor,
                           "actualizado_en": _iso(self._ahora_utc())})
            self._a.publico[busqueda_id] = config
        return self.link(busqueda_id)

    def _config_publica(self, token: str, equipo: str) -> tuple[str, dict[str, Any]]:
        if self._fallos_equipo.bloqueado(f"equipo:{equipo}"):
            raise ErrorPublico("demasiados", "Demasiados intentos. Esperá unos minutos y probá de nuevo.")
        token = (token or "")[:100]
        busqueda_id = self._a.tokens_publicos.get(_resumen(token)) if re.fullmatch(r"[A-Za-z0-9_-]{40,100}", token) else None
        config = self._a.publico.get(busqueda_id) if busqueda_id else None
        if not busqueda_id or not config or config.get("token_hash") != _resumen(token) \
                or busqueda_id not in self._busquedas:
            self._fallos_equipo.sumar(f"equipo:{equipo}")
            raise ErrorPublico("codigo", "Este link de postulación no es válido.")
        if not self._vigente(config):
            raise ErrorPublico("vencido", "Esta búsqueda ya no recibe postulaciones. ¡Gracias por tu interés!")
        return busqueda_id, config

    def abrir_publico(self, token: str, equipo: str) -> dict[str, Any]:
        busqueda_id, config = self._config_publica(token, equipo)
        self._p()
        parametros = self.parametros()
        momento = int(time.time())
        return {"busqueda": self._busquedas[busqueda_id].nombre,
                "preguntas": [{k: p[k] for k in ("id", "texto", "tipo", "opciones", "obligatoria")}
                              for p in config["preguntas"]],
                "consentimiento": parametros["consentimiento"], "max_mb": parametros["max_mb_postulacion"],
                "formulario": f"{momento}.{self._p().firmar(f'form:{busqueda_id}:{momento}')}"}

    def _formulario_valido(self, busqueda_id: str, formulario: str) -> bool:
        momento, _, firma = (formulario or "")[:80].partition(".")
        if not momento.isdigit():
            return False
        edad = time.time() - int(momento)
        return FORMULARIO_MINIMO_S <= edad <= FORMULARIO_MAXIMO_S and hmac.compare_digest(
            self._p().firmar(f"form:{busqueda_id}:{momento}"), firma)

    def postular(self, token: str, equipo: str, formulario: str, nombre: str, telefono: str, correo: str,
                 respuestas: Mapping[str, object], consentimiento: bool, nombre_archivo: str, contenido: bytes,
                 trampa: str = "") -> dict[str, Any]:
        busqueda_id, config = self._config_publica(token, equipo)
        if self._envios_equipo.bloqueado(f"equipo:{equipo}") or self._envios_busqueda.bloqueado(busqueda_id):
            raise ErrorPublico("demasiados", "Recibimos muchas postulaciones desde este equipo. Probá más tarde.")
        if trampa or not self._formulario_valido(busqueda_id, formulario):
            self._fallos_equipo.sumar(f"equipo:{equipo}")
            raise ErrorPublico("datos", "El formulario venció. Recargá la página y completalo de nuevo.")
        if consentimiento is not True:
            raise ErrorPublico("datos", "Para postularte tenés que aceptar el uso de tus datos.")
        nombre = " ".join((nombre or "").split())[:120]
        if len(nombre) < 3:
            raise ErrorPublico("datos", "Escribí tu nombre y apellido.")
        celular = normalizar_celular(telefono)
        if not celular:
            raise ErrorPublico("datos", "El celular no es válido: escribí código de área y número, sin el 0 ni el 15.")
        correo = (correo or "").strip()[:160]
        if correo and not _CORREO.fullmatch(correo):
            raise ErrorPublico("datos", "El correo no es válido.")
        try:
            limpias = validar_respuestas(preguntas_desde(config["preguntas"]), respuestas)
        except ErrorProceso as exc:
            raise ErrorPublico("datos", str(exc)) from exc
        maximo = self.parametros()["max_mb_postulacion"] * 1024 * 1024
        if not contenido or len(contenido) > maximo:
            raise ErrorPublico("datos", f"El currículum tiene que pesar menos de {maximo // (1024 * 1024)} MB.")
        tipo = tipo_archivo(contenido)
        if tipo is None:
            raise ErrorPublico("datos", "El currículum tiene que ser un PDF o una foto (JPG, PNG o WEBP).")
        archivo = re.sub(r"[^\w .()-]", "", (nombre_archivo or "").strip())[:80] or "cv"
        if not archivo.lower().endswith(f".{tipo}") and not (tipo == "jpg" and archivo.lower().endswith(".jpeg")):
            archivo = f"{archivo}.{tipo}"
        self._envios_equipo.sumar(f"equipo:{equipo}")
        self._envios_busqueda.sumar(busqueda_id)
        p = self._p()
        cv_id = self._incorporar(archivo, contenido, f"link:{busqueda_id}:{secrets.token_hex(8)}")
        ahora = _iso(self._ahora_utc())
        clave = self._clave(busqueda_id, cv_id)
        self._a.postulaciones[clave] = {
            "busqueda_id": busqueda_id, "cv_id": cv_id, "en": ahora,
            "nombre_cif": p.cifrar(nombre), "telefono_cif": p.cifrar(celular), "telefono_hmac": p.indice(celular),
            "correo_cif": p.cifrar(correo) if correo else None,
            "respuestas_cif": p.cifrar(json.dumps(limpias, ensure_ascii=False)),
            "consentimiento_en": ahora,
            "consentimiento_sha": hashlib.sha256(self.parametros()["consentimiento"].encode()).hexdigest(),
        }
        self._a.contactos[cv_id] = {"telefono_cif": p.cifrar(celular), "telefono_hmac": p.indice(celular),
                                    "por": "postulación por link", "en": ahora}
        nuevo = clave not in self._a.proceso
        if nuevo:
            self.mover(busqueda_id, cv_id, Etapa.NUEVO, "", "postulación por link", avisar=False, origen="LINK")
        if nuevo or not any(a["tipo"] == "recibido" and a["cv_id"] == cv_id for a in self._a.avisos):
            self._avisar("recibido", busqueda_id, cv_id, {}, secrets.token_hex(16),
                         f"seleccion:{cv_id[:24]}:{busqueda_id[:12]}:recibido", "postulación por link")
        return {"ok": True, "mensaje": "¡Listo! Recibimos tu postulación. Si avanzás te vamos a escribir por WhatsApp."}

    # --- Entrevistas -------------------------------------------------------------------------

    def _entrevistas_de(self, busqueda_id: str, cv_id: str) -> list[dict[str, Any]]:
        return sorted((e for e in self._a.entrevistas.values()
                       if e["busqueda_id"] == busqueda_id and e["cv_id"] == cv_id),
                      key=lambda e: (e["fecha"], e["hora"]))

    def _vista_entrevista(self, e: Mapping[str, Any]) -> dict[str, Any]:
        entrevistador = dict(e["entrevistador"])
        cifrado = entrevistador.pop("telefono_cif", None)
        entrevistador["telefono"] = self._protector.descifrar(cifrado) if cifrado and self._protector else ""
        evaluacion = self._a.evaluaciones.get(e["id"])
        return {**{k: v for k, v in e.items() if k != "entrevistador"}, "entrevistador": entrevistador,
                "nombre": self.nombre_de(e["cv_id"], e["busqueda_id"]),
                "busqueda": getattr(self._busquedas.get(e["busqueda_id"]), "nombre", ""),
                "evaluacion": self._vista_evaluacion(evaluacion) if evaluacion else None}

    @staticmethod
    def _validar_cita(fecha: date, hora: str, lugar: str, entrevistador: Mapping[str, str]) -> tuple[str, dict]:
        if not _HORA.fullmatch(hora or ""):
            raise ErrorProceso("La hora tiene que ser HH:MM.")
        lugar = " ".join((lugar or "").split())[:200]
        if len(lugar) < 3:
            raise ErrorProceso("Escribí el lugar de la entrevista.")
        nombre = " ".join(str(entrevistador.get("nombre") or "").split())[:120]
        if len(nombre) < 2:
            raise ErrorProceso("Escribí quién entrevista.")
        return lugar, {"nombre": nombre, "usuario": str(entrevistador.get("usuario") or "").strip()[:120]}

    def agendar(self, busqueda_id: str, cv_id: str, fecha: date, hora: str, lugar: str,
                entrevistador: Mapping[str, str], actor: str, avisar: bool = True) -> dict[str, Any]:
        self._busqueda(busqueda_id)
        if fecha < self._hoy():
            raise ErrorProceso("La fecha de la entrevista ya pasó.")
        lugar, persona = self._validar_cita(fecha, hora, lugar, entrevistador)
        persona["telefono_cif"] = self._telefono_entrevistador(entrevistador)
        registro = self.registro(busqueda_id, cv_id)
        if registro and registro["etapa"] in {Etapa.CONTRATADO, Etapa.DESCARTADO}:
            raise ErrorProceso("Ese postulante ya está contratado o descartado en esta búsqueda.")
        if not registro or registro["etapa"] in {Etapa.NUEVO, Etapa.PRESELECCIONADO}:
            self.mover(busqueda_id, cv_id, Etapa.ENTREVISTA, "", actor, avisar=False)
        ahora = _iso(self._ahora_utc())
        entrevista = {"id": secrets.token_hex(16), "busqueda_id": busqueda_id, "cv_id": cv_id,
                      "fecha": fecha.isoformat(), "hora": hora, "lugar": lugar, "entrevistador": persona,
                      "estado": "CITADA", "version": 1, "creado_por": actor, "creado_en": ahora,
                      "historial": [{"estado": "CITADA", "por": actor, "en": ahora, "detalle": "citado"}],
                      "recordatorio": None}
        self._a.entrevistas[entrevista["id"]] = entrevista
        if avisar:
            self._citar(entrevista, actor)
        return self._vista_entrevista(self._a.entrevistas[entrevista["id"]])

    def _telefono_entrevistador(self, entrevistador: Mapping[str, str]) -> bytes | None:
        crudo = str(entrevistador.get("telefono") or "").strip()
        if not crudo:
            return None
        celular = normalizar_celular(crudo)
        if not celular:
            raise ErrorProceso("El celular de quien entrevista no es válido.")
        return self._p().cifrar(celular)

    def _citar(self, entrevista: dict[str, Any], actor: str, tipo: str = "entrevista") -> dict[str, Any]:
        dia = date.fromisoformat(entrevista["fecha"])
        aviso = self._avisar(tipo, entrevista["busqueda_id"], entrevista["cv_id"],
                             {"fecha": _fecha_larga(dia), "hora": entrevista["hora"], "lugar": entrevista["lugar"]},
                             entrevista["id"],
                             f"seleccion:{entrevista['id']}:{tipo}:{entrevista['version']}", actor)
        return aviso

    def reprogramar(self, entrevista_id: str, fecha: date, hora: str, lugar: str, entrevistador: Mapping[str, str],
                    actor: str, avisar: bool = True) -> dict[str, Any]:
        entrevista = self._a.entrevistas.get(entrevista_id)
        if entrevista is None:
            raise LookupError("Entrevista inexistente")
        if entrevista["estado"] not in ENTREVISTA_ABIERTA:
            raise ErrorProceso("Esa entrevista ya está cerrada.")
        if fecha < self._hoy():
            raise ErrorProceso("La fecha de la entrevista ya pasó.")
        lugar, persona = self._validar_cita(fecha, hora, lugar, entrevistador)
        nuevo_tel = self._telefono_entrevistador(entrevistador)
        persona["telefono_cif"] = nuevo_tel if nuevo_tel is not None else entrevista["entrevistador"].get("telefono_cif")
        ahora = _iso(self._ahora_utc())
        entrevista.update({"fecha": fecha.isoformat(), "hora": hora, "lugar": lugar, "entrevistador": persona,
                           "estado": "CITADA", "version": entrevista["version"] + 1, "recordatorio": None})
        entrevista["historial"].append({"estado": "CITADA", "por": actor, "en": ahora,
                                        "detalle": f"reprogramada al {fecha:%d/%m} {hora}"})
        self._a.entrevistas[entrevista_id] = entrevista
        if avisar:
            self._citar(entrevista, actor)
        return self._vista_entrevista(entrevista)

    def estado_entrevista(self, entrevista_id: str, estado: str, actor: str) -> dict[str, Any]:
        entrevista = self._a.entrevistas.get(entrevista_id)
        if entrevista is None:
            raise LookupError("Entrevista inexistente")
        estado = estado.upper()
        if estado not in ESTADOS_ENTREVISTA:
            raise ErrorProceso("Estado de entrevista inexistente.")
        entrevista["estado"] = estado
        entrevista["historial"].append({"estado": estado, "por": actor, "en": _iso(self._ahora_utc()), "detalle": ""})
        self._a.entrevistas[entrevista_id] = entrevista
        return self._vista_entrevista(entrevista)

    def agenda(self, desde: date | None, hasta: date | None) -> list[dict[str, Any]]:
        desde = desde or self._hoy()
        hasta = hasta or desde + timedelta(days=60)
        if desde > hasta:
            raise ErrorProceso("La fecha «Desde» no puede ser posterior a «Hasta».")
        filas = [self._vista_entrevista(e) for e in self._a.entrevistas.values()
                 if desde.isoformat() <= e["fecha"] <= hasta.isoformat()]
        return sorted(filas, key=lambda e: (e["fecha"], e["hora"]))

    # --- Evaluación del entrevistador ---------------------------------------------------------

    def crear_enlace_evaluacion(self, entrevista_id: str, actor: str, enviar_whatsapp: bool) -> dict[str, Any]:
        entrevista = self._a.entrevistas.get(entrevista_id)
        if entrevista is None:
            raise LookupError("Entrevista inexistente")
        if entrevista_id in self._a.evaluaciones:
            raise ErrorProceso("La evaluación de esta entrevista ya está cargada.")
        self._p()
        with self._bloqueo:
            anterior = entrevista.get("token_evaluacion")
            if anterior:
                self._a.tokens_evaluacion.pop(anterior, None)
            token = secrets.token_urlsafe(32)
            vence = self._ahora_utc() + timedelta(days=self.parametros()["dias_enlace_evaluacion"])
            self._a.tokens_evaluacion[_resumen(token)] = {"entrevista_id": entrevista_id, "vence": _iso(vence),
                                                          "creado_por": actor, "creado_en": _iso(self._ahora_utc())}
            entrevista["token_evaluacion"] = _resumen(token)
            self._a.entrevistas[entrevista_id] = entrevista
        url = f"{self._url}/evaluacion/?t={token}"
        aviso = None
        if enviar_whatsapp:
            cifrado = entrevista["entrevistador"].get("telefono_cif")
            telefono = self._p().descifrar(cifrado) if cifrado else None
            if not telefono:
                raise ErrorProceso("Cargá el celular de quien entrevista para mandarle el enlace.")
            postulante = self.nombre_de(entrevista["cv_id"], entrevista["busqueda_id"])
            busqueda = self._busqueda(entrevista["busqueda_id"]).nombre
            texto = (f"Hola, {entrevista['entrevistador']['nombre']}. Te pedimos tu evaluación de la entrevista a "
                     f"{postulante} para {busqueda}. Completala acá: {url} (vence en "
                     f"{self.parametros()['dias_enlace_evaluacion']} días).")
            aviso = self._avisar("evaluacion", entrevista["busqueda_id"], None, {}, entrevista_id,
                                 f"seleccion:{entrevista_id}:evaluacion:{_resumen(token)[:12]}", actor,
                                 telefono=telefono, texto=texto,
                                 parametros=[entrevista["entrevistador"]["nombre"], postulante, busqueda, token])
        return {"url": url, "vence": _iso(vence), "aviso": aviso}

    def _token_evaluacion(self, token: str, equipo: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
        if self._fallos_equipo.bloqueado(f"equipo:{equipo}"):
            raise ErrorPublico("demasiados", "Demasiados intentos. Esperá unos minutos y probá de nuevo.")
        token = (token or "")[:100]
        datos = self._a.tokens_evaluacion.get(_resumen(token)) if re.fullmatch(r"[A-Za-z0-9_-]{40,100}", token) else None
        entrevista = self._a.entrevistas.get(datos["entrevista_id"]) if datos else None
        if not datos or not entrevista or entrevista.get("token_evaluacion") != _resumen(token):
            self._fallos_equipo.sumar(f"equipo:{equipo}")
            raise ErrorPublico("codigo", "Este enlace de evaluación no es válido.")
        if _desde_iso(datos["vence"]) < self._ahora_utc():
            raise ErrorPublico("vencido", "Este enlace venció. Pedile uno nuevo a Recursos Humanos.")
        return _resumen(token), datos, entrevista

    def abrir_evaluacion(self, token: str, equipo: str) -> dict[str, Any]:
        _, _, entrevista = self._token_evaluacion(token, equipo)
        return {"busqueda": self._busqueda(entrevista["busqueda_id"]).nombre,
                "postulante": self.nombre_de(entrevista["cv_id"], entrevista["busqueda_id"]),
                "fecha": entrevista["fecha"], "hora": entrevista["hora"],
                "entrevistador": entrevista["entrevistador"]["nombre"],
                "criterios": self.parametros()["criterios_evaluacion"],
                "cargada": entrevista["id"] in self._a.evaluaciones}

    def _guardar_evaluacion(self, entrevista: Mapping[str, Any], puntajes: Mapping[str, object], comentario: str,
                            recomienda: object, por: str, via: str) -> dict[str, Any]:
        criterios = self.parametros()["criterios_evaluacion"]
        limpios, comentario, recomienda = validar_evaluacion(criterios, puntajes, comentario, recomienda)
        with self._bloqueo:
            if entrevista["id"] in self._a.evaluaciones:
                raise ErrorProceso("La evaluación de esta entrevista ya está cargada.")
            evaluacion = {"entrevista_id": entrevista["id"], "busqueda_id": entrevista["busqueda_id"],
                          "cv_id": entrevista["cv_id"], "puntajes": limpios, "recomienda": recomienda,
                          "comentario_cif": self._p().cifrar(comentario) if comentario else None,
                          "por": por, "en": _iso(self._ahora_utc()), "via": via}
            self._a.evaluaciones[entrevista["id"]] = evaluacion
        return self._vista_evaluacion(evaluacion)

    def cargar_evaluacion_publica(self, token: str, equipo: str, puntajes: Mapping[str, object], comentario: str,
                                  recomienda: object) -> dict[str, Any]:
        with self._bloqueo:  # dos envíos simultáneos del mismo enlace: sólo vale el primero
            resumen, _, entrevista = self._token_evaluacion(token, equipo)
            try:
                self._guardar_evaluacion(entrevista, puntajes, comentario, recomienda,
                                         entrevista["entrevistador"]["nombre"], "enlace")
            except ErrorProceso as exc:
                raise ErrorPublico("datos", str(exc)) from exc
            self._a.tokens_evaluacion.pop(resumen, None)  # un solo uso
        return {"ok": True, "mensaje": "¡Gracias! Tu evaluación quedó registrada."}

    def cargar_evaluacion_gestion(self, entrevista_id: str, puntajes: Mapping[str, object], comentario: str,
                                  recomienda: object, actor: str) -> dict[str, Any]:
        entrevista = self._a.entrevistas.get(entrevista_id)
        if entrevista is None:
            raise LookupError("Entrevista inexistente")
        vista = self._guardar_evaluacion(entrevista, puntajes, comentario, recomienda, actor, "gestion")
        if entrevista.get("token_evaluacion"):
            self._a.tokens_evaluacion.pop(entrevista["token_evaluacion"], None)
        return vista

    def _vista_evaluacion(self, e: Mapping[str, Any]) -> dict[str, Any]:
        comentario = self._protector.descifrar(e.get("comentario_cif")) if self._protector else ""
        return {k: v for k, v in e.items() if k != "comentario_cif"} | {
            "comentario": comentario, "promedio": promedio(e["puntajes"])}

    def _evaluaciones_por_cv(self, busqueda_id: str) -> dict[str, list[dict[str, Any]]]:
        salida: dict[str, list[dict[str, Any]]] = {}
        for e in self._a.evaluaciones.values():
            if e["busqueda_id"] == busqueda_id:
                salida.setdefault(e["cv_id"], []).append(e)
        return salida

    def evaluaciones(self, busqueda_id: str) -> list[dict[str, Any]]:
        self._busqueda(busqueda_id)
        filas = []
        for e in self._a.evaluaciones.values():
            if e["busqueda_id"] != busqueda_id:
                continue
            entrevista = self._a.entrevistas.get(e["entrevista_id"]) or {}
            filas.append({**self._vista_evaluacion(e), "nombre": self.nombre_de(e["cv_id"], busqueda_id),
                          "fecha": entrevista.get("fecha"),
                          "entrevistador": (entrevista.get("entrevistador") or {}).get("nombre")})
        return sorted(filas, key=lambda f: f["en"], reverse=True)

    # --- Ingreso ----------------------------------------------------------------------------

    def ingresos(self, busqueda_id: str) -> list[dict[str, Any]]:
        self._busqueda(busqueda_id)
        return [{**i, "nombre": self.nombre_de(i["cv_id"], busqueda_id)}
                for i in self._a.ingresos.values() if i["busqueda_id"] == busqueda_id]

    def marcar_item(self, busqueda_id: str, cv_id: str, clave_item: str, hecho: bool, nota: str, dni: str,
                    actor: str) -> dict[str, Any]:
        clave = self._clave(busqueda_id, cv_id)
        with self._bloqueo:
            ingreso = self._a.ingresos.get(clave)
            if ingreso is None:
                raise LookupError("Ese postulante no tiene ingreso (todavía no está contratado).")
            item = next((i for i in ingreso["items"] if i["clave"] == clave_item), None)
            if item is None:
                raise LookupError("Paso de ingreso inexistente")
            nota = " ".join((nota or "").split())[:300]
            digitos = re.sub(r"\D", "", dni or "")
            if digitos:
                if not 7 <= len(digitos) <= 8:
                    raise ErrorProceso("El DNI tiene 7 u 8 números.")
                legajo = self._legajo_por_dni(digitos) if self._legajo_por_dni else None
                if legajo is None:
                    raise ErrorProceso("Ese DNI todavía no figura en el Excel de Nexus cargado.")
                nota, hecho = f"Legajo {legajo} en Nexus", True
            item.update({"hecho": bool(hecho), "nota": nota,
                         "por": actor if hecho else None, "en": _iso(self._ahora_utc()) if hecho else None})
            ingreso.setdefault("historial", []).append({"item": clave_item, "hecho": bool(hecho), "por": actor,
                                                        "en": _iso(self._ahora_utc())})
            self._a.ingresos[clave] = ingreso
        return {**ingreso, "nombre": self.nombre_de(cv_id, busqueda_id)}

    # --- Métricas ---------------------------------------------------------------------------

    def metricas(self, busqueda_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        busqueda = self._busqueda(busqueda_id)
        filas = []
        por_origen: dict[str, int] = {}
        por_etapa = {e.value: 0 for e in ETAPAS}
        dias: list[int] = []
        desde_apertura: list[int] = []
        ahora = self._ahora_utc()
        for registro in list(self._a.proceso.values()):
            if registro["busqueda_id"] != busqueda_id:
                continue
            origen = registro.get("origen") or "CORREO"
            por_origen[origen] = por_origen.get(origen, 0) + 1
            por_etapa[registro["etapa"]] = por_etapa.get(registro["etapa"], 0) + 1
            fin = _desde_iso(registro["en"]) if registro["etapa"] == Etapa.CONTRATADO else ahora
            if registro["etapa"] == Etapa.CONTRATADO:
                dias.append(dias_entre(_desde_iso(registro["ingreso_en"]), fin))
                desde_apertura.append(dias_entre(busqueda.definido_en, fin))
            filas.append({"nombre": self.nombre_de(registro["cv_id"], busqueda_id), "origen": origen,
                          "origen_nombre": ORIGENES.get(origen, origen), "etapa": registro["etapa"],
                          "etapa_nombre": NOMBRE_ETAPA[Etapa(registro["etapa"])], "etapa_desde": registro["en"],
                          "ingreso_en": registro["ingreso_en"],
                          "dias": dias_entre(_desde_iso(registro["ingreso_en"]), fin)})
        metricas = {
            "busqueda": busqueda.nombre, "postulantes": len(filas), "contratados": por_etapa[Etapa.CONTRATADO],
            "por_origen": [{"origen": o, "nombre": ORIGENES[o], "cantidad": por_origen.get(o, 0)}
                           for o in ("CORREO", "WHATSAPP", "LINK", "LOTE", "CARPETA_CHIMBAS")
                           if por_origen.get(o) or o != "CARPETA_CHIMBAS"],
            "por_etapa": [{"etapa": e.value, "nombre": NOMBRE_ETAPA[e], "cantidad": por_etapa[e.value]} for e in ETAPAS],
            "dias_hasta_contratar": resumen_dias(dias),
            "dias_desde_apertura": resumen_dias(desde_apertura),
            "entrevistas": sum(1 for e in self._a.entrevistas.values() if e["busqueda_id"] == busqueda_id),
            "evaluaciones": sum(1 for e in self._a.evaluaciones.values() if e["busqueda_id"] == busqueda_id),
        }
        return metricas, sorted(filas, key=lambda f: f["ingreso_en"])

    # --- Sincronización con el bot y recordatorios --------------------------------------------

    def sincronizar(self) -> dict[str, int]:
        """Respuestas de los postulantes (Confirmo / Necesito otro horario / BAJA) y recordatorios."""
        atendidas = 0
        filas = self._puerta.respuestas()
        for fila in filas:
            respuesta = str(fila.get("respuesta") or "")
            telefono = str(fila.get("telefono") or "")
            if respuesta == "baja" and telefono and self._protector is not None:
                self._a.bajas[self._protector.indice(telefono)] = {"en": _iso(self._ahora_utc()), "origen": "whatsapp"}
            entrevista = self._a.entrevistas.get(str(fila.get("ref") or ""))
            if entrevista and respuesta in {"confirma", "otro_horario"} and entrevista["estado"] in ENTREVISTA_ABIERTA:
                estado = "CONFIRMADA" if respuesta == "confirma" else "PIDE_OTRO_HORARIO"
                entrevista["estado"] = estado
                entrevista["historial"].append({"estado": estado, "por": "postulante (WhatsApp)",
                                                "en": _iso(self._ahora_utc()), "detalle": ""})
                self._a.entrevistas[entrevista["id"]] = entrevista
            atendidas += 1
        self._puerta.confirmar_respuestas([int(f["id"]) for f in filas])
        return {"respuestas": atendidas, "recordatorios": self.recordatorios()}

    def recordatorios(self) -> int:
        ahora = self._ahora().astimezone(ZONA)
        if ahora.hour < int(self.parametros()["hora_recordatorio"]):
            return 0
        manana = (ahora.date() + timedelta(days=1)).isoformat()
        enviados = 0
        for entrevista in list(self._a.entrevistas.values()):
            if entrevista["fecha"] != manana or entrevista["estado"] not in {"CITADA", "CONFIRMADA"} \
                    or entrevista.get("recordatorio"):
                continue
            entrevista["recordatorio"] = _iso(self._ahora_utc())
            self._a.entrevistas[entrevista["id"]] = entrevista
            self._citar(entrevista, "recordatorio automático", "recordatorio")
            enviados += 1
        return enviados

    # --- Retención de CV ---------------------------------------------------------------------

    def _contratados(self) -> set[str]:
        contratados = {r["cv_id"] for r in self._a.proceso.values() if r["etapa"] == Etapa.CONTRATADO}
        return contratados | {cv for cv in self._estados if (self._estados.get(cv) or {}).get("estado") == "CONTRATADO"}

    def candidatos_retencion(self) -> list[str]:
        meses = int(self.parametros()["retencion_meses"])
        corte = restar_meses(self._hoy(), meses)
        contratados = self._contratados()
        actividad: dict[str, datetime] = {}
        for registro in self._a.proceso.values():
            momento = _desde_iso(registro["en"])
            actividad[registro["cv_id"]] = max(actividad.get(registro["cv_id"], momento), momento)
        candidatos = []
        for original in self._originales.listar_originales():
            if original.id in contratados:
                continue
            ultima = max(original.incorporado_en, actividad.get(original.id, original.incorporado_en))
            if ultima.astimezone(ZONA).date() < corte:
                candidatos.append(original.id)
        return candidatos

    def vista_retencion(self) -> dict[str, Any]:
        parametros = self.parametros()
        return {"activa": parametros["retencion_activa"], "meses": parametros["retencion_meses"],
                "candidatos": len(self.candidatos_retencion()),
                "corte": restar_meses(self._hoy(), int(parametros["retencion_meses"])).isoformat(),
                "ejecuciones": list(self._a.retencion)[-20:][::-1], "borrados_total": len(self._a.retenidos)}

    def ejecutar_retencion(self, actor: str, automatica: bool = False) -> dict[str, Any]:
        """Borra el CV y los datos personales de quien no fue contratado y no tuvo movimiento en el
        plazo de Parámetros. Quedan sólo las etapas sin datos personales (para las métricas)."""
        with self._bloqueo:
            candidatos = self.candidatos_retencion()
            ahora = _iso(self._ahora_utc())
            for cv_id in candidatos:
                self._originales.eliminar_original(cv_id)
                self._datos_cv.borrar(cv_id)
                self._a.contactos.pop(cv_id, None)
                for clave in [c for c in self._a.postulaciones if str(c).endswith(f":{cv_id}")]:
                    anterior = self._a.postulaciones.get(clave) or {}
                    self._a.postulaciones[clave] = {"busqueda_id": anterior.get("busqueda_id"), "cv_id": cv_id,
                                                    "en": anterior.get("en"), "anonimizada": True}
                for clave in [c for c in self._a.proceso if str(c).endswith(f":{cv_id}")]:
                    registro = self._a.proceso.get(clave)
                    if registro and registro.get("motivo"):
                        self._a.proceso[clave] = {**registro, "motivo": "(borrado por retención)"}
                for entrevista_id, evaluacion in list(self._a.evaluaciones.items()):
                    if evaluacion["cv_id"] == cv_id and evaluacion.get("comentario_cif"):
                        self._a.evaluaciones[entrevista_id] = {**evaluacion, "comentario_cif": None}
                self._a.retenidos[cv_id] = {"en": ahora, "por": actor}
            ejecucion = {"en": ahora, "por": actor, "automatica": automatica, "borrados": len(candidatos),
                         "meses": self.parametros()["retencion_meses"]}
            self._a.retencion.append(ejecucion)
        _registro.info("Retención de CV: %s borrados (%s)", len(candidatos), actor)
        return ejecucion

    def retencion_diaria(self) -> dict[str, Any] | None:
        """Una vez por día, después de las 3, si está prendida en Parámetros."""
        ahora = self._ahora().astimezone(ZONA)
        if not self.parametros()["retencion_activa"] or ahora.hour < 3:
            return None
        hoy = ahora.date().isoformat()
        if any(e.get("automatica") and _desde_iso(e["en"]).astimezone(ZONA).date().isoformat() == hoy
               for e in self._a.retencion):
            return None
        return self.ejecutar_retencion("retención automática", automatica=True)

    def tarea_periodica(self) -> None:
        for paso in (self.sincronizar, self.retencion_diaria):
            try:
                paso()
            except Exception:  # noqa: BLE001 - el ciclo no se corta por un error puntual
                _registro.exception("Selección: falló %s", paso.__name__)


def iniciar(servicio: ProcesoSeleccion, cada_segundos: int) -> threading.Thread:
    def ciclo() -> None:
        while True:
            threading.Event().wait(cada_segundos)
            servicio.tarea_periodica()

    hilo = threading.Thread(target=ciclo, name="seleccion-proceso", daemon=True)
    hilo.start()
    return hilo
