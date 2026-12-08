from __future__ import annotations

import json
from datetime import UTC, date, datetime
from html import escape
from uuid import UUID, uuid5

from suite_juviar.plataforma.firma.domain.entidades import MetodoFirmaElectronica
from suite_juviar.plataforma.firma.domain.puertos import MotorDeFirma
from suite_juviar.plataforma.presentacion import marca_prueba

from ..domain.modelos import (
    AlertaSupervisor,
    AnulacionAsistencia,
    Asistencia,
    Dictado,
    Participante,
)
from ..domain.puertos import ConfiguracionAsistencia, PadronPersonal, RepositorioCapacitacion

ESPACIO_DOCUMENTOS = UUID("aa1d75e7-1789-4ff5-b7d6-e5c3e040c6ce")


class RegistrarAsistencia:
    def __init__(self, repositorio: RepositorioCapacitacion, firma: MotorDeFirma) -> None:
        self._repositorio = repositorio
        self._firma = firma

    async def ejecutar(
        self,
        dictado_id: str,
        participante: Participante,
        presente: bool,
        metodo: MetodoFirmaElectronica | None = None,
        evidencia: bytes | None = None,
        momento: datetime | None = None,
    ) -> Asistencia:
        """`momento`: la hora real en que firmó en el celular (cargada sin señal y enviada después)."""
        dictado = self._repositorio.obtener_dictado(dictado_id)
        if dictado is None:
            raise ValueError("No existe el dictado")
        firma_id = None
        estado = "AUSENTE"
        if presente and metodo is None:
            estado = "PENDIENTE_FIRMA_PAPEL"
        elif presente:
            if not evidencia:
                raise ValueError("La asistencia electrónica requiere evidencia")
            contenido = json.dumps(
                {
                    "dictado": dictado.id,
                    "tema": dictado.tema_id,
                    "fecha": dictado.fecha.isoformat(),
                    "legajo": participante.legajo,
                    "marca": "DOCUMENTO DE PRUEBA - SIN VALIDEZ LEGAL",
                },
                sort_keys=True,
            ).encode()
            firma = await self._firma.firmar_como_trabajador(
                uuid5(ESPACIO_DOCUMENTOS, f"{dictado.id}:{participante.legajo}"),
                contenido,
                participante.legajo,
                metodo,
                evidencia,
            )
            firma_id = firma.id
            estado = self._firma.estado
        asistencia = Asistencia(dictado_id, participante, presente, firma_id, estado,
                                registrada_en=datetime.now(UTC) if momento else None,
                                hora_dispositivo=momento.isoformat() if momento else None)
        self._repositorio.guardar_asistencia(asistencia)
        return asistencia


class ReportesCapacitacion:
    def __init__(
        self,
        repositorio: RepositorioCapacitacion,
        configuracion: ConfiguracionAsistencia,
    ) -> None:
        self._repositorio = repositorio
        self._configuracion = configuracion

    def resumen_tema(self, tema_id: str, corte: date | None = None) -> dict[str, object]:
        dictados = self._repositorio.dictados_del_tema(tema_id)
        convocados = {legajo for d in dictados for legajo in d.convocados}
        asistentes = {
            a.participante.legajo
            for d in dictados
            for a in self._repositorio.asistencias_del_dictado(d.id)
            if a.presente
        }
        tiene_convocatoria = any(d.convocatoria_tipo for d in dictados)
        porcentaje = (
            round(100 * len(asistentes & convocados) / len(convocados), 2)
            if tiene_convocatoria and convocados
            else None
        )
        return {
            "tema_id": tema_id,
            "asistentes": len(asistentes),
            "convocados": len(convocados) if tiene_convocatoria else None,
            "porcentaje": porcentaje,
            "convocatoria": [
                {
                    "dictado_id": d.id,
                    "tipo": d.convocatoria_tipo,
                    "detalle": d.convocatoria_detalle,
                    "cantidad": len(d.convocados),
                }
                for d in dictados
                if d.convocatoria_tipo
            ],
            "fecha_corte": (corte or datetime.now(UTC).date()).isoformat(),
        }

    def porcentaje_tema(self, tema_id: str) -> float | None:
        return self.resumen_tema(tema_id)["porcentaje"]  # type: ignore[return-value]

    def porcentaje_persona(self, legajo: str) -> float | None:
        temas_convocados = {
            d.tema_id
            for tema in self._temas()
            for d in self._repositorio.dictados_del_tema(tema.id)
            if legajo in d.convocados
        }
        if not temas_convocados:
            return None
        temas_asistidos = {
            d.tema_id
            for a in self._repositorio.todas_las_asistencias()
            if a.participante.legajo == legajo
            and a.presente
            and (d := self._repositorio.obtener_dictado(a.dictado_id)) is not None
        }
        return round(100 * len(temas_asistidos & temas_convocados) / len(temas_convocados), 2)

    def horas_por_persona(self, legajo: str, anio: int) -> float:
        temas_contados: set[str] = set()
        for asistencia in self._repositorio.todas_las_asistencias():
            if asistencia.participante.legajo != legajo or not asistencia.presente:
                continue
            dictado = self._repositorio.obtener_dictado(asistencia.dictado_id)
            if dictado is None or dictado.fecha.year != anio:
                continue
            tema = self._repositorio.obtener_tema(dictado.tema_id)
            if tema:
                temas_contados.add(tema.id)
        return sum(
            self._repositorio.obtener_tema(t).horas
            for t in temas_contados
            if self._repositorio.obtener_tema(t)
        )

    def alertas_supervisores(self) -> list[AlertaSupervisor]:
        por_tema_y_legajo: dict[tuple[str, str], Participante] = {}
        for asistencia in self._repositorio.todas_las_asistencias():
            if not asistencia.participante.supervisor:
                continue
            dictado = self._repositorio.obtener_dictado(asistencia.dictado_id)
            if dictado:
                por_tema_y_legajo[(dictado.tema_id, asistencia.participante.legajo)] = (
                    asistencia.participante
                )
        return [
            AlertaSupervisor(tema, legajo, porcentaje, self._configuracion.umbral_supervisor)
            for (tema, legajo), _ in por_tema_y_legajo.items()
            if (porcentaje := self.porcentaje_persona_tema(legajo, tema)) is not None
            and porcentaje < self._configuracion.umbral_supervisor
        ]

    def recapacitaciones(self, corte: date | None = None) -> list[dict[str, object]]:
        fecha_corte = corte or datetime.now(UTC).date()
        ultimas: dict[tuple[str, str], tuple[date, str]] = {}
        for asistencia in self._repositorio.todas_las_asistencias():
            if not asistencia.presente:
                continue
            dictado = self._repositorio.obtener_dictado(asistencia.dictado_id)
            tema = self._repositorio.obtener_tema(dictado.tema_id) if dictado else None
            if not dictado or not tema or tema.periodicidad_meses is None:
                continue
            clave = (tema.id, asistencia.participante.legajo)
            if clave not in ultimas or dictado.fecha > ultimas[clave][0]:
                ultimas[clave] = (dictado.fecha, asistencia.participante.nombre_completo)
        avisos = []
        for (tema_id, legajo), (ultima, nombre) in ultimas.items():
            tema = self._repositorio.obtener_tema(tema_id)
            if tema is None or tema.periodicidad_meses is None:
                continue
            indice = ultima.year * 12 + ultima.month - 1 + tema.periodicidad_meses
            vencimiento = date(indice // 12, indice % 12 + 1, min(ultima.day, 28))
            if vencimiento <= fecha_corte:
                avisos.append({"tema_id": tema_id, "tema": tema.nombre, "legajo": legajo,
                               "nombre": nombre, "ultima_asistencia": ultima.isoformat(),
                               "recapacitar_desde": vencimiento.isoformat(), "dueno_periodicidad": "Higiene y Seguridad"})
        return avisos

    def informe_anual(
        self,
        anio: int,
        padron: PadronPersonal | None,
        empresa: str | None = None,
        sector: str | None = None,
    ) -> dict[str, object]:
        """Historial del año por trabajador y quiénes del padrón no recibieron ninguna capacitación."""
        personas = {p.legajo: p for p in (padron.buscar(empresa=empresa, sector=sector) if padron else [])}
        filtrado = bool(empresa or sector)
        por_legajo: dict[str, list[tuple[Dictado, Asistencia]]] = {}
        for asistencia in self._repositorio.todas_las_asistencias():
            if not asistencia.presente:
                continue
            dictado = self._repositorio.obtener_dictado(asistencia.dictado_id)
            if dictado is None or dictado.fecha.year != anio:
                continue
            legajo = asistencia.participante.legajo
            # Con filtro de empresa o sector sólo entra quien el padrón ubica ahí.
            if filtrado and legajo not in personas:
                continue
            por_legajo.setdefault(legajo, []).append((dictado, asistencia))
        trabajadores = []
        for legajo, registros in por_legajo.items():
            # Sólo el personal activo aporta datos de la ficha; el resto, el nombre anotado.
            persona = personas.get(legajo)
            registros.sort(key=lambda r: r[0].fecha)
            temas = {d.tema_id: self._repositorio.obtener_tema(d.tema_id) for d, _ in registros}
            trabajadores.append({
                "legajo": legajo,
                "nombre_completo": persona.nombre_completo if persona else registros[-1][1].participante.nombre_completo,
                "empresa": persona.empresa if persona else "",
                "sector": persona.sector if persona else "",
                "puesto": persona.puesto if persona else "",
                # Activo hoy; quien ya no está sigue apareciendo con su historial.
                "en_padron": legajo in personas,
                # Un tema suma sus horas una sola vez en el año, aunque se repita.
                "horas": sum(t.horas for t in temas.values() if t),
                "capacitaciones": [
                    {
                        "fecha": d.fecha.isoformat(),
                        "tema": t.nombre if (t := temas.get(d.tema_id)) else d.tema_id,
                        "instructor": d.instructor,
                        "horas": t.horas if t else None,
                        "estado_firma": a.estado_firma,
                    }
                    for d, a in registros
                ],
            })
        trabajadores.sort(key=lambda t: (t["nombre_completo"].casefold(), t["legajo"]))
        sin_capacitacion = sorted(
            (
                {"legajo": p.legajo, "nombre_completo": p.nombre_completo, "empresa": p.empresa,
                 "sector": p.sector, "puesto": p.puesto}
                for p in personas.values() if p.legajo not in por_legajo
            ),
            key=lambda p: (p["nombre_completo"].casefold(), p["legajo"]),
        )
        return {
            "anio": anio,
            "padron_disponible": padron is not None,
            "padron_simulado": bool(padron and padron.simulada),
            "en_padron": len(personas),
            "trabajadores": trabajadores,
            "sin_capacitacion": sin_capacitacion,
            "fecha_corte": datetime.now(UTC).date().isoformat(),
        }

    def porcentaje_persona_tema(self, legajo: str, tema_id: str) -> float | None:
        dictados = self._repositorio.dictados_del_tema(tema_id)
        if not any(legajo in d.convocados for d in dictados):
            return None
        asistio = any(
            a.participante.legajo == legajo and a.presente
            for d in dictados
            for a in self._repositorio.asistencias_del_dictado(d.id)
        )
        return 100.0 if asistio else 0.0

    def _temas(self):
        temas = getattr(self._repositorio, "temas", None)
        return list(temas.values()) if temas is not None else []

    @staticmethod
    def _porcentaje(registros: list[Asistencia]) -> float:
        if not registros:
            return 0.0
        return round(100 * sum(registro.presente for registro in registros) / len(registros), 2)


class AnularAsistencia:
    def __init__(self, repositorio: RepositorioCapacitacion) -> None:
        self._repositorio = repositorio

    def ejecutar(
        self,
        dictado_id: str,
        legajo: str,
        motivo: str,
        actor: str,
    ) -> AnulacionAsistencia:
        existente = next(
            (
                asistencia
                for asistencia in self._repositorio.asistencias_del_dictado(dictado_id)
                if asistencia.participante.legajo == legajo
            ),
            None,
        )
        if existente is None:
            raise ValueError("No existe la asistencia que se intenta anular")
        anulacion = AnulacionAsistencia(
            dictado_id=dictado_id,
            legajo=legajo,
            motivo=motivo,
            anulada_por=actor,
            anulada_en=datetime.now(UTC),
        )
        self._repositorio.anular_asistencia(anulacion)
        return anulacion


def planilla_imprimible(tema: str, fecha: date, personas: list[tuple[str, str]] = (),
                        horario: str | None = None) -> str:
    """Planilla para firmar a mano; con los convocados ya impresos para poder leerla al escanearla."""
    marca = marca_prueba("DOCUMENTO DE PRUEBA - SIN VALIDEZ LEGAL")
    filas = "".join(f"{legajo} | {nombre} | | \n" for legajo, nombre in personas)
    return (
        (f"{marca}\n" if marca else "")
        + f"Tema: {tema}\nFecha: {fecha.isoformat()}\n"
        + (f"Horario: {horario}\n" if horario else "")
        + "Legajo | Apellido y nombre | Presente | Firma\n"
        + filas
    )


def planilla_html(tema: str, fecha: date, personas: list[tuple[str, str]] = (),
                  horario: str | None = None) -> str:
    """La planilla en papel para imprimir desde Gestión. No lleva el QR: el de asistencia cambia
    cada minuto y sólo se muestra en la pantalla de la sala."""
    marca = marca_prueba("DOCUMENTO DE PRUEBA - SIN VALIDEZ LEGAL")
    filas = "".join(
        f"<tr><td>{escape(legajo)}</td><td>{escape(nombre)}</td><td></td><td></td></tr>"
        for legajo, nombre in personas
    ) + "<tr><td>&nbsp;</td><td></td><td></td><td></td></tr>" * 5
    return (
        '<!DOCTYPE html><html lang="es"><head><meta charset="utf-8"><title>Planilla de asistencia</title>'
        "<style>body{font-family:system-ui,sans-serif;margin:24px;color:#111}"
        ".simulada{background:#b00020;color:#fff;padding:10px;font-weight:bold}"
        "table{width:100%;border-collapse:collapse;margin-top:16px}"
        "th,td{border:1px solid #444;padding:8px;text-align:left;height:22px}"
        "th:nth-child(3),td:nth-child(3){width:80px}th:nth-child(4),td:nth-child(4){width:200px}"
        ".nota{font-size:12px;color:#444}@media print{button{display:none}}</style></head><body>"
        + (f'<div class="simulada">{escape(marca)}</div>' if marca else "")
        + f"<h1>Planilla de asistencia</h1><p>Tema: {escape(tema)}<br>Fecha: {fecha.isoformat()}"
        + (f"<br>Horario: {escape(horario)}" if horario else "")
        + "</p><p class=\"nota\">Quien se registró con el QR de la pantalla no necesita firmar. "
        + "El QR no va impreso: cambia cada minuto y sólo se muestra en la sala.</p>"
        + "<table><thead><tr><th>Legajo</th><th>Apellido y nombre</th><th>Presente</th><th>Firma</th>"
        + f"</tr></thead><tbody>{filas}</tbody></table>"
        + '<p><button onclick="window.print()">Imprimir</button></p></body></html>'
    )
