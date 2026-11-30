"""Corrige el código de la segunda empresa guardado en las bases SQLite de Gestión.

Hasta noviembre de 2026 la suite escribía «JUBIAR» (con B); el nombre es «JUVIAR». La
aplicación ya lee lo viejo como nuevo (``suite_juviar.plataforma.empresas``), así que esto
no es urgente: deja los datos guardados como corresponde.

Qué cambia, en cada tabla de cada base:

- texto que es exactamente el código (``JUBIAR``) o una lista de códigos (``ENAV,JUBIAR``):
  empresas de los usuarios, empresa de cada sesión, personas que suben con PIN;
- texto JSON donde el código aparece como valor o como clave (cabecera de las entregas de EPP);
- objetos guardados con pickle (facturas y parámetros de ARCA, reparaciones, casillas de
  correo por empresa, mensajes del personal…): cualquier texto que sea exactamente el código,
  también como clave de un diccionario o como clave del propio registro.

- texto libre (bitácoras, observaciones, nombres): «JUBIAR», «Jubiar» y «jubiar» pasan a
  «JUVIAR», «Juviar» y «juviar»;
- constancias PDF de EPP ya generadas de entregas que decían JUBIAR: se borra el archivo guardado
  y la suite lo vuelve a generar, ya con JUVIAR, la próxima vez que se pida (mismo contenido,
  misma firma de la entrega).

Uso, dentro del contenedor (toma las rutas de SJ_*_SQLITE_PATH):

    python migrar_juviar.py --probar     # sólo cuenta qué cambiaría, no escribe
    python migrar_juviar.py              # copia de seguridad de cada base y después escribe

También se le pueden pasar las rutas: ``python migrar_juviar.py /datos/modulos.sqlite3``.
Se puede correr las veces que haga falta: la segunda vez no encuentra nada.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import os
import pickle
import pickletools
import re
import sqlite3
import sys
from collections.abc import Iterable
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

VIEJO = "JUBIAR"
NUEVO = "JUVIAR"
_LISTA_CODIGOS = re.compile(r"^[A-Z]+(,[A-Z]+)*$")
_JSON_VIEJO = f'"{VIEJO}"'
_JSON_NUEVO = f'"{NUEVO}"'


# --- conversión de valores ------------------------------------------------------------


_VARIANTES = (("JUBIAR", "JUVIAR"), ("Jubiar", "Juviar"), ("jubiar", "juviar"))


def corregir_escritura(valor: str) -> str:
    """Cualquier texto: la empresa se escribe con V, en mayúsculas, con inicial o en minúsculas."""
    for viejo, nuevo in _VARIANTES:
        valor = valor.replace(viejo, nuevo)
    return valor


def convertir_texto(valor: str) -> str:
    """Código suelto, lista de códigos, JSON o texto libre con la empresa mal escrita."""
    if valor.strip().upper() == VIEJO:
        return NUEVO
    if _LISTA_CODIGOS.match(valor) and VIEJO in valor.split(","):
        codigos: list[str] = []
        for codigo in valor.split(","):
            codigo = NUEVO if codigo == VIEJO else codigo
            if codigo not in codigos:
                codigos.append(codigo)
        return ",".join(codigos)
    if _JSON_VIEJO in valor and valor.lstrip()[:1] in {"{", "["}:
        try:
            json.loads(valor)
        except ValueError:
            return valor
        return corregir_escritura(valor)
    return corregir_escritura(valor)


def convertir_objeto(valor: Any) -> Any:
    """Recorre lo que salió de un pickle y cambia los textos que son exactamente el código."""
    if isinstance(valor, Enum):
        return valor
    if isinstance(valor, str):
        return NUEVO if valor == VIEJO else corregir_escritura(valor)
    if isinstance(valor, (bytes, bytearray, int, float, complex, bool, type(None))):
        return valor
    if isinstance(valor, dict):
        nuevo: dict[Any, Any] = {}
        for clave, contenido in valor.items():
            clave_nueva = convertir_objeto(clave)
            if clave_nueva != clave and clave_nueva in valor:
                continue  # ya estaba también con el código nuevo: gana ese
            nuevo[clave_nueva] = convertir_objeto(contenido)
        if type(valor) is dict:
            return nuevo
        copia = copy.copy(valor)
        copia.clear()
        copia.update(nuevo)
        return copia
    if isinstance(valor, tuple) and hasattr(valor, "_fields"):
        return type(valor)(*(convertir_objeto(v) for v in valor))
    if isinstance(valor, (list, tuple, set, frozenset)):
        return type(valor)(convertir_objeto(v) for v in valor)
    if dataclasses.is_dataclass(valor) and not isinstance(valor, type):
        cambios = {}
        for campo in dataclasses.fields(valor):
            actual = getattr(valor, campo.name)
            convertido = convertir_objeto(actual)
            if convertido is not actual:
                cambios[campo.name] = convertido
        if not cambios:
            return valor
        copia = copy.copy(valor)
        for nombre, contenido in cambios.items():
            object.__setattr__(copia, nombre, contenido)
        return copia
    if hasattr(valor, "__dict__") and not isinstance(valor, type):
        cambios = {k: convertir_objeto(v) for k, v in vars(valor).items()}
        if all(cambios[k] is v for k, v in vars(valor).items()):
            return valor
        copia = copy.copy(valor)
        for nombre, contenido in cambios.items():
            object.__setattr__(copia, nombre, contenido)
        return copia
    return valor


def pickle_con_codigo_viejo(contenido: bytes) -> bool:
    """True si el pickle tiene algún texto con la empresa escrita con B."""
    if not any(v.encode() in contenido for v, _ in _VARIANTES):
        return False
    try:
        return any(isinstance(arg, str) and corregir_escritura(arg) != arg
                   for _, arg, _ in pickletools.genops(contenido))
    except Exception:  # noqa: BLE001 - no es un pickle (un PDF, una imagen): no se toca
        return False


def convertir_pickle(contenido: bytes) -> bytes | None:
    """El pickle reescrito, o None si no hay nada que cambiar (o no se pudo dejar limpio)."""
    if not pickle_con_codigo_viejo(contenido):
        return None
    try:
        # Son las bases propias de Gestión, escritas por la aplicación con MapaSQLite (pickle):
        # se leen igual que las lee ella.
        objeto = pickle.loads(contenido)
    except Exception as exc:
        raise NoSePudo(f"no se pudo leer el objeto guardado ({exc})") from exc
    # Al leerlo, las clases que ya conocen el código viejo lo corrigen solas (__setstate__).
    nuevo = pickle.dumps(convertir_objeto(objeto), protocol=pickle.HIGHEST_PROTOCOL)
    if pickle_con_codigo_viejo(nuevo):
        raise NoSePudo("quedó el código viejo dentro de un objeto que no se sabe recorrer")
    return nuevo


def convertir_valor(valor: Any) -> Any:
    if isinstance(valor, str):
        return convertir_texto(valor)
    if isinstance(valor, bytes):
        nuevo = convertir_pickle(valor)
        return valor if nuevo is None else nuevo
    return valor


class NoSePudo(Exception):
    pass


# --- recorrido de una base --------------------------------------------------------------


@dataclasses.dataclass
class Informe:
    ruta: Path
    cambios: dict[str, int] = dataclasses.field(default_factory=dict)
    descartados: dict[str, int] = dataclasses.field(default_factory=dict)
    errores: list[str] = dataclasses.field(default_factory=list)
    copia: Path | None = None

    @property
    def total(self) -> int:
        return sum(self.cambios.values()) + sum(self.descartados.values())


def _tablas(cn: sqlite3.Connection) -> list[str]:
    filas = cn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [f[0] for f in filas]


def _columnas(cn: sqlite3.Connection, tabla: str) -> list[str]:
    return [f[1] for f in cn.execute(f'PRAGMA table_info("{tabla}")').fetchall()]


def _sumar(contador: dict[str, int], clave: str) -> None:
    contador[clave] = contador.get(clave, 0) + 1


def revisar_base(ruta: Path, *, escribir: bool) -> Informe:
    informe = Informe(ruta)
    if escribir:
        informe.copia = copia_de_seguridad(ruta)
        cn = sqlite3.connect(str(ruta), timeout=30, isolation_level=None)
        cn.execute("BEGIN IMMEDIATE")  # nadie más escribe mientras se corrige
    else:
        cn = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=30)
    try:
        # Constancias PDF ya generadas de entregas que decían JUBIAR: se regeneran con JUVIAR.
        tablas = _tablas(cn)
        if {"constancia_original", "entrega_epp"} <= set(tablas):
            viejas = [f[0] for f in cn.execute(
                "SELECT o.id_entrega FROM constancia_original o JOIN entrega_epp e ON e.id = o.id_entrega "
                "WHERE instr(lower(e.cabecera_json), 'jubiar') > 0 OR instr(lower(o.entregas_json), 'jubiar') > 0")]
            if viejas:
                informe.cambios["constancia_original (se vuelven a generar con JUVIAR)"] = len(viejas)
                if escribir:
                    cn.executemany("DELETE FROM constancia_original WHERE id_entrega = ?", [(i,) for i in viejas])
        for tabla in tablas:
            if tabla == "constancia_original":
                continue  # el PDF guardado no se edita: se regenera (arriba)
            columnas = _columnas(cn, tabla)
            try:
                filas = cn.execute(f'SELECT rowid, * FROM "{tabla}"').fetchall()
            except sqlite3.OperationalError:
                continue  # tabla sin rowid: Gestión no las usa
            for fila in filas:
                rowid, valores = fila[0], fila[1:]
                nuevos: dict[str, Any] = {}
                for columna, valor in zip(columnas, valores, strict=True):
                    try:
                        convertido = convertir_valor(valor)
                    except NoSePudo as exc:
                        informe.errores.append(f"{tabla}.{columna} (fila {rowid}): {exc}")
                        continue
                    if convertido != valor:
                        nuevos[columna] = convertido
                if not nuevos:
                    continue
                for columna in nuevos:
                    _sumar(informe.cambios, f"{tabla}.{columna}")
                if not escribir:
                    continue
                asignaciones = ", ".join(f'"{c}" = ?' for c in nuevos)
                try:
                    cn.execute(f'UPDATE "{tabla}" SET {asignaciones} WHERE rowid = ?', (*nuevos.values(), rowid))
                except sqlite3.IntegrityError:
                    if tabla != "objeto_persistente":
                        raise
                    # El mismo registro ya estaba guardado con el código nuevo (se escribió
                    # después): el viejo sobra.
                    cn.execute(f'DELETE FROM "{tabla}" WHERE rowid = ?', (rowid,))
                    for columna in nuevos:
                        informe.cambios[f"{tabla}.{columna}"] -= 1
                    _sumar(informe.descartados, tabla)
        if escribir:
            cn.execute("COMMIT")
    except BaseException:
        if escribir and cn.in_transaction:
            cn.execute("ROLLBACK")
        raise
    finally:
        cn.close()
    informe.cambios = {k: v for k, v in informe.cambios.items() if v}
    return informe


def copia_de_seguridad(ruta: Path) -> Path:
    destino = ruta.with_name(f"{ruta.name}.antes-juviar-{datetime.now():%Y%m%d-%H%M%S}")
    origen = sqlite3.connect(str(ruta), timeout=30)
    copia = sqlite3.connect(str(destino))
    try:
        with copia:
            origen.backup(copia)  # copia consistente aunque la base esté en uso (WAL)
    finally:
        copia.close()
        origen.close()
    return destino


def rutas_del_entorno(entorno: dict[str, str] | None = None) -> list[Path]:
    entorno = dict(os.environ if entorno is None else entorno)
    claves = sorted(k for k in entorno if re.fullmatch(r"SJ_[A-Z0-9_]+_SQLITE_PATH", k))
    rutas: list[Path] = []
    for clave in claves:
        ruta = Path(entorno[clave])
        if entorno[clave].strip() and ruta not in rutas:
            rutas.append(ruta)
    return rutas


def migrar(rutas: Iterable[Path], *, probar: bool, salida=sys.stdout) -> list[Informe]:
    informes = []
    for ruta in rutas:
        if not ruta.is_file():
            print(f"{ruta}: no existe, se saltea.", file=salida)
            continue
        informe = revisar_base(ruta, escribir=False)
        if not probar and informe.cambios:
            informe = revisar_base(ruta, escribir=True)
        informes.append(informe)
        verbo = "cambiaría" if probar else "cambió"
        if not informe.total and not informe.errores:
            print(f"{ruta}: nada para cambiar.", file=salida)
        else:
            print(f"{ruta}: {verbo} {informe.total} valor(es).", file=salida)
        for donde, cantidad in sorted(informe.cambios.items()):
            print(f"  {donde}: {cantidad}", file=salida)
        for tabla, cantidad in sorted(informe.descartados.items()):
            print(f"  {tabla}: {cantidad} registro(s) viejo(s) borrado(s), ya estaban con el código nuevo",
                  file=salida)
        for error in informe.errores:
            print(f"  NO SE PUDO: {error}", file=salida)
        if informe.copia:
            print(f"  copia de seguridad: {informe.copia}", file=salida)
    return informes


def main(argumentos: list[str] | None = None) -> int:
    lector = argparse.ArgumentParser(description="Pasa el código de empresa JUBIAR a JUVIAR en las bases SQLite.")
    lector.add_argument("--probar", action="store_true", help="sólo contar qué cambiaría, sin escribir")
    lector.add_argument("rutas", nargs="*", type=Path, help="bases SQLite (por defecto, las de SJ_*_SQLITE_PATH)")
    opciones = lector.parse_args(argumentos)
    rutas = opciones.rutas or rutas_del_entorno()
    if not rutas:
        print("No hay bases para revisar: pasá las rutas o definí SJ_*_SQLITE_PATH.", file=sys.stderr)
        return 2
    informes = migrar(rutas, probar=opciones.probar)
    return 1 if any(i.errores for i in informes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
