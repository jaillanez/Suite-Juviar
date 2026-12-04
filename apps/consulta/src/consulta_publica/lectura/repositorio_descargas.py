"""Repositorio PostgreSQL de solo lectura para el bot."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import psycopg
from consulta_publica.api.descargas import Descarga
from consulta_publica.bot.estadisticas import Entrega
from consulta_publica.bot.reporte_pdf import Comprobante
from psycopg.rows import dict_row

_CAMPOS = "sede, ciu, id_origen, fecha, neto, variedad, azucar, estado"
_VISIBLE = "estado <> 'ausente_en_origen'"


class RepositorioDescargasPg:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _consultar(self, sql: str, parametros: tuple) -> list[dict]:
        with psycopg.connect(self._dsn, row_factory=dict_row) as conexion:
            return conexion.execute(sql, parametros).fetchall()

    @staticmethod
    def _descarga(fila: dict) -> Descarga:
        return Descarga(
            fila["sede"],
            fila["ciu"],
            fila["id_origen"],
            fila["fecha"],
            fila["neto"],
            fila["variedad"],
            float(fila["azucar"]) if fila["azucar"] is not None else None,
            fila["estado"],
        )

    def ultima(self, clientecuit: str) -> Descarga | None:
        filas = self._consultar(
            f"""SELECT {_CAMPOS} FROM consulta.descarga_publica
                WHERE clientecuit = %s AND estado = 'descargado'
                ORDER BY fecha DESC LIMIT 1""",
            (clientecuit,),
        )
        return self._descarga(filas[0]) if filas else None

    def del_dia(self, clientecuit: str, dia: date) -> list[Descarga]:
        return [
            self._descarga(fila)
            for fila in self._consultar(
                f"""SELECT {_CAMPOS} FROM consulta.descarga_publica
                    WHERE clientecuit = %s AND estado = 'descargado'
                      AND fecha >= %s AND fecha < %s ORDER BY fecha""",
                (clientecuit, dia, dia + timedelta(days=1)),
            )
        ]

    def en_descarga(self, clientecuit: str) -> list[Descarga]:
        return [
            self._descarga(fila)
            for fila in self._consultar(
                f"""SELECT {_CAMPOS} FROM consulta.descarga_publica
                    WHERE clientecuit = %s AND estado = 'en_descarga'""",
                (clientecuit,),
            )
        ]

    def rango(
        self, clientecuit: str, desde: date, hasta: date, limite: int
    ) -> list[Descarga]:
        return [
            self._descarga(fila)
            for fila in self._consultar(
                f"""SELECT {_CAMPOS} FROM consulta.descarga_publica
                    WHERE clientecuit = %s AND {_VISIBLE}
                      AND fecha >= %s AND fecha < %s
                    ORDER BY fecha DESC LIMIT %s""",
                (clientecuit, desde, hasta + timedelta(days=1), limite),
            )
        ]

    def entregas(self, clientecuit: str, desde: date, hasta: date) -> list[Entrega]:
        filas = self._consultar(
            # °Brix de báscula (infra/052): sólo las descargas cuyo camión pasó por la fila.
            """SELECT d.sede,d.ciu,d.fecha,d.variedad,d.neto,d.azucar,b.brix
               FROM consulta.descarga_publica d
               LEFT JOIN consulta.brix_descarga b ON b.sede = d.sede AND b.ciu = d.ciu
               WHERE d.clientecuit=%s AND d.estado='descargado'
                 AND d.fecha >= %s AND d.fecha < %s
               ORDER BY d.fecha,d.ciu""",
            (clientecuit, desde, hasta + timedelta(days=1)),
        )
        return [
            Entrega(
                fecha=f["fecha"].date() if isinstance(f["fecha"], datetime) else f["fecha"],
                ciu=f["ciu"],
                variedad=f["variedad"] or "Sin variedad",
                neto=f["neto"] or 0,
                azucar=f["azucar"],
                sede=f["sede"] or "",
                brix=float(f["brix"]) if f.get("brix") is not None else None,
            )
            for f in filas
        ]

    def comprobante(
        self, clientecuit: str, ciu: str | None, titular: str, codigo: str
    ) -> Comprobante | None:
        """Una descarga de esa cuenta: la del CIU pedido (con o sin ceros adelante) o la última.
        Nunca busca fuera de ``clientecuit``: la cuenta activa de la conversación."""
        filtro = "AND ltrim(d.ciu, '0') = ltrim(%s, '0')" if ciu else ""
        filas = self._consultar(
            f"""SELECT d.sede, d.ciu, d.fecha, d.neto, d.variedad, d.azucar, d.clientecodigo,
                       (SELECT b.brix FROM consulta.brix_descarga b
                         WHERE b.sede = d.sede AND b.ciu = d.ciu LIMIT 1) AS brix
                FROM consulta.descarga_publica d
                WHERE d.clientecuit = %s AND d.estado = 'descargado' AND d.fecha IS NOT NULL
                  AND d.ciu IS NOT NULL {filtro}
                ORDER BY d.fecha DESC, d.ciu DESC LIMIT 1""",
            (clientecuit, ciu) if ciu else (clientecuit,),
        )
        if not filas:
            return None
        f = filas[0]
        return Comprobante(
            ciu=f["ciu"],
            fecha=f["fecha"],
            sede=f["sede"] or "",
            cuenta=f["clientecodigo"] or codigo,
            titular=titular,
            variedad=f["variedad"],
            neto=f["neto"],
            azucar=float(f["azucar"]) if f["azucar"] is not None else None,
            brix=float(f["brix"]) if f.get("brix") is not None else None,
        )

    def datos_al(self) -> dict[str, datetime]:
        return {
            fila["sede"]: fila["ultima_ok"]
            for fila in self._consultar(
                "SELECT sede, ultima_ok FROM consulta.sincronizacion", ()
            )
        }

    def registrar(
        self, cliente: str, clientecuit: str, recurso: str, filas: int, ip: str | None
    ) -> None:
        with psycopg.connect(self._dsn) as conexion:
            conexion.execute(
                """INSERT INTO consulta.bitacora_consulta
                       (cliente, clientecuit, recurso, filas, ip_origen)
                   VALUES (%s, %s, %s, %s, %s)""",
                (cliente, clientecuit, recurso, filas, ip),
            )
