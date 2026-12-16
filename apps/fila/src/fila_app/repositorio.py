from __future__ import annotations

import re
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from modulos.fila.cupo import Reserva
from modulos.fila.cupo import validar as validar_cupo
from modulos.fila.estados import MINUTOS_VENCE_PENDIENTE
from modulos.fila.estados import validar as validar_estado
from modulos.fila.lagares import buscar as buscar_lagar
from modulos.fila.lagares import lagares_compatibles, para_lagar
from modulos.fila.orden import EnEspera, elegir_llamado, grupo, ordenar, posicion
from modulos.fila.organica import (
    EstadoOrganica,
    bloqueo,
    certificados_con_prioridad,
    es_organico,
    recibida_como,
)
from modulos.fila.patente import Conocida, fragmentos, normalizar
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .guardias import MAX_FALLOS, Sesion, hash_token, hashear, nuevo_token, vencimiento, verificar

HUELLA = "left(encode(sha256(convert_to(ticket,'UTF8')),'hex'),32) ticket_huella,"
ZONA_OPERATIVA = ZoneInfo("America/Argentina/San_Juan")
DIAS_MAXIMOS_TURNO = 60
MOTIVOS_CIERRE = {
    "patente_no_coincide",
    "no_esta_en_porton",
    "registro_duplicado",
    "datos_incorrectos",
    "se_retiro",
    "rechazado_por_planta",
    "problema_mecanico",
    "indicacion_de_planta",
    "otro",
}


def _ahora() -> datetime:
    return datetime.now(UTC)


def _validar_momento(momento: datetime) -> datetime:
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=UTC)
    ahora = _ahora()
    if momento > ahora + timedelta(minutes=2) or momento < ahora - timedelta(hours=12):
        raise ValueError("la hora de la tablet está fuera del rango permitido")
    return momento


def _dia_operativo(momento: datetime) -> date:
    return momento.astimezone(ZONA_OPERATIVA).date()


class RepositorioFila:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def conexion(self):
        return psycopg.connect(self.dsn, row_factory=dict_row)

    def ingresar_guardia(self, usuario: str, clave: str, ip: str) -> dict[str, Any]:
        ahora = _ahora()
        with self.conexion() as cn:
            fallos = cn.execute(
                """SELECT count(*) n FROM fila.intento_ingreso
                   WHERE usuario=%s AND NOT exito AND momento > now()-interval '1 hour'""",
                (usuario,),
            ).fetchone()["n"]
            guardia = cn.execute(
                """SELECT usuario,nombre,sede,clave_hash,activo,debe_cambiar_clave
                   FROM fila.guardia WHERE usuario=%s FOR UPDATE""",
                (usuario,),
            ).fetchone()
            valido = bool(
                fallos < MAX_FALLOS
                and guardia
                and guardia["activo"]
                and verificar(clave, guardia["clave_hash"])
            )
            cn.execute(
                "INSERT INTO fila.intento_ingreso(usuario,exito,ip) VALUES (%s,%s,%s)",
                (usuario, valido, ip if ip != "desconocida" else None),
            )
            if not valido:
                raise PermissionError(
                    "usuario bloqueado por una hora" if fallos >= MAX_FALLOS else "usuario o clave inválidos"
                )
            token = nuevo_token()
            vence = vencimiento(ahora)
            cn.execute(
                """INSERT INTO fila.sesion_guardia(token_hash,usuario,sede,vence)
                   VALUES (%s,%s,%s,%s)""",
                (hash_token(token), usuario, guardia["sede"], vence),
            )
            cn.execute(
                "UPDATE fila.guardia SET ultimo_ingreso=now() WHERE usuario=%s", (usuario,)
            )
        return {
            "token": token,
            "usuario": usuario,
            "nombre": guardia["nombre"],
            "sede": guardia["sede"],
            "vence": vence,
            "debe_cambiar_clave": guardia["debe_cambiar_clave"],
        }

    def sesion_guardia(self, token: str) -> Sesion | None:
        if not token:
            return None
        with self.conexion() as cn:
            fila = cn.execute(
                """SELECT s.usuario,s.sede,s.vence,g.debe_cambiar_clave
                   FROM fila.sesion_guardia s JOIN fila.guardia g USING(usuario)
                   WHERE s.token_hash=%s AND s.cerrada_en IS NULL
                     AND s.vence>now() AND g.activo""",
                (hash_token(token),),
            ).fetchone()
        return Sesion(**dict(fila)) if fila else None

    def cambiar_clave(self, usuario: str, actual: str, nueva: str) -> None:
        with self.conexion() as cn:
            fila = cn.execute(
                "SELECT clave_hash FROM fila.guardia WHERE usuario=%s AND activo FOR UPDATE",
                (usuario,),
            ).fetchone()
            if not fila or not verificar(actual, fila["clave_hash"]):
                raise PermissionError("la clave actual no coincide")
            cn.execute(
                """UPDATE fila.guardia SET clave_hash=%s,debe_cambiar_clave=false
                   WHERE usuario=%s""",
                (hashear(nueva), usuario),
            )

    def canjear_enlace_clave(self, token: str, nueva: str) -> dict[str, str] | None:
        """Enlace de WhatsApp para elegir la clave (infra/048). None si no sirve (no existe, ya se
        usó, venció o la tablet está deshabilitada): no se dice cuál de esas."""
        with self.conexion() as cn:
            fila = cn.execute(
                "SELECT cuenta, bodega FROM fila.canjear_enlace_clave_guardia(%s, %s)",
                (hash_token(token), hashear(nueva)),
            ).fetchone()
        return {"usuario": fila["cuenta"], "sede": fila["bodega"]} if fila else None

    def sede_viaje(self, viaje_id: int) -> str | None:
        with self.conexion() as cn:
            fila = cn.execute("SELECT sede FROM fila.viaje WHERE id=%s", (viaje_id,)).fetchone()
        return fila["sede"] if fila else None

    def buscar_productores(self, consulta: str) -> list[dict[str, Any]]:
        from .busqueda import terminos

        palabras = terminos(consulta)
        codigo = consulta.strip().upper()
        if not palabras and not re.fullmatch(r"[A-Z]\d{5}", codigo):
            return []
        with self.conexion() as cn:
            filas = cn.execute(
                """SELECT clientecuit,razonsocial,codigos
                   FROM fila.productor
                   WHERE (%s::text[] <> '{}' AND string_to_array(busqueda,' ') @> %s)
                      OR (%s ~ '^[A-Z][0-9]{5}$' AND %s=ANY(codigos))
                   ORDER BY ultima_entrega DESC NULLS LAST LIMIT 20""",
                (palabras, palabras, codigo, codigo),
            ).fetchall()
        return [dict(f) for f in filas]

    def copia_productores(self) -> list[dict[str, Any]]:
        with self.conexion() as cn:
            filas = cn.execute(
                """SELECT clientecuit,razonsocial,codigos,busqueda
                   FROM fila.productor ORDER BY ultima_entrega DESC NULLS LAST"""
            ).fetchall()
        return [dict(f) for f in filas]

    def variedades_sugeridas(self) -> list[str]:
        """Variedades reales ya pesadas; sólo para sugerir en el formulario del portón."""
        with self.conexion() as cn:
            filas = cn.execute(
                """SELECT DISTINCT variedad FROM consulta.descarga_publica
                   WHERE variedad IS NOT NULL ORDER BY 1 LIMIT 80"""
            ).fetchall()
        return [f["variedad"].strip() for f in filas if f["variedad"].strip()]

    def expirar(self) -> int:
        with self.conexion() as cn:
            filas = cn.execute(
                """UPDATE fila.viaje SET estado='cancelado', cerrado_en=now(),
                          motivo_cierre='vencido_sin_confirmar'
                   WHERE estado='pendiente'
                     AND registrado_en < now() - (%s * interval '1 minute')
                   RETURNING id""",
                (MINUTOS_VENCE_PENDIENTE,),
            ).fetchall()
            if filas:
                cn.executemany(
                    """INSERT INTO fila.evento(viaje_id,tipo,actor,motivo)
                       VALUES (%s,'cancelado','sistema','vencido_sin_confirmar')""",
                    [(fila["id"],) for fila in filas],
                )
        return len(filas)

    def alta_publica(
        self,
        sede: str,
        patente: str,
        productor: str,
        telefono: str | None,
        id_cliente: UUID,
        ip: str,
        variedad: str | None = None,
    ) -> dict[str, Any]:
        patente = normalizar(patente)
        ticket = secrets.token_urlsafe(32)
        with self.conexion() as cn:
            usados = cn.execute(
                """SELECT count(*) n FROM fila.evento
                   WHERE tipo='registro_publico' AND detalle->>'ip'=%s
                     AND momento > now() - interval '1 hour'""",
                (ip,),
            ).fetchone()["n"]
            if usados >= 5:
                raise PermissionError("límite de cinco registros por hora")
            fila = cn.execute(
                """INSERT INTO fila.viaje
                       (id_cliente,ticket,productor_texto,sede,patente,chofer_tel,origen,estado,
                        variedad_declarada)
                   VALUES (%s,%s,%s,%s,%s,%s,'qr','pendiente',%s)
                   ON CONFLICT (id_cliente) DO UPDATE SET id_cliente=EXCLUDED.id_cliente
                   RETURNING id,ticket,estado,patente""",
                (id_cliente, ticket, productor.strip(), sede, patente, telefono, variedad),
            ).fetchone()
            cn.execute(
                """INSERT INTO fila.evento(id_cliente,viaje_id,tipo,actor,detalle)
                   VALUES (%s,%s,'registro_publico',%s,%s)
                   ON CONFLICT (id_cliente) DO NOTHING""",
                (
                    id_cliente,
                    fila["id"],
                    f"chofer:{telefono or 'sin-telefono'}",
                    Jsonb({"ip": ip}),
                ),
            )
        return dict(fila)

    def autocompletar(self, patente: str) -> dict[str, str] | None:
        patente = normalizar(patente)
        with self.conexion() as cn:
            fila = cn.execute(
                """SELECT ultimo_chofer_nombre, ultimo_chofer_tel, ultimo_clientecuit
                   FROM fila.vehiculo WHERE patente=%s""",
                (patente,),
            ).fetchone()
        if not fila:
            return None
        nombre = (fila["ultimo_chofer_nombre"] or "").strip()
        partes = nombre.split()
        enmascarado = f"{partes[0]} {partes[1][0]}." if len(partes) > 1 else nombre
        return {"chofer": enmascarado, "productor": "Productor conocido"}

    def ticket(self, ticket: str) -> dict[str, Any] | None:
        self.expirar()
        with self.conexion() as cn:
            viaje = cn.execute(
                """SELECT id,sede,patente,estado,numero_dia,confirmado_en
                   FROM fila.viaje WHERE ticket=%s""",
                (ticket,),
            ).fetchone()
            if not viaje:
                return None
            if viaje["estado"] == "en_espera":
                fila, certificados = self._fila(cn, viaje["sede"])
                viaje["posicion"] = posicion(fila, viaje["id"], certificados)
                viaje["adelante"] = max((viaje["posicion"] or 1) - 1, 0)
        return dict(viaje)

    def _estado_organica(self, cn, sede: str) -> dict[str, Any]:
        fila = cn.execute("SELECT * FROM fila.estado_organica(%s)", (sede,)).fetchone()
        return dict(fila) if fila else {"recibe": False, "abierta": False, "prioridad": False}

    def _certificados(self, cn) -> frozenset[str]:
        return frozenset(
            fila["clientecuit"]
            for fila in cn.execute(
                """SELECT clientecuit FROM fila.productor_organico
                   WHERE vence IS NULL OR vence >= current_date"""
            ).fetchall()
        )

    def _fila(self, cn, sede: str) -> tuple[list[EnEspera], frozenset[str]]:
        """Camiones en espera y productores cuya orgánica pasa adelante en este momento."""
        filas = cn.execute(
            """SELECT v.id,v.clientecuit,v.declara_organica,v.confirmado_en,
                      (v.turno_id IS NOT NULL) con_turno,v.numero_orden,v.origen_uva,v.destino
               FROM fila.viaje v WHERE v.sede=%s AND v.estado='en_espera'""",
            (sede,),
        ).fetchall()
        estado = EstadoOrganica.desde_fila(self._estado_organica(cn, sede))
        certificados = certificados_con_prioridad(estado, self._certificados(cn))
        return [EnEspera(**dict(fila)) for fila in filas], certificados

    def _lagares(self, cn, sede: str) -> list[dict[str, Any]]:
        """Los lagares de la planta (infra/052): Gestión → Parámetros → Fila de uva."""
        fila = cn.execute("SELECT fila.lagares(%s) AS lagares", (sede,)).fetchone()
        return list(fila["lagares"] or []) if fila else []

    def _cupo_organica(self, cn, sede: str) -> dict[str, Any] | None:
        """Cupo de kilos orgánicos de la planta, si la bodega lo cargó (infra/052)."""
        fila = cn.execute("SELECT * FROM fila.cupo_organica(%s)", (sede,)).fetchone()
        if not fila or fila["cupo_kg"] is None:
            return None
        return {"cupo_kg": int(fila["cupo_kg"]), "ingresado_kg": int(fila["ingresado_kg"] or 0),
                "alcanzado": bool(fila["alcanzado"])}

    def _turno_y_numero(self, cn, sede: str, fecha: date, clientecuit: str) -> dict[str, Any]:
        """El turno que usa el camión al confirmarlo y, si el productor lo pidió por el bot, su
        número de orden vigente (infra/052). El número vale las horas de la ventana: puede ser
        de un turno de ayer. Sin número, el turno del día como siempre. También el destino del
        turno (vino o mosto) y si la uva es de finca propia o de terceros, para el lagar."""
        numero = cn.execute(
            """SELECT n.id,n.numero,n.turno_id FROM fila.numero_orden n
                 JOIN fila.turno t ON t.id=n.turno_id
               WHERE n.sede=%s AND n.clientecuit=%s AND n.estado='vigente' AND n.vence_en>=now()
                 AND t.estado='activo' AND t.camiones_usados<t.camiones
               ORDER BY n.numero FOR UPDATE OF n,t LIMIT 1""",
            (sede, clientecuit),
        ).fetchone()
        if numero:
            turno = cn.execute(
                "SELECT id,destino FROM fila.turno WHERE id=%s", (numero["turno_id"],)
            ).fetchone()
        else:
            turno = cn.execute(
                """SELECT id,destino FROM fila.turno WHERE sede=%s AND fecha=%s
                     AND clientecuit=%s AND estado='activo' AND camiones_usados < camiones
                   ORDER BY creado_en FOR UPDATE LIMIT 1""",
                (sede, fecha, clientecuit),
            ).fetchone()
        if turno:
            cn.execute(
                "UPDATE fila.turno SET camiones_usados=camiones_usados+1 WHERE id=%s",
                (turno["id"],),
            )
        propia = cn.execute(
            "SELECT %s = ANY(cuits_finca_propia) AS propia FROM fila.parametro_fila WHERE id=1",
            (clientecuit,),
        ).fetchone()
        return {
            "turno_id": turno["id"] if turno else None,
            "destino": turno["destino"] if turno else None,
            "numero_id": numero["id"] if numero else None,
            "numero_orden": numero["numero"] if numero else None,
            "origen_uva": "propia" if propia and propia["propia"] else "terceros",
        }

    @staticmethod
    def _usar_numero(cn, numero_id: int | None, viaje_id: int) -> None:
        if numero_id is not None:
            cn.execute(
                """UPDATE fila.numero_orden SET estado='usado',viaje_id=%s,usado_en=now()
                   WHERE id=%s""",
                (viaje_id, numero_id),
            )

    def tablero(self, sede: str) -> dict[str, list[dict[str, Any]]]:
        self.expirar()
        with self.conexion() as cn:
            pendientes = cn.execute(
                # ticket_huella: la consola reconoce el QR del ticket sin recibir el ticket.
                f"""SELECT id,patente,productor_texto,variedad_declarada,registrado_en,{HUELLA}
                          EXISTS (SELECT 1 FROM fila.foto_patente f WHERE f.viaje_id=v.id) foto
                   FROM fila.viaje v
                   WHERE sede=%s AND estado='pendiente' ORDER BY registrado_en""",
                (sede,),
            ).fetchall()
            fila, certificados = self._fila(cn, sede)
            por_id = {
                f["id"]: dict(f)
                for f in cn.execute(
                    f"""SELECT id,numero_dia,patente,productor_texto,variedad_declarada,
                              confirmado_en,clientecuit,declara_organica,
                              (turno_id IS NOT NULL) con_turno,numero_orden,destino,origen_uva,{HUELLA}
                              EXISTS (SELECT 1 FROM fila.foto_patente f WHERE f.viaje_id=v.id) foto
                       FROM fila.viaje v WHERE sede=%s AND estado='en_espera'""",
                    (sede,),
                ).fetchall()
            }
            todos_certificados = self._certificados(cn)
            lagares = self._lagares(cn, sede)
            espera = []
            for elemento in ordenar(fila, certificados):
                dato = por_id[elemento.id]
                dato["grupo"] = grupo(elemento, certificados)
                dato["lagares"] = lagares_compatibles(lagares, elemento.origen_uva, elemento.destino)
                dato["organico"] = es_organico(
                    dato["declara_organica"], dato["clientecuit"], todos_certificados
                )
                espera.append(dato)
            llamados = cn.execute(
                f"""SELECT id,numero_dia,patente,productor_texto,variedad_declarada,llamado_en,
                          recibida_como,numero_orden,destino,origen_uva,lagar,{HUELLA}
                          EXISTS (SELECT 1 FROM fila.foto_patente f WHERE f.viaje_id=v.id) foto
                   FROM fila.viaje v
                   WHERE sede=%s AND estado='llamado' ORDER BY llamado_en""",
                (sede,),
            ).fetchall()
            organica = self._estado_organica(cn, sede)
            cupo = self._cupo_organica(cn, sede)
            remitos = cn.execute("SELECT * FROM fila.remitos_por_salir(%s)", (sede,)).fetchall()
            recorridos = cn.execute("SELECT * FROM fila.recorridos_micro(%s)", (sede,)).fetchall()
        return {
            "pendientes": [dict(f) for f in pendientes],
            "espera": espera,
            "llamados": [dict(f) for f in llamados],
            "organica": organica,
            "cupo_organica": cupo,
            "lagares": lagares,
            "remitos": [dict(f) for f in remitos],
            "recorridos": [dict(f) for f in recorridos],
        }

    def avisar_micro(self, recorrido_id: int, sede: str, actor: str) -> dict[str, Any]:
        """«Llegó el micro»: el bot avisa por WhatsApp al personal de ese recorrido (infra/042)."""
        with self.conexion() as cn:
            try:
                fila = cn.execute(
                    "SELECT * FROM fila.avisar_llegada_micro(%s,%s,%s)", (recorrido_id, sede, actor)
                ).fetchone()
            except psycopg.errors.RaiseException as exc:
                raise ValueError(exc.diag.message_primary or "no se pudo avisar") from exc
        return dict(fila)

    def salida_remito(self, remito_id: str, sede: str, actor: str) -> dict[str, Any]:
        """La guardia deja salir lo que lleva un remito autorizado por el Encargado de Mantenimiento."""
        with self.conexion() as cn:
            try:
                fila = cn.execute(
                    "SELECT * FROM fila.marcar_salida_remito(%s,%s,%s)", (remito_id, sede, actor)
                ).fetchone()
            except psycopg.errors.RaiseException as exc:
                raise ValueError(exc.diag.message_primary or "no se pudo marcar la salida") from exc
        return dict(fila)

    def confirmar(
        self,
        viaje_id: int,
        clientecuit: str,
        clientecodigo: str | None,
        declara_organica: bool,
        productor_revision_manual: bool,
        actor: str,
        id_cliente: UUID,
        momento_cliente: datetime,
        variedad: str | None = None,
        cambiar_variedad: bool = False,
    ) -> dict[str, Any]:
        """Con cambiar_variedad=False se conserva la variedad que declaró el chofer."""
        momento_cliente = _validar_momento(momento_cliente)
        with self.conexion() as cn:
            if cn.execute("SELECT 1 FROM fila.evento WHERE id_cliente=%s", (id_cliente,)).fetchone():
                return dict(cn.execute("SELECT * FROM fila.viaje WHERE id=%s", (viaje_id,)).fetchone())
            viaje = cn.execute(
                "SELECT * FROM fila.viaje WHERE id=%s FOR UPDATE", (viaje_id,)
            ).fetchone()
            if not viaje or viaje["estado"] != "pendiente":
                raise ValueError("el camión ya no está pendiente")
            fecha = _dia_operativo(momento_cliente)
            turno = self._turno_y_numero(cn, viaje["sede"], fecha, clientecuit)
            cn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{viaje['sede']}:{fecha.isoformat()}",),
            )
            numero = cn.execute(
                """SELECT COALESCE(max(numero_dia),0)+1 n FROM fila.viaje
                   WHERE sede=%s AND fecha_operativa=%s""",
                (viaje["sede"], fecha),
            ).fetchone()["n"]
            detalle: dict[str, Any] = {"turno": bool(turno["turno_id"]),
                                       "numero_orden": turno["numero_orden"]}
            if cambiar_variedad and variedad != viaje.get("variedad_declarada"):
                detalle["variedad_declarada"] = {
                    "antes": viaje.get("variedad_declarada"),
                    "despues": variedad,
                }
            actualizado = cn.execute(
                """UPDATE fila.viaje SET estado='en_espera',clientecuit=%s,
                          clientecodigo=%s,declara_organica=%s,turno_id=%s,
                          confirmado_en=%s,confirmado_por=%s,fecha_operativa=%s,numero_dia=%s,
                          productor_revision_manual=%s,
                          variedad_declarada=CASE WHEN %s THEN %s ELSE variedad_declarada END,
                          numero_orden=%s,destino=%s,origen_uva=%s
                   WHERE id=%s RETURNING *""",
                (
                    clientecuit,
                    clientecodigo,
                    declara_organica,
                    turno["turno_id"],
                    momento_cliente,
                    actor,
                    fecha,
                    numero,
                    productor_revision_manual,
                    cambiar_variedad,
                    variedad,
                    turno["numero_orden"],
                    turno["destino"],
                    turno["origen_uva"],
                    viaje_id,
                ),
            ).fetchone()
            self._usar_numero(cn, turno["numero_id"], viaje_id)
            cn.execute(
                """INSERT INTO fila.evento
                       (id_cliente,viaje_id,tipo,actor,momento_cliente,detalle)
                   VALUES (%s,%s,'confirmado',%s,%s,%s)""",
                (id_cliente, viaje_id, actor, momento_cliente, Jsonb(detalle)),
            )
        return dict(actualizado)

    def alta_directa(self, datos: dict[str, Any], actor: str) -> dict[str, Any]:
        momento = _validar_momento(datos["momento_cliente"])
        fecha = _dia_operativo(momento)
        patente = normalizar(datos["patente"])
        with self.conexion() as cn:
            existente = cn.execute(
                """SELECT v.* FROM fila.viaje v JOIN fila.evento e ON e.viaje_id=v.id
                   WHERE e.id_cliente=%s""",
                (datos["id_cliente"],),
            ).fetchone()
            if existente:
                return dict(existente)
            pendiente = cn.execute(
                """SELECT id FROM fila.viaje
                   WHERE sede=%s AND patente=%s AND estado='pendiente' FOR UPDATE""",
                (datos["sede"], patente),
            ).fetchone()
            if pendiente:
                cn.execute(
                    """UPDATE fila.viaje SET estado='cancelado',cerrado_en=now(),
                              motivo_cierre='reemplazado_por_guardia' WHERE id=%s""",
                    (pendiente["id"],),
                )
                cn.execute(
                    """INSERT INTO fila.evento(viaje_id,tipo,actor,motivo,detalle)
                       VALUES (%s,'cancelado',%s,'reemplazado_por_guardia',%s)""",
                    (
                        pendiente["id"],
                        actor,
                        Jsonb({"alta_directa_id_cliente": str(datos["id_cliente"])}),
                    ),
                )
            turno = self._turno_y_numero(cn, datos["sede"], fecha, datos["clientecuit"])
            cn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"{datos['sede']}:{fecha.isoformat()}",),
            )
            numero = cn.execute(
                """SELECT COALESCE(max(numero_dia),0)+1 n FROM fila.viaje
                   WHERE sede=%s AND fecha_operativa=%s""",
                (datos["sede"], fecha),
            ).fetchone()["n"]
            viaje = cn.execute(
                """INSERT INTO fila.viaje
                   (id_cliente,ticket,productor_texto,sede,patente,chofer_tel,clientecuit,
                    clientecodigo,declara_organica,turno_id,origen,estado,fecha_operativa,
                    numero_dia,confirmado_en,confirmado_por,productor_revision_manual,
                    variedad_declarada,numero_orden,destino,origen_uva)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'guardia','en_espera',
                           %s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (
                    datos["id_cliente"],
                    secrets.token_urlsafe(32),
                    datos["productor"],
                    datos["sede"],
                    patente,
                    datos.get("telefono"),
                    datos["clientecuit"],
                    datos.get("clientecodigo"),
                    datos["declara_organica"],
                    turno["turno_id"],
                    fecha,
                    numero,
                    momento,
                    actor,
                    datos.get("productor_revision_manual", False),
                    datos.get("variedad"),
                    turno["numero_orden"],
                    turno["destino"],
                    turno["origen_uva"],
                ),
            ).fetchone()
            self._usar_numero(cn, turno["numero_id"], viaje["id"])
            cn.execute(
                """INSERT INTO fila.evento
                   (id_cliente,viaje_id,tipo,actor,momento_cliente,detalle)
                   VALUES (%s,%s,'alta_directa',%s,%s,%s)""",
                (
                    datos["id_cliente"],
                    viaje["id"],
                    actor,
                    momento,
                    Jsonb({"turno": bool(turno["turno_id"]), "numero_orden": turno["numero_orden"]}),
                ),
            )
        return dict(viaje)

    def accionar(
        self,
        viaje_id: int,
        accion: str,
        actor: str,
        id_cliente: UUID,
        momento_cliente: datetime,
        motivo: str | None = None,
        lagar: int | None = None,
    ) -> dict[str, Any]:
        """``lagar``: al llamar, para qué lagar (infra/052). Sólo compiten los camiones que pueden
        ir a ese lagar por su origen (finca propia o terceros) y su destino (vino o mosto)."""
        momento_cliente = _validar_momento(momento_cliente)
        destinos = {
            "llamar": "llamado",
            "paso": "en_bascula",
            "no_vino": "en_espera",
            "rechazar": "cancelado",
            "cancelar": "cancelado",
        }
        destino = destinos[accion]
        if accion in {"rechazar", "cancelar"} and motivo not in MOTIVOS_CIERRE:
            raise ValueError("sacar un camión de la fila exige un motivo válido")
        with self.conexion() as cn:
            if cn.execute("SELECT 1 FROM fila.evento WHERE id_cliente=%s", (id_cliente,)).fetchone():
                return dict(cn.execute("SELECT * FROM fila.viaje WHERE id=%s", (viaje_id,)).fetchone())
            viaje = cn.execute(
                "SELECT * FROM fila.viaje WHERE id=%s FOR UPDATE", (viaje_id,)
            ).fetchone()
            if not viaje:
                raise ValueError("viaje inexistente")
            if accion == "rechazar" and viaje["estado"] != "pendiente":
                raise ValueError("sólo se puede rechazar un registro pendiente")
            if accion == "cancelar" and viaje["estado"] not in {"en_espera", "llamado"}:
                raise ValueError("sólo se puede cancelar un camión de la fila")
            validar_estado(viaje["estado"], destino)
            detalle: dict[str, Any] = {}
            recibida = None
            if accion in {"llamar", "paso"}:
                estado = EstadoOrganica.desde_fila(self._estado_organica(cn, viaje["sede"]))
                organico = es_organico(
                    viaje["declara_organica"], viaje["clientecuit"], self._certificados(cn)
                )
                if accion == "paso" and viaje["recibida_como"] == "organica":
                    organico = True  # lo llamaron como orgánico dentro de la sesión
                mensaje = bloqueo(estado, organico)
                if mensaje:
                    raise ValueError(mensaje)
                recibida = recibida_como(estado, organico)
            if accion == "llamar":
                fila, certificados = self._fila(cn, viaje["sede"])
                if lagar is not None:
                    datos_lagar = buscar_lagar(self._lagares(cn, viaje["sede"]), lagar)
                    if datos_lagar is None:
                        raise ValueError("ese lagar no existe en esta planta")
                    fila = para_lagar(fila, datos_lagar)
                    if not any(e.id == viaje_id for e in fila):
                        raise ValueError("ese camión no va a ese lagar: revisá el origen y el destino de la uva")
                    detalle["lagar"] = lagar
                elegido, salteados = elegir_llamado(fila, certificados, viaje_id, motivo)
                detalle["salteados"] = salteados
                for salteado in salteados:
                    cn.execute(
                        """INSERT INTO fila.evento
                               (viaje_id,tipo,actor,motivo,detalle,momento_cliente)
                           VALUES (%s,'salteado',%s,%s,%s,%s)""",
                        (
                            salteado,
                            actor,
                            motivo,
                            Jsonb({"elegido": elegido.id}),
                            momento_cliente,
                        ),
                    )
            campos = {
                "llamar": "llamado_en=%s,llamado_por=%s,recibida_como=%s,lagar=%s",
                "paso": "en_bascula_en=%s",
                "no_vino": "llamado_en=NULL,llamado_por=NULL,recibida_como=NULL,lagar=NULL",
                "rechazar": "cerrado_en=%s,motivo_cierre=%s",
                "cancelar": "cerrado_en=%s,motivo_cierre=%s",
            }
            parametros: tuple[Any, ...]
            if accion == "llamar":
                parametros = (destino, momento_cliente, actor, recibida, lagar, viaje_id)
            elif accion == "paso":
                parametros = (destino, momento_cliente, viaje_id)
            elif accion in {"rechazar", "cancelar"}:
                parametros = (destino, momento_cliente, motivo, viaje_id)
            else:
                parametros = (destino, viaje_id)
            actualizado = cn.execute(
                f"UPDATE fila.viaje SET estado=%s,{campos[accion]} WHERE id=%s RETURNING *",
                parametros,
            ).fetchone()
            cn.execute(
                """INSERT INTO fila.evento
                       (id_cliente,viaje_id,tipo,actor,motivo,detalle,momento_cliente)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (id_cliente, viaje_id, accion, actor, motivo, Jsonb(detalle), momento_cliente),
            )
        return dict(actualizado)

    def sesion_organica(self, sede: str, abrir: bool, actor: str) -> dict[str, Any]:
        funcion = "abrir_sesion_organica" if abrir else "cerrar_sesion_organica"
        with self.conexion() as cn:
            try:
                cn.execute(f"SELECT * FROM fila.{funcion}(%s,%s,'guardia')", (sede, actor))
            except psycopg.errors.RaiseException as exc:
                raise ValueError(exc.diag.message_primary or "no se pudo cambiar la sesión") from exc
            return self._estado_organica(cn, sede)

    def cerrar_cosecha_organica(self, sede: str, actor: str) -> dict[str, Any]:
        """Cierre de la cosecha orgánica desde la consola (infra/051): lo orgánico que queda pasa
        a convencional y se avisa a los productores. La reabre sólo la bodega, desde Gestión."""
        with self.conexion() as cn:
            try:
                cn.execute("SELECT id FROM fila.cerrar_cosecha_organica(%s,%s,'guardia')", (sede, actor))
            except psycopg.errors.RaiseException as exc:
                raise ValueError(exc.diag.message_primary or "no se pudo cerrar la cosecha orgánica") from exc
            return self._estado_organica(cn, sede)

    def guardar_foto(self, viaje_id: int, contenido: bytes, tipo: str, actor: str) -> None:
        """Sólo para camiones que siguen en la fila; volver a sacarla queda en los eventos."""
        with self.conexion() as cn:
            viaje = cn.execute(
                "SELECT estado FROM fila.viaje WHERE id=%s FOR UPDATE", (viaje_id,)
            ).fetchone()
            if not viaje or viaje["estado"] not in {"pendiente", "en_espera", "llamado", "en_bascula"}:
                raise ValueError("ese camión ya no está en la fila")
            anterior = cn.execute(
                "SELECT tomada_por, tomada_en FROM fila.foto_patente WHERE viaje_id=%s", (viaje_id,)
            ).fetchone()
            cn.execute(
                """INSERT INTO fila.foto_patente (viaje_id,contenido,tipo,tomada_por)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (viaje_id) DO UPDATE SET contenido=EXCLUDED.contenido,
                       tipo=EXCLUDED.tipo, tomada_por=EXCLUDED.tomada_por, tomada_en=now()""",
                (viaje_id, contenido, tipo, actor),
            )
            cn.execute(
                """INSERT INTO fila.evento (viaje_id,tipo,actor,detalle)
                   VALUES (%s,'foto_patente',%s,%s)""",
                (viaje_id, actor, Jsonb({
                    "bytes": len(contenido),
                    "reemplaza": {"tomada_por": anterior["tomada_por"],
                                  "tomada_en": anterior["tomada_en"].isoformat()} if anterior else None,
                })),
            )

    # --- Lectura de la patente con la cámara (infra/060) -------------------------------------

    def parametros_lector_patente(self, sede: str) -> dict[str, Any]:
        """Los de la bodega; sin fila (o sin la migración aplicada), los de por defecto."""
        from .lector_patente import PARAMETROS_POR_DEFECTO

        try:
            with self.conexion() as cn:
                fila = cn.execute(
                    """SELECT activo,confianza_minima,candidatos
                       FROM fila.parametro_lector_patente WHERE sede=%s""",
                    (sede,),
                ).fetchone()
        except psycopg.errors.UndefinedTable:
            fila = None
        return dict(fila) if fila else dict(PARAMETROS_POR_DEFECTO)

    MAXIMO_HISTORIAL_PATENTES = 2000

    def conocidas_para_patente(self, sede: str, hoy: date, lecturas: list[str]) -> list[Conocida]:
        """Con qué se compara la lectura, siempre de esta bodega: los camiones de hoy en su fila
        y las patentes que ya vinieron a ella (viajes anteriores y, de esas, fila.vehiculo),
        marcando las de los productores que tienen turno hoy acá. Del historial sólo se traen
        las patentes que comparten un trozo con alguna lectura (``fragmentos``)."""
        trozos = fragmentos(lecturas)
        with self.conexion() as cn:
            viajes = cn.execute(
                """SELECT id,patente,estado,numero_dia,productor_texto FROM fila.viaje
                   WHERE sede=%s AND estado IN ('pendiente','en_espera','llamado','en_bascula')""",
                (sede,),
            ).fetchall()
            anteriores = [] if not trozos["inicio"] else cn.execute(
                """WITH hist AS (
                       SELECT DISTINCT ON (patente) patente,clientecuit FROM fila.viaje
                        WHERE sede=%(sede)s AND clientecuit IS NOT NULL AND estado<>'cancelado'
                          AND registrado_en > now() - interval '400 days'
                        ORDER BY patente,registrado_en DESC),
                   todas AS (
                       SELECT patente,clientecuit FROM hist
                       UNION ALL
                       SELECT v.patente,v.ultimo_clientecuit FROM fila.vehiculo v
                        WHERE v.ultimo_clientecuit IS NOT NULL
                          AND NOT EXISTS (SELECT 1 FROM hist h WHERE h.patente=v.patente)
                          AND EXISTS (SELECT 1 FROM fila.viaje x
                                       WHERE x.patente=v.patente AND x.sede=%(sede)s)),
                   parecidas AS (
                       SELECT patente,clientecuit,translate(patente,'OIBS','0185') c FROM todas),
                   con_turno AS (
                       SELECT DISTINCT clientecuit FROM fila.turno
                        WHERE sede=%(sede)s AND fecha=%(hoy)s AND estado='activo'
                          AND camiones_usados<camiones)
                   SELECT t.patente,t.clientecuit,p.razonsocial,COALESCE(p.codigos,'{}') codigos,
                          EXISTS (SELECT 1 FROM con_turno c WHERE c.clientecuit=t.clientecuit) turno_hoy
                   FROM parecidas t LEFT JOIN fila.productor p ON p.clientecuit=t.clientecuit
                   WHERE left(t.c,3)=ANY(%(inicio)s) OR right(t.c,3)=ANY(%(fin)s)
                      OR substr(t.c,3,3)=ANY(%(medio)s)
                   LIMIT %(maximo)s""",
                {"sede": sede, "hoy": hoy, **trozos, "maximo": self.MAXIMO_HISTORIAL_PATENTES},
            ).fetchall()
        conocidas = [
            Conocida(v["patente"], "pendiente" if v["estado"] == "pendiente" else "en_fila", {
                "viaje_id": v["id"], "estado": v["estado"], "numero_dia": v["numero_dia"],
                "productor_texto": v["productor_texto"]})
            for v in viajes
        ]
        conocidas += [
            Conocida(a["patente"], "esperado" if a["turno_hoy"] else "conocido", {
                "productor": {"clientecuit": a["clientecuit"], "razonsocial": a["razonsocial"],
                              "codigos": list(a["codigos"] or [])} if a["razonsocial"] else None})
            for a in anteriores
        ]
        return conocidas

    def anotar_lectura_patente(self, sede: str, actor: str, detalle: dict[str, Any]) -> None:
        """Qué se leyó y con qué proveedor: la foto no se guarda."""
        with self.conexion() as cn:
            cn.execute(
                "INSERT INTO fila.evento (tipo,actor,detalle) VALUES ('lectura_patente',%s,%s)",
                (actor, Jsonb({"sede": sede, **detalle})),
            )

    def reservar_turno(self, datos: dict[str, Any]) -> dict[str, Any]:
        fecha = date.fromisoformat(datos["fecha"])
        hoy = datetime.now(ZONA_OPERATIVA).date()
        if fecha < hoy:
            raise ValueError("no se reservan turnos para días pasados")
        if fecha > hoy + timedelta(days=DIAS_MAXIMOS_TURNO):
            raise ValueError(f"los turnos se piden con hasta {DIAS_MAXIMOS_TURNO} días de anticipación")
        reserva = Reserva(datos["camiones"], datos["kg_por_camion"])
        with self.conexion() as cn:
            capacidad = cn.execute(
                """SELECT * FROM fila.capacidad WHERE sede=%s AND fecha=%s FOR UPDATE""",
                (datos["sede"], fecha),
            ).fetchone()
            if not capacidad:
                capacidad = cn.execute(
                    """SELECT * FROM fila.capacidad WHERE sede=%s AND fecha IS NULL FOR UPDATE""",
                    (datos["sede"],),
                ).fetchone()
            if not capacidad:
                raise ValueError("la bodega todavía no definió capacidad para esa sede")
            reservado = cn.execute(
                """SELECT COALESCE(sum(camiones*kg_por_camion),0) kg FROM fila.turno
                   WHERE sede=%s AND fecha=%s AND estado='activo'""",
                (datos["sede"], fecha),
            ).fetchone()["kg"]
            validar_cupo(reserva, capacidad["kg_dia"], reservado)
            if datos["declara_organica"]:
                certificado = cn.execute(
                    """SELECT 1 FROM fila.productor_organico WHERE clientecuit=%s
                       AND (vence IS NULL OR vence >= %s)""",
                    (datos["clientecuit"], fecha),
                ).fetchone()
                if not certificado:
                    raise ValueError("el productor no tiene certificado orgánico vigente")
            turno = cn.execute(
                """INSERT INTO fila.turno
                       (sede,fecha,clientecuit,clientecodigo,camiones,kg_por_camion,
                        declara_organica,pedido_por,canal)
                   VALUES (%(sede)s,%(fecha)s,%(clientecuit)s,%(clientecodigo)s,
                           %(camiones)s,%(kg_por_camion)s,%(declara_organica)s,
                           %(pedido_por)s,%(canal)s) RETURNING *""",
                {**datos, "fecha": fecha},
            ).fetchone()
        return dict(turno)

    def cerrar_con_descargas(self) -> tuple[int, int]:
        """Vincula en orden; deja sin tocar grupos donde el orden no alcanza."""
        vinculados = 0
        ambiguos = 0
        with self.conexion() as cn:
            viajes = cn.execute(
                """SELECT * FROM fila.viaje WHERE estado='en_bascula'
                     AND descarga_id IS NULL ORDER BY clientecuit,sede,en_bascula_en,id
                   FOR UPDATE"""
            ).fetchall()
            usados = {
                fila["descarga_id"]
                for fila in cn.execute(
                    "SELECT descarga_id FROM fila.viaje WHERE descarga_id IS NOT NULL"
                ).fetchall()
            }
            for viaje in viajes:
                candidatos = cn.execute(
                    """SELECT id_suite,fecha FROM consulta.descarga_publica
                       WHERE clientecuit=%s AND sede=%s AND estado='descargado'
                         AND fecha AT TIME ZONE 'America/Argentina/San_Juan'
                             >= %s - interval '30 minutes'
                         AND fecha AT TIME ZONE 'America/Argentina/San_Juan'
                             <= %s + interval '3 hours'
                         AND id_suite IS NOT NULL ORDER BY fecha,id_suite""",
                    (
                        viaje["clientecuit"],
                        viaje["sede"],
                        viaje["en_bascula_en"],
                        viaje["en_bascula_en"],
                    ),
                ).fetchall()
                candidatos = [c for c in candidatos if c["id_suite"] not in usados]
                if not candidatos:
                    continue
                misma_fecha = [c for c in candidatos if c["fecha"] == candidatos[0]["fecha"]]
                if len(misma_fecha) > 1:
                    ambiguos += 1
                    continue
                descarga = candidatos[0]
                cn.execute(
                    """UPDATE fila.viaje SET estado='descargado',descarga_id=%s,
                              cerrado_en=now() WHERE id=%s""",
                    (descarga["id_suite"], viaje["id"]),
                )
                cn.execute(
                    """INSERT INTO fila.evento(viaje_id,tipo,actor,detalle)
                       VALUES (%s,'descargado','sistema',%s)""",
                    (viaje["id"], Jsonb({"descarga_id": descarga["id_suite"]})),
                )
                usados.add(descarga["id_suite"])
                vinculados += 1
        return vinculados, ambiguos


class RepositorioPublico:
    """El rol público sólo ejecuta funciones acotadas; no lee tablas."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def conexion(self):
        return psycopg.connect(self.dsn, row_factory=dict_row)

    def alta_publica(
        self,
        sede: str,
        patente: str,
        productor: str,
        telefono: str | None,
        id_cliente: UUID,
        ip: str,
        variedad: str | None = None,
    ) -> dict[str, Any]:
        patente = normalizar(patente)
        with self.conexion() as cn:
            try:
                fila = cn.execute(
                    "SELECT * FROM fila.registrar_llegada(%s,%s,%s,%s,%s,%s,%s,%s::text)",
                    (
                        id_cliente,
                        secrets.token_urlsafe(32),
                        productor.strip(),
                        sede,
                        patente,
                        telefono,
                        ip,
                        variedad,
                    ),
                ).fetchone()
            except psycopg.errors.RaiseException as exc:
                if "limite_registros" in str(exc):
                    raise PermissionError("límite de cinco registros por hora") from exc
                raise
        return dict(fila)

    def autocompletar(self, patente: str, ip: str) -> dict[str, str] | None:
        with self.conexion() as cn:
            try:
                fila = cn.execute(
                    "SELECT * FROM fila.autocompletar_patente(%s,%s)",
                    (normalizar(patente), ip),
                ).fetchone()
            except psycopg.errors.RaiseException as exc:
                if "limite_consultas_patente" in str(exc):
                    raise PermissionError("límite de consultas alcanzado; completá los datos") from exc
                raise
        return dict(fila) if fila else None

    def ticket(self, ticket: str) -> dict[str, Any] | None:
        with self.conexion() as cn:
            fila = cn.execute("SELECT * FROM fila.leer_ticket(%s)", (ticket,)).fetchone()
        return dict(fila) if fila else None

    # --- Cartelera del personal (infra/056): el enlace personal del aviso -------------------
    # Del código sólo viaja a la base el SHA-256. None: el enlace no sirve (no existe, se
    # reemplazó por un reenvío, el aviso venció o se dio de baja); no se dice cuál.

    def cartelera_ver(self, token: str) -> dict[str, Any] | None:
        with self.conexion() as cn:
            fila = cn.execute("SELECT * FROM fila.cartelera_ver(%s)", (hash_token(token),)).fetchone()
        return dict(fila) if fila else None

    def cartelera_adjunto(self, token: str) -> dict[str, Any] | None:
        with self.conexion() as cn:
            fila = cn.execute("SELECT * FROM fila.cartelera_adjunto(%s)", (hash_token(token),)).fetchone()
        return dict(fila) if fila and fila["contenido"] is not None else None

    def cartelera_confirmar(self, token: str) -> datetime | None:
        with self.conexion() as cn:
            fila = cn.execute("SELECT fila.cartelera_confirmar_enlace(%s) AS leido_en",
                              (hash_token(token),)).fetchone()
        return fila["leido_en"] if fila else None
