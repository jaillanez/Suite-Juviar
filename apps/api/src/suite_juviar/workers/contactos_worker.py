from __future__ import annotations

import logging
import os
import time

import psycopg

from suite_juviar.plataforma.db.dsn import dsn_psycopg
from suite_juviar.plataforma.terceros.infrastructure.publicar_contactos import (
    PublicadorContactos,
)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    publicador = PublicadorContactos(
        dsn_psycopg(), os.environ["RECEPCION_DSN_DMZ"]
    )
    proxima_copia_productores = 0.0
    while True:
        try:
            # Lo que el productor hizo en «Mis contactos» del bot (infra/050). Sin la migración
            # todavía, sigue publicando como siempre.
            publicador.traer_del_bot()
        except psycopg.Error as exc:
            logging.getLogger(__name__).warning("no se pudo traer lo del bot: %s", exc)
        publicador.publicar()
        if time.monotonic() >= proxima_copia_productores:
            publicador.publicar_productores()
            proxima_copia_productores = time.monotonic() + 24 * 60 * 60
        time.sleep(60)


if __name__ == "__main__":
    main()
