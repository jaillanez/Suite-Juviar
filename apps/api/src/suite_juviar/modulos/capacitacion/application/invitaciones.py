"""Invitación por correo a quienes fueron convocados a un dictado."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from ..domain.modelos import Dictado, EnvioInvitacion, Tema

# (destino, asunto, cuerpo) -> False si no hay casilla configurada para mandar.
EnviarCorreo = Callable[[str, str, str], bool]
# legajo -> correo de contacto cargado en la ficha, o None.
CorreoDe = Callable[[str], str | None]

SIN_CONFIGURAR = (
    "No se mandaron las invitaciones: falta cargar la casilla de correo de RRHH en Parámetros."
)


def _fecha(dictado: Dictado) -> str:
    return dictado.fecha.strftime("%d/%m/%Y")


def asunto_invitacion(tema: Tema, dictado: Dictado) -> str:
    return f"Invitación a capacitación: {tema.nombre} · {_fecha(dictado)}"


def cuerpo_invitacion(tema: Tema, dictado: Dictado, nombre: str) -> str:
    lineas = [
        f"Hola {nombre}," if nombre else "Hola,",
        "",
        "Estás convocado/a a la siguiente capacitación:",
        "",
        f"Tema: {tema.nombre}",
        f"Fecha: {_fecha(dictado)}",
    ]
    if dictado.horario:
        lineas.append(f"Horario: {dictado.horario}")
    lineas += [
        f"Duración: {dictado.duracion_horas:g} h",
        f"Instructor: {dictado.instructor}",
        "",
        "La asistencia se firma en el lugar. Si no podés asistir, avisale a tu supervisor o a RRHH.",
        "",
        "Recursos Humanos",
    ]
    return "\n".join(lineas)


class InvitarDictado:
    def __init__(self, enviar: EnviarCorreo | None, correo_de: CorreoDe | None) -> None:
        self._enviar = enviar
        self._correo_de = correo_de

    def correo(self, legajo: str) -> str | None:
        return self._correo_de(legajo) if self._correo_de else None

    def destinatarios(self, dictado: Dictado) -> tuple[list[tuple[str, str]], list[str]]:
        """(legajo, correo) de quienes tienen correo, y legajos sin correo."""
        con, sin = [], []
        for legajo in dictado.convocados:
            correo = self.correo(legajo)
            if correo:
                con.append((legajo, correo))
            else:
                sin.append(legajo)
        return con, sin

    def ejecutar(self, tema: Tema, dictado: Dictado, nombres: dict[str, str], actor: str) -> EnvioInvitacion:
        con, sin = self.destinatarios(dictado)
        enviados, fallidos = 0, []
        configurado = True
        mensaje = ""
        for indice, (legajo, correo) in enumerate(con):
            try:
                ok = bool(self._enviar and self._enviar(
                    correo, asunto_invitacion(tema, dictado),
                    cuerpo_invitacion(tema, dictado, nombres.get(legajo, "")),
                ))
            except Exception as exc:  # noqa: BLE001 - un correo que falla no frena al resto
                if indice == 0:
                    # Si falla el primero suele ser la casilla (contraseña, red): no se insiste N veces.
                    fallidos = [lg for lg, _ in con]
                    mensaje = f"No se pudo mandar el correo: {exc}. Revisá la casilla de RRHH en Parámetros."
                    break
                fallidos.append(legajo)
                continue
            if not ok:
                configurado = False
                fallidos = [lg for lg, _ in con]
                mensaje = SIN_CONFIGURAR
                break
            enviados += 1
        if not mensaje:
            partes = [f"Invitación enviada a {enviados} de {len(dictado.convocados)} convocados."]
            if not dictado.convocados:
                partes = ["El dictado no tiene convocados: no hay a quién invitar."]
            elif not con:
                partes =["No se mandó ninguna invitación: nadie de la convocatoria tiene correo cargado."]
            if sin:
                partes.append(f"{len(sin)} sin correo cargado en el legajo.")
            if fallidos:
                partes.append(f"No se pudo mandar a {len(fallidos)}.")
            mensaje = " ".join(partes)
        return EnvioInvitacion(
            dictado_id=dictado.id, enviado_en=datetime.now(UTC), enviado_por=actor,
            invitados=len(dictado.convocados), enviados=enviados, sin_correo=tuple(sin),
            fallidos=tuple(fallidos), correo_configurado=configurado, mensaje=mensaje,
        )
