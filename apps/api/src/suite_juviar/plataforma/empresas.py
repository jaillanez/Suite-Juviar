"""Empresas del grupo y la compatibilidad con el código viejo.

La segunda empresa es «Juviar», con V. Hasta noviembre de 2026 la suite la escribía con B
y ese código quedó guardado en datos de producción (usuarios, sesiones, facturas,
reparaciones, parámetros, casillas de correo, la DMZ) y puede llegar de Nexus o de un
navegador con la versión anterior. Todo lo que lee o recibe un código de empresa pasa por
``normalizar_empresa``: así lo viejo sigue andando aunque todavía no se haya corrido
``tools/migrar_juviar.py``, y nunca se muestra con B.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, MutableMapping

ENAV = "ENAV"
JUVIAR = "JUVIAR"
EMPRESAS = (ENAV, JUVIAR)
# Código anterior → código correcto. Sólo para leer lo que quedó guardado.
CODIGOS_ANTERIORES = {"JUBIAR": JUVIAR}


def normalizar_empresa[T](valor: T) -> T | str:
    """Devuelve el código correcto si ``valor`` es el código viejo; si no, lo deja igual."""
    if isinstance(valor, str):
        return CODIGOS_ANTERIORES.get(valor.strip().upper(), valor)
    return valor


def normalizar_empresas(valores: Iterable[str]) -> tuple[str, ...]:
    """Normaliza una lista de códigos sin repetir (si quedaron el viejo y el nuevo)."""
    vistas: list[str] = []
    for valor in valores:
        codigo = normalizar_empresa(valor)
        if codigo not in vistas:
            vistas.append(codigo)
    return tuple(vistas)


def normalizar_claves[V](datos: Mapping[str, V]) -> dict[str, V]:
    """Diccionario con claves de empresa (CUIT por empresa, casilla por empresa…).

    Si conviven la clave vieja y la nueva gana la nueva, que es la que se guardó después.
    """
    resultado: dict[str, V] = {}
    for clave, valor in datos.items():
        nueva = normalizar_empresa(clave)
        if nueva != clave and nueva in datos:
            continue
        resultado[nueva] = valor
    return resultado


class MapaPorEmpresa[V](MutableMapping[str, V]):
    """Envuelve un diccionario guardado cuya clave es la empresa (p. ej. la casilla de RRHH).

    Lee la clave correcta y, si no está, la vieja; al escribir deja sólo la correcta.
    """

    def __init__(self, mapa: MutableMapping[str, V]) -> None:
        self._mapa = mapa

    @staticmethod
    def _anteriores(clave: str) -> list[str]:
        return [viejo for viejo, nuevo in CODIGOS_ANTERIORES.items() if nuevo == clave]

    def __getitem__(self, clave: str) -> V:
        clave = normalizar_empresa(clave)
        if clave in self._mapa:
            return self._mapa[clave]
        for viejo in self._anteriores(clave):
            if viejo in self._mapa:
                return self._mapa[viejo]
        raise KeyError(clave)

    def __setitem__(self, clave: str, valor: V) -> None:
        clave = normalizar_empresa(clave)
        self._mapa[clave] = valor
        for viejo in self._anteriores(clave):
            if viejo in self._mapa:
                del self._mapa[viejo]

    def __delitem__(self, clave: str) -> None:
        clave = normalizar_empresa(clave)
        encontrada = False
        for k in (clave, *self._anteriores(clave)):
            if k in self._mapa:
                del self._mapa[k]
                encontrada = True
        if not encontrada:
            raise KeyError(clave)

    def __contains__(self, clave: object) -> bool:
        clave = normalizar_empresa(clave)
        return isinstance(clave, str) and any(k in self._mapa for k in (clave, *self._anteriores(clave)))

    def __iter__(self) -> Iterator[str]:
        return iter(normalizar_empresas(self._mapa))

    def __len__(self) -> int:
        return len(normalizar_empresas(self._mapa))
