"""Precios de los artículos de EPP: carga a mano o por archivo (con vista previa) e historial.

Compras y RRHH los cargan; la analítica los lee con `obtener(item, fecha)`, el precio que regía el
día de cada entrega. Mientras un artículo no tenga precio, `obtener` devuelve None: «sin precio».
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import RLock
from typing import Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

from ..domain.precios import (
    CAMPOS,
    DIAS_FUTURO_POR_DEFECTO,
    FILAS_MAXIMAS_POR_DEFECTO,
    TAMANO_MAXIMO_MB_POR_DEFECTO,
    TOPES_PARAMETROS,
    clave,
    detectar_columnas,
    etiqueta_articulo,
    indice_por_nombre,
    leer_fecha,
    leer_precio,
    nombres_de_articulo,
    precio_vigente,
    validar_desde,
)

ZONA = ZoneInfo("America/Argentina/San_Juan")
VIGENCIA_VISTA_PREVIA = timedelta(hours=2)
CLAVE_PARAMETROS = "parametros"
CLAVE_VERSION = "version"
TITULOS = dict(CAMPOS)


def hoy_local() -> date:
    return datetime.now(ZONA).date()


class RepositorioPrecios(Protocol):
    precios: MutableMapping[str, dict]
    vistas_previas: MutableMapping[str, dict]
    parametros: MutableMapping[str, object]


class Catalogo(Protocol):
    def listar_items(self) -> list: ...

    def obtener_elemento(self, codigo: str): ...


class GestionarPrecios:
    dueno_dato = "Compras"
    simulada = False

    def __init__(self, repo: RepositorioPrecios, catalogo: Catalogo, hoy: Callable[[], date] = hoy_local) -> None:
        self.repo = repo
        self.catalogo = catalogo
        self._hoy = hoy
        self._bloqueo = RLock()
        self._cache: tuple[object, dict[str, list[dict]]] | None = None

    # --- Parámetros ---------------------------------------------------------------------------

    def parametros(self) -> dict[str, object]:
        guardados = self.repo.parametros.get(CLAVE_PARAMETROS)
        guardados = guardados if isinstance(guardados, dict) else {}
        por_defecto = {"tamano_maximo_mb": TAMANO_MAXIMO_MB_POR_DEFECTO, "filas_maximas": FILAS_MAXIMAS_POR_DEFECTO,
                       "dias_futuro": DIAS_FUTURO_POR_DEFECTO}
        valores = {k: guardados.get(k, v) for k, v in por_defecto.items()}
        return {**valores, "por_defecto": por_defecto, "actualizado_por": guardados.get("actualizado_por"),
                "actualizado_en": guardados.get("actualizado_en")}

    def cambiar_parametros(self, valores: Mapping[str, object], actor: str) -> dict[str, object]:
        limpios: dict[str, object] = {}
        for campo, (minimo, maximo) in TOPES_PARAMETROS.items():
            valor = valores.get(campo)
            if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= maximo:
                raise ValueError(f"«{campo.replace('_', ' ')}» tiene que estar entre {minimo} y {maximo}.")
            limpios[campo] = valor
        self.repo.parametros[CLAVE_PARAMETROS] = {**limpios, "actualizado_por": actor,
                                                  "actualizado_en": datetime.now(UTC).isoformat()}
        return self.parametros()

    def tamano_maximo(self) -> int:
        return int(self.parametros()["tamano_maximo_mb"]) * 1024 * 1024  # type: ignore[call-overload]

    # --- Catálogo -----------------------------------------------------------------------------

    def _articulos(self) -> dict[str, dict[str, object]]:
        salida: dict[str, dict[str, object]] = {}
        for item in self.catalogo.listar_items():
            elemento = self.catalogo.obtener_elemento(item.elemento_codigo)
            producto = elemento.producto if elemento else ""
            salida[item.codigo_interno] = {
                "codigo": item.codigo_interno, "elemento_codigo": item.elemento_codigo,
                "nombre": etiqueta_articulo(producto, item.marca, item.modelo, item.talle),
                "variantes": nombres_de_articulo(producto, item.marca, item.modelo, item.talle),
                "activo": bool(item.activo),
            }
        return salida

    # --- Lectura (también la usa la analítica) --------------------------------------------------

    def _indice(self) -> dict[str, list[dict]]:
        version = self.repo.parametros.get(CLAVE_VERSION)
        with self._bloqueo:
            if self._cache is not None and self._cache[0] == version and version is not None:
                return self._cache[1]
            indice: dict[str, list[dict]] = {}
            for registro in self.repo.precios.values():
                indice.setdefault(str(registro["item_codigo"]), []).append(dict(registro))
            self._cache = (version, indice)
            return indice

    def _tocar(self) -> None:
        self.repo.parametros[CLAVE_VERSION] = uuid4().hex
        self._cache = None

    def obtener(self, item_codigo: str, fecha: date) -> Decimal | None:
        vigente = precio_vigente(self._indice().get(item_codigo, []), fecha)
        return Decimal(str(vigente["precio"])) if vigente else None

    def listado(self, fecha: date | None = None) -> dict[str, object]:
        fecha = fecha or self._hoy()
        indice = self._indice()
        filas = []
        for codigo, articulo in self._articulos().items():
            registros = indice.get(codigo, [])
            if not articulo["activo"] and not registros:
                continue
            vigente = precio_vigente(registros, fecha)
            proximo = min((r for r in registros if not r.get("anulado_en") and str(r["desde"]) > fecha.isoformat()),
                          key=lambda r: str(r["desde"]), default=None)
            filas.append({
                "codigo": codigo, "nombre": articulo["nombre"], "activo": articulo["activo"],
                "precio": str(vigente["precio"]) if vigente else None,
                "desde": vigente["desde"] if vigente else None,
                "cargado_por": vigente["cargado_por"] if vigente else None,
                "proximo": {"precio": str(proximo["precio"]), "desde": proximo["desde"]} if proximo else None,
                "historial": sum(1 for r in registros if not r.get("anulado_en")),
                "sin_precio": vigente is None,
            })
        filas.sort(key=lambda f: (not f["sin_precio"], str(f["nombre"])))
        return {"fecha": fecha.isoformat(), "filas": filas,
                "sin_precio": sum(1 for f in filas if f["sin_precio"] and f["activo"])}

    def historial(self, codigo: str) -> dict[str, object]:
        articulo = self._articulos().get(codigo)
        if articulo is None:
            raise LookupError("Ese artículo no está en el catálogo de EPP.")
        registros = sorted((dict(r) for r in self._indice().get(codigo, [])),
                           key=lambda r: (str(r["desde"]), str(r["cargado_en"])), reverse=True)
        return {"codigo": codigo, "nombre": articulo["nombre"], "precios": registros}

    # --- Carga ----------------------------------------------------------------------------------

    def _registro(self, codigo: str, precio: Decimal, desde: date, actor: str, origen: str,
                  archivo: str | None = None) -> dict[str, object]:
        return {"id": uuid4().hex, "item_codigo": codigo, "precio": str(precio), "desde": desde.isoformat(),
                "cargado_por": actor, "cargado_en": datetime.now(UTC).isoformat(), "origen": origen,
                "archivo": archivo, "anulado_por": None, "anulado_en": None}

    def cargar(self, codigo: str, precio: object, desde: date, actor: str) -> dict[str, object]:
        codigo = (codigo or "").strip()
        if codigo not in self._articulos():
            raise LookupError("Ese artículo no está en el catálogo de EPP.")
        validar_desde(desde, self._hoy(), int(self.parametros()["dias_futuro"]))  # type: ignore[call-overload]
        registro = self._registro(codigo, leer_precio(precio), desde, actor, "MANUAL")
        with self._bloqueo:
            self.repo.precios[str(registro["id"])] = registro
            self._tocar()
        return registro

    def anular(self, registro_id: str, actor: str) -> dict[str, object]:
        with self._bloqueo:
            registro = self.repo.precios.get(registro_id)
            if registro is None:
                raise LookupError("Ese precio no existe.")
            if registro.get("anulado_en"):
                raise ValueError("Ese precio ya estaba anulado.")
            registro = {**registro, "anulado_por": actor, "anulado_en": datetime.now(UTC).isoformat()}
            self.repo.precios[registro_id] = registro
            self._tocar()
        return registro

    # --- Archivo: vista previa y confirmación --------------------------------------------------

    def vista_previa(self, nombre_archivo: str, filas: Sequence[Sequence[object]], desde_por_defecto: date,
                     actor: str, columnas: Mapping[str, int | None] | None = None) -> dict[str, object]:
        """`columnas` permite elegir a mano la columna de cada campo si los títulos no se reconocieron."""
        parametros = self.parametros()
        filas_maximas = int(parametros["filas_maximas"])  # type: ignore[call-overload]
        dias_futuro = int(parametros["dias_futuro"])  # type: ignore[call-overload]
        hoy = self._hoy()
        validar_desde(desde_por_defecto, hoy, dias_futuro)
        if not any(any(c not in (None, "") for c in fila) for fila in filas):
            raise ValueError("El archivo no tiene datos.")
        fila_titulos, detectadas = detectar_columnas(filas)
        elegidas = dict(detectadas)
        if columnas:
            ancho = max(len(f) for f in filas)
            for campo, indice in columnas.items():
                if campo not in TITULOS:
                    continue
                if indice is None or indice < 0:
                    elegidas.pop(campo, None)
                elif indice >= ancho:
                    raise ValueError("Elegiste una columna que el archivo no tiene.")
                else:
                    elegidas[campo] = indice
        fila_titulos = max(fila_titulos, 0)
        encabezados = [str(c if c is not None else "") for c in (filas[fila_titulos] if filas else [])]
        if "precio" not in elegidas or not ({"codigo", "nombre"} & set(elegidas)):
            return {"codigo": None, "listo": False, "encabezados": encabezados, "columnas": elegidas,
                    "fila_titulos": fila_titulos + 1, "validas": [], "errores": [],
                    "mensaje": "No encontré la columna del precio y la del código o el nombre del artículo. "
                               "Elegí cuál es cada una."}
        datos = filas[fila_titulos + 1:]
        if len(datos) > filas_maximas:
            raise ValueError(f"El archivo tiene más de {filas_maximas} filas. Dividilo o cambiá el tope en "
                             "Parámetros → Precios de EPP.")
        articulos = self._articulos()
        por_codigo = {clave(c): c for c in articulos}
        por_nombre = indice_por_nombre((c, list(a["variantes"])) for c, a in articulos.items())  # type: ignore[arg-type]
        validas: list[dict[str, object]] = []
        errores: list[dict[str, object]] = []
        vistos: set[tuple[str, str]] = set()

        def celda(fila: Sequence[object], campo: str) -> object:
            indice = elegidas.get(campo)
            return fila[indice] if indice is not None and indice < len(fila) else None

        for numero, fila in enumerate(datos, start=fila_titulos + 2):
            if not any(c not in (None, "") for c in fila):
                continue
            codigo_celda = str(celda(fila, "codigo") or "").strip()
            nombre_celda = str(celda(fila, "nombre") or "").strip()
            try:
                codigo = self._identificar(codigo_celda, nombre_celda, por_codigo, por_nombre, articulos)
                precio = leer_precio(celda(fila, "precio"))
                valor_desde = celda(fila, "desde")
                desde = leer_fecha(valor_desde) if valor_desde not in (None, "") else desde_por_defecto
                validar_desde(desde, hoy, dias_futuro)
                if (codigo, desde.isoformat()) in vistos:
                    raise ValueError("El artículo está repetido en el archivo con la misma fecha.")
            except (ValueError, LookupError) as exc:
                errores.append({"fila": numero, "texto": codigo_celda or nombre_celda or "—", "motivo": str(exc)})
                continue
            vistos.add((codigo, desde.isoformat()))
            actual = self.obtener(codigo, desde)
            validas.append({"fila": numero, "codigo": codigo, "nombre": articulos[codigo]["nombre"],
                            "precio": str(precio), "desde": desde.isoformat(),
                            "precio_anterior": str(actual) if actual is not None else None})
        codigo_vista = uuid4().hex if validas else None
        if codigo_vista:
            momento = datetime.now(UTC)
            with self._bloqueo:
                self._limpiar_vencidas(momento)
                self.repo.vistas_previas[codigo_vista] = {
                    "archivo": (nombre_archivo or "precios").strip()[:200], "filas": validas,
                    "creada_por": actor, "creada_en": momento.isoformat()}
        return {"codigo": codigo_vista, "listo": bool(validas), "encabezados": encabezados, "columnas": elegidas,
                "fila_titulos": fila_titulos + 1, "validas": validas, "errores": errores,
                "mensaje": None if validas else "Ninguna fila se pudo leer. Revisá los errores."}

    @staticmethod
    def _identificar(codigo: str, nombre: str, por_codigo: Mapping[str, str], por_nombre: Mapping[str, set[str]],
                     articulos: Mapping[str, Mapping[str, object]]) -> str:
        if codigo:
            encontrado = por_codigo.get(clave(codigo))
            if encontrado:
                return encontrado
            if not nombre:
                raise LookupError(f"El código «{codigo}» no está en el catálogo de EPP.")
        if not nombre:
            raise ValueError("Falta el código o el nombre del artículo.")
        candidatos = sorted(por_nombre.get(clave(nombre), set()))
        if len(candidatos) == 1:
            return candidatos[0]
        if len(candidatos) > 1:
            raise LookupError(f"«{nombre}» coincide con varios artículos ({', '.join(candidatos[:5])}). "
                              "Poné el código.")
        raise LookupError(f"«{nombre}» no está en el catálogo de EPP. Poné el código del artículo.")

    def _limpiar_vencidas(self, momento: datetime) -> None:
        for codigo in list(self.repo.vistas_previas):
            vista = self.repo.vistas_previas.get(codigo) or {}
            creada = datetime.fromisoformat(str(vista.get("creada_en") or momento.isoformat()))
            if momento - creada > VIGENCIA_VISTA_PREVIA:
                self.repo.vistas_previas.pop(codigo, None)

    def confirmar(self, codigo_vista: str, actor: str) -> dict[str, object]:
        momento = datetime.now(UTC)
        with self._bloqueo:
            vista = self.repo.vistas_previas.get(codigo_vista)
            if vista is None or momento - datetime.fromisoformat(str(vista["creada_en"])) > VIGENCIA_VISTA_PREVIA:
                self.repo.vistas_previas.pop(codigo_vista, None)
                raise LookupError("La vista previa ya no está (venció o ya se confirmó). Subí el archivo de nuevo.")
            articulos = self._articulos()
            cargados = 0
            for fila in vista["filas"]:
                if fila["codigo"] not in articulos:
                    continue
                registro = self._registro(str(fila["codigo"]), Decimal(str(fila["precio"])),
                                          date.fromisoformat(str(fila["desde"])), actor, "ARCHIVO",
                                          str(vista["archivo"]))
                self.repo.precios[str(registro["id"])] = registro
                cargados += 1
            self.repo.vistas_previas.pop(codigo_vista, None)
            self._tocar()
        return {"cargados": cargados, "archivo": vista["archivo"]}
