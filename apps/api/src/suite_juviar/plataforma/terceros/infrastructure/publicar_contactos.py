"""Outbox transaccional y publicación idempotente de contactos hacia la DMZ."""

from __future__ import annotations

import logging

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..busqueda import normalizar

log = logging.getLogger(__name__)


def encolar(cn, clientecuit: str, telefono: str) -> None:
    cn.execute(
        """INSERT INTO terceros.contacto_publicacion
           (telefono,clientecuit,activo,tareas)
           SELECT telefono,clientecuit,activo,tareas
           FROM terceros.contacto_whatsapp
           WHERE clientecuit=%s AND telefono=%s
           ON CONFLICT (telefono,clientecuit) DO UPDATE SET
             activo=EXCLUDED.activo,tareas=EXCLUDED.tareas,
             version=terceros.contacto_publicacion.version+1,
             pendiente_desde=now(),publicado_en=NULL,ultimo_error=NULL""",
        (clientecuit, telefono),
    )


# Qué quedó en la invitación de Suite según cómo terminó la del bot (infra/050).
_ESTADO_INVITACION = {"aceptada": "consumida", "rechazada": "anulada", "anulada": "anulada",
                      "vencida": "vencida"}
TAREAS_INVITADO = ("ver_informes", "pedir_turnos")


def aplicar_contacto_bot(cn, fila: dict) -> bool:
    """Lleva a Suite una invitación cerrada o un celular quitado desde «Mis contactos» del bot
    (consulta.contacto_bot de la DMZ). Idempotente: si ya se aplicó, no hace nada.
    Devuelve True si cambió el contacto (hay que volver a publicarlo)."""
    origen = str(fila["id"])
    if cn.execute(
        "SELECT 1 FROM terceros.contacto_evento WHERE detalle->>'contacto_bot_id' = %s LIMIT 1",
        (origen,),
    ).fetchone():
        return False
    cuit, telefono = fila["clientecuit"], fila["telefono"]
    actor = f"whatsapp:{fila['pedido_por']}"
    detalle = {"contacto_bot_id": origen, "motivo": "desde «Mis contactos» del WhatsApp"}
    tareas = [t for t in fila["tareas"] if t in TAREAS_INVITADO] or ["ver_informes"]
    if fila["tipo"] == "baja":
        actual = cn.execute(
            """SELECT tareas FROM terceros.contacto_whatsapp
               WHERE clientecuit=%s AND telefono=%s AND activo FOR UPDATE""",
            (cuit, telefono),
        ).fetchone()
        cambia = bool(actual) and "administrar_contactos" not in actual["tareas"]
        if cambia:
            cn.execute(
                "UPDATE terceros.contacto_whatsapp SET activo=false WHERE clientecuit=%s AND telefono=%s",
                (cuit, telefono),
            )
        cn.execute(
            """INSERT INTO terceros.contacto_evento
               (clientecuit,telefono,tipo,actor,antes,detalle,momento)
               VALUES (%s,%s,'baja',%s,%s,%s,%s)""",
            (cuit, telefono, actor, actual["tareas"] if actual else None,
             Jsonb({**detalle, "aplicada": cambia}), fila["cerrada_en"]),
        )
        return cambia
    cn.execute(
        """INSERT INTO terceros.invitacion_contacto
           (clientecuit,telefono_invitado,codigo_hash,tareas,invitado_por,creada_en,estado,cerrada_en)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        # Sin código: el invitado prueba que el número es suyo escribiendo desde él al bot.
        (cuit, telefono, f"whatsapp:{origen}", tareas, actor, fila["creada_en"],
         _ESTADO_INVITACION.get(fila["estado"], "anulada"), fila["cerrada_en"]),
    )
    cn.execute(
        """INSERT INTO terceros.contacto_evento (clientecuit,telefono,tipo,actor,despues,detalle,momento)
           VALUES (%s,%s,'invitado',%s,%s,%s,%s)""",
        (cuit, telefono, actor, tareas, Jsonb(detalle), fila["creada_en"]),
    )
    if fila["estado"] != "aceptada":
        cn.execute(
            """INSERT INTO terceros.contacto_evento (clientecuit,telefono,tipo,actor,detalle,momento)
               VALUES (%s,%s,'invitacion_anulada',%s,%s,%s)""",
            (cuit, telefono, actor, Jsonb({**detalle, "estado": fila["estado"]}), fila["cerrada_en"]),
        )
        return False
    antes = cn.execute(
        """SELECT activo,tareas FROM terceros.contacto_whatsapp
           WHERE clientecuit=%s AND telefono=%s FOR UPDATE""",
        (cuit, telefono),
    ).fetchone()
    if antes and antes["activo"]:
        nuevas = sorted(set(antes["tareas"]) | set(tareas))
        cn.execute(
            "UPDATE terceros.contacto_whatsapp SET tareas=%s WHERE clientecuit=%s AND telefono=%s",
            (nuevas, cuit, telefono),
        )
    else:
        nuevas = tareas
        cn.execute(
            """INSERT INTO terceros.contacto_whatsapp (telefono,clientecuit,tareas,origen,alta_por,activo)
               VALUES (%s,%s,%s,'invitacion',%s,true)
               ON CONFLICT (telefono,clientecuit) DO UPDATE SET
                 tareas=EXCLUDED.tareas,activo=true,origen='invitacion',
                 alta_por=EXCLUDED.alta_por,alta_en=now()""",
            (telefono, cuit, nuevas, actor),
        )
    cn.execute(
        """INSERT INTO terceros.contacto_evento (clientecuit,telefono,tipo,actor,antes,despues,detalle,momento)
           VALUES (%s,%s,'validado',%s,%s,%s,%s,%s)""",
        (cuit, telefono, f"whatsapp:{telefono}", antes["tareas"] if antes and antes["activo"] else None,
         nuevas, Jsonb(detalle), fila["cerrada_en"]),
    )
    return True


class PublicadorContactos:
    def __init__(self, dsn_suite: str, dsn_dmz: str) -> None:
        self.dsn_suite = dsn_suite
        self.dsn_dmz = dsn_dmz

    def publicar(self, limite: int = 100) -> int:
        publicados = 0
        with psycopg.connect(self.dsn_suite, row_factory=dict_row) as suite:
            filas = suite.execute(
                """SELECT * FROM terceros.contacto_publicacion
                   WHERE publicado_en IS NULL
                   ORDER BY pendiente_desde
                   FOR UPDATE SKIP LOCKED LIMIT %s""",
                (limite,),
            ).fetchall()
            for fila in filas:
                try:
                    with psycopg.connect(self.dsn_dmz) as dmz:
                        dmz.execute(
                            """INSERT INTO consulta.telefono_productor
                               (telefono,clientecuit,activo,tareas)
                               VALUES (%s,%s,%s,%s)
                               ON CONFLICT (telefono,clientecuit) DO UPDATE SET
                                 activo=EXCLUDED.activo,tareas=EXCLUDED.tareas""",
                            (
                                fila["telefono"],
                                fila["clientecuit"],
                                fila["activo"],
                                fila["tareas"],
                            ),
                        )
                    suite.execute(
                        """UPDATE terceros.contacto_publicacion
                           SET publicado_en=now(),intentos=intentos+1,ultimo_error=NULL
                           WHERE telefono=%s AND clientecuit=%s AND version=%s""",
                        (fila["telefono"], fila["clientecuit"], fila["version"]),
                    )
                    publicados += 1
                except psycopg.Error as exc:
                    suite.execute(
                        """UPDATE terceros.contacto_publicacion
                           SET intentos=intentos+1,ultimo_error=%s
                           WHERE telefono=%s AND clientecuit=%s""",
                        (str(exc)[:1000], fila["telefono"], fila["clientecuit"]),
                    )
                    log.warning("contacto pendiente de publicar: %s", exc)
        return publicados

    def traer_del_bot(self, limite: int = 100) -> int:
        """Lo que el productor hizo en «Mis contactos» del bot (infra/050): se aplica en Suite,
        se vuelve a publicar y recién entonces se marca en la DMZ como traído."""
        with psycopg.connect(self.dsn_dmz, row_factory=dict_row) as dmz:
            filas = dmz.execute(
                """SELECT id,clientecuit,telefono,tipo,tareas,pedido_por,estado,creada_en,cerrada_en
                   FROM consulta.contacto_bot
                   WHERE en_suite_en IS NULL AND estado <> 'pendiente'
                   ORDER BY id LIMIT %s""",
                (limite,),
            ).fetchall()
        traidos = 0
        for fila in filas:
            try:
                with psycopg.connect(self.dsn_suite, row_factory=dict_row) as suite:
                    aplicar_contacto_bot(suite, fila)
                    encolar(suite, fila["clientecuit"], fila["telefono"])
                with psycopg.connect(self.dsn_dmz) as dmz:
                    dmz.execute(
                        "UPDATE consulta.contacto_bot SET en_suite_en=now() WHERE id=%s", (fila["id"],)
                    )
                traidos += 1
            except psycopg.Error as exc:
                log.warning("contacto del bot pendiente de traer (%s): %s", fila["id"], exc)
        if traidos:
            self.publicar()
        return traidos

    def publicar_productores(self) -> int:
        """Reconstruye diariamente la copia mínima; los upserts son idempotentes."""
        with psycopg.connect(self.dsn_suite, row_factory=dict_row) as suite:
            productores = suite.execute(
                """SELECT clientecuit,max(clienterazonsocial) razonsocial,
                          array_agg(DISTINCT clientecodigo) codigos,
                          max(fecha)::date ultima_entrega
                   FROM recepcion.descarga
                   WHERE clientecuit IS NOT NULL AND estado<>'ausente_en_origen'
                     AND clienterazonsocial IS NOT NULL
                   GROUP BY clientecuit"""
            ).fetchall()
            for p in productores:
                suite.execute(
                    """INSERT INTO terceros.productor_publicacion
                       (clientecuit,razonsocial,busqueda,codigos,ultima_entrega,publicado_en)
                       VALUES (%s,%s,%s,%s,%s,NULL)
                       ON CONFLICT(clientecuit) DO UPDATE SET
                         razonsocial=EXCLUDED.razonsocial,busqueda=EXCLUDED.busqueda,
                         codigos=EXCLUDED.codigos,ultima_entrega=EXCLUDED.ultima_entrega,
                         version=terceros.productor_publicacion.version+1,
                         pendiente_desde=now(),publicado_en=NULL,ultimo_error=NULL""",
                    (
                        p["clientecuit"],
                        p["razonsocial"],
                        normalizar(p["razonsocial"]),
                        p["codigos"],
                        p["ultima_entrega"],
                    ),
                )
        publicados = 0
        with psycopg.connect(self.dsn_suite, row_factory=dict_row) as suite:
            filas = suite.execute(
                """SELECT * FROM terceros.productor_publicacion
                   WHERE publicado_en IS NULL ORDER BY pendiente_desde
                   FOR UPDATE SKIP LOCKED"""
            ).fetchall()
            for fila in filas:
                try:
                    with psycopg.connect(self.dsn_dmz) as dmz:
                        dmz.execute(
                            """INSERT INTO fila.productor
                               (clientecuit,razonsocial,busqueda,codigos,ultima_entrega)
                               VALUES (%s,%s,%s,%s,%s)
                               ON CONFLICT(clientecuit) DO UPDATE SET
                                 razonsocial=EXCLUDED.razonsocial,busqueda=EXCLUDED.busqueda,
                                 codigos=EXCLUDED.codigos,ultima_entrega=EXCLUDED.ultima_entrega,
                                 actualizado_en=now()""",
                            (
                                fila["clientecuit"],
                                fila["razonsocial"],
                                fila["busqueda"],
                                fila["codigos"],
                                fila["ultima_entrega"],
                            ),
                        )
                    suite.execute(
                        """UPDATE terceros.productor_publicacion
                           SET publicado_en=now(),intentos=intentos+1,ultimo_error=NULL
                           WHERE clientecuit=%s AND version=%s""",
                        (fila["clientecuit"], fila["version"]),
                    )
                    publicados += 1
                except psycopg.Error as exc:
                    suite.execute(
                        """UPDATE terceros.productor_publicacion
                           SET intentos=intentos+1,ultimo_error=%s WHERE clientecuit=%s""",
                        (str(exc)[:1000], fila["clientecuit"]),
                    )
                    log.warning("productor pendiente de publicar: %s", exc)
        return publicados
