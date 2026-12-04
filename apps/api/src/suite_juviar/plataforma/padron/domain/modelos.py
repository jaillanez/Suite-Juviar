"""Padrón de personal de cada empresa, leído del Excel que genera Nexus.

No hay conexión directa con Nexus: RRHH baja un Excel por empresa y lo sube en Gestión. Las
columnas se buscan por el encabezado (no por la posición) con la lista de nombres posibles de
Parámetros, así un cambio de orden o de nombre en el Excel no rompe la carga.

Cada persona se guarda como un diccionario simple: un dato nuevo no rompe lo guardado antes.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from suite_juviar.plataforma.empresas import normalizar_empresa

# (clave, título en pantalla). El legajo y el nombre son obligatorios; el resto, si está.
CAMPOS: tuple[tuple[str, str], ...] = (
    ("legajo", "Legajo"),
    ("apellido_nombre", "Apellido y nombre"),
    ("apellido", "Apellido (si viene en una columna aparte)"),
    ("nombre", "Nombre (si viene en una columna aparte)"),
    ("dni", "DNI"),
    ("cuil", "CUIL"),
    ("convenio", "Convenio"),
    ("categoria", "Categoría"),
    ("centro_costos", "Centro de costos"),
    ("sector", "Sector"),
    ("sector_codigo", "Código de sector"),
    ("puesto", "Puesto"),
    ("puesto_codigo", "Código de puesto"),
    ("fecha_ingreso", "Fecha de ingreso"),
    ("correo", "Mail"),
    ("condicion", "Condición (permanente o temporario)"),
)
TITULOS = dict(CAMPOS)

# Nombres de columna que se reconocen si en Parámetros no se cambió nada.
COLUMNAS_POR_DEFECTO: dict[str, list[str]] = {
    "legajo": ["Legajo", "Nro. legajo", "Nº legajo", "N° legajo", "Número de legajo", "Leg."],
    "apellido_nombre": ["Apellido y nombre", "Apellido y nombres", "Apellidos y nombres", "Nombre y apellido",
                        "Empleado", "Agente"],
    "apellido": ["Apellido", "Apellidos"],
    "nombre": ["Nombre", "Nombres"],
    "dni": ["DNI", "Documento", "Nro. documento", "Nro. doc.", "Número de documento"],
    "cuil": ["CUIL", "C.U.I.L.", "CUIL/CUIT", "Nro. CUIL"],
    "convenio": ["Convenio", "CCT", "Convenio colectivo"],
    "categoria": ["Categoría", "Cat."],
    "centro_costos": ["Centro de costos", "Centro de costo", "C. costo", "Centro costo"],
    "sector": ["Sector", "Área", "Departamento"],
    "sector_codigo": ["Código de sector", "Cód. sector"],
    "puesto": ["Puesto", "Tarea", "Función"],
    "puesto_codigo": ["Código de puesto", "Cód. puesto"],
    "fecha_ingreso": ["Fecha de ingreso", "Fecha ingreso", "F. ingreso", "Ingreso"],
    "correo": ["Mail", "E-mail", "Email", "Correo", "Correo electrónico"],
    "condicion": ["Condición", "Permanente/temporario", "Tipo de contrato", "Modalidad", "Tipo de vínculo"],
}
# Si la condición dice alguna de estas palabras, la persona es temporaria; si no, permanente.
PALABRAS_TEMPORARIO_POR_DEFECTO = ["temporario", "temporaria", "temporada", "eventual", "transitorio",
                                   "plazo fijo", "cosecha"]

PERMANENTE = "PERMANENTE"
TEMPORARIO = "TEMPORARIO"

# Datos de la persona que se comparan entre una carga y la siguiente.
DATOS = ("apellido", "nombre", "dni", "cuil", "convenio", "categoria", "centro_costos", "sector",
         "sector_codigo", "puesto", "puesto_codigo", "fecha_ingreso", "correo", "condicion")
TITULOS_DATOS = {**TITULOS, "apellido": "Apellido", "nombre": "Nombre", "condicion": "Condición"}
# Qué columna trae cada dato: si la columna no vino en el Excel, el dato no se toca.
ORIGEN_DATO = {"apellido": ("apellido_nombre", "apellido"), "nombre": ("apellido_nombre", "nombre")}
FILAS_DONDE_BUSCAR_ENCABEZADO = 20
TOPE_FILAS = 20000


def normalizar_texto(valor: object) -> str:
    """Sin tildes, en minúscula y con un espacio entre palabras: «Nº Legajo» → «n legajo»."""
    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", texto.casefold()).split())


def mapeo_completo(guardado: Mapping[str, object] | None) -> dict[str, object]:
    """Lo guardado en Parámetros con los valores por defecto donde no hay nada."""
    guardado = guardado or {}
    columnas = dict(guardado.get("columnas") or {})  # type: ignore[call-overload]
    return {
        "columnas": {campo: list(columnas.get(campo) or COLUMNAS_POR_DEFECTO[campo]) for campo, _ in CAMPOS},
        "palabras_temporario": list(guardado.get("palabras_temporario") or PALABRAS_TEMPORARIO_POR_DEFECTO),  # type: ignore[call-overload]
    }


def validar_mapeo(columnas: Mapping[str, Iterable[str]], palabras_temporario: Iterable[str]) -> dict[str, object]:
    limpias: dict[str, list[str]] = {}
    for campo, _ in CAMPOS:
        nombres = [" ".join(str(n).split()) for n in (columnas.get(campo) or []) if str(n).strip()]
        if len(nombres) > 30 or any(len(n) > 80 for n in nombres):
            raise ValueError(f"Hay demasiados nombres de columna para «{TITULOS[campo]}» o alguno es muy largo.")
        limpias[campo] = nombres
    if not limpias["legajo"]:
        raise ValueError("Escribí al menos un nombre de columna para el legajo.")
    if not limpias["apellido_nombre"] and not limpias["apellido"]:
        raise ValueError("Escribí al menos un nombre de columna para el apellido y nombre.")
    palabras = [" ".join(str(p).split()) for p in palabras_temporario if str(p).strip()]
    if len(palabras) > 30:
        raise ValueError("Son demasiadas palabras para reconocer a un temporario.")
    return {"columnas": limpias, "palabras_temporario": palabras}


@dataclass
class Lectura:
    """Lo que se sacó del Excel: las personas, lo que no se pudo leer y qué columna se usó."""

    personas: dict[str, dict[str, str]] = field(default_factory=dict)
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    columnas: dict[str, str] = field(default_factory=dict)
    fila_encabezado: int = 0


def _ubicar_encabezado(filas: Sequence[Sequence[object]], columnas: Mapping[str, list[str]]
                       ) -> tuple[int, dict[str, int]]:
    """La fila de títulos es la que más columnas reconoce entre las primeras 20."""
    buscados = {campo: {normalizar_texto(n) for n in nombres} - {""} for campo, nombres in columnas.items()}
    mejor: tuple[int, dict[str, int]] = (-1, {})
    for i, fila in enumerate(filas[:FILAS_DONDE_BUSCAR_ENCABEZADO]):
        encontradas: dict[str, int] = {}
        for j, celda in enumerate(fila):
            texto = normalizar_texto(celda)
            if not texto:
                continue
            for campo, nombres in buscados.items():
                if campo not in encontradas and texto in nombres:
                    encontradas[campo] = j
                    break
        if len(encontradas) > len(mejor[1]):
            mejor = (i, encontradas)
    return mejor


def _texto(valor: object) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    return " ".join(str(valor).split())


def _digitos(valor: object) -> str:
    return re.sub(r"\D", "", _texto(valor))


def leer_fecha(valor: object) -> str | None:
    """Fecha en formato ISO; None si no se entiende. Acepta fechas de Excel, 31/12/2020 y 2020-12-31."""
    if valor is None or valor == "":
        return ""
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    if isinstance(valor, int | float) and not isinstance(valor, bool):
        # Número de serie de Excel (días desde el 30/12/1899).
        if 10000 <= valor <= 80000:
            return (date(1899, 12, 30) + timedelta(days=int(valor))).isoformat()
        return None
    texto = str(valor).strip()
    for formato in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y", "%Y-%m-%d %H:%M:%S",
                    "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(texto, formato).date().isoformat()
        except ValueError:
            continue
    return None


def formatear_cuil(digitos: str) -> str:
    return f"{digitos[:2]}-{digitos[2:10]}-{digitos[10:]}" if len(digitos) == 11 else digitos


def condicion_de(valor: object, palabras_temporario: Iterable[str]) -> str:
    texto = normalizar_texto(valor)
    if not texto:
        return ""
    return TEMPORARIO if any(normalizar_texto(p) and normalizar_texto(p) in texto
                             for p in palabras_temporario) else PERMANENTE


def _separar_nombre(completo: str) -> tuple[str, str]:
    """«APELLIDO, Nombre» → (apellido, nombre). Sin coma, todo queda como apellido."""
    if "," in completo:
        apellido, nombre = completo.split(",", 1)
        return apellido.strip(), nombre.strip()
    return completo.strip(), ""


def leer_personas(filas: Sequence[Sequence[object]], mapeo: Mapping[str, object]) -> Lectura:
    columnas: Mapping[str, list[str]] = mapeo["columnas"]  # type: ignore[assignment]
    palabras: list[str] = mapeo["palabras_temporario"]  # type: ignore[assignment]
    lectura = Lectura()
    if not filas:
        lectura.errores.append("El archivo está vacío.")
        return lectura
    indice, ubicadas = _ubicar_encabezado(filas, columnas)
    if "legajo" not in ubicadas or not ({"apellido_nombre", "apellido"} & set(ubicadas)):
        faltan = [TITULOS["legajo"]] if "legajo" not in ubicadas else []
        if not ({"apellido_nombre", "apellido"} & set(ubicadas)):
            faltan.append(TITULOS["apellido_nombre"])
        lectura.errores.append(
            f"No se encontró la columna de {' ni la de '.join(faltan)}. Revisá que el Excel tenga la fila de "
            "títulos o agregá el nombre de esa columna en Parámetros → Excel de Nexus.")
        return lectura
    encabezado = filas[indice]
    lectura.fila_encabezado = indice + 1
    lectura.columnas = {campo: _texto(encabezado[j]) for campo, j in ubicadas.items()}
    datos = filas[indice + 1:]
    if len(datos) > TOPE_FILAS:
        lectura.errores.append(f"El archivo tiene más de {TOPE_FILAS} filas. Revisá que sea el de personal.")
        return lectura

    def celda(fila: Sequence[object], campo: str) -> object:
        j = ubicadas.get(campo)
        return fila[j] if j is not None and j < len(fila) else None

    for numero, fila in enumerate(datos, start=indice + 2):
        if not any(_texto(c) for c in fila):
            continue
        legajo = _texto(celda(fila, "legajo"))
        if not legajo:
            lectura.errores.append(f"Fila {numero}: no tiene legajo; no se cargó.")
            continue
        if len(legajo) > 20:
            lectura.errores.append(f"Fila {numero}: el legajo «{legajo[:20]}…» es demasiado largo; no se cargó.")
            continue
        if legajo in lectura.personas:
            lectura.errores.append(f"Fila {numero}: el legajo {legajo} está repetido; se tomó la primera fila.")
            continue
        apellido = _texto(celda(fila, "apellido"))
        nombre = _texto(celda(fila, "nombre"))
        completo = _texto(celda(fila, "apellido_nombre"))
        if completo and not apellido:
            apellido, nombre_separado = _separar_nombre(completo)
            nombre = nombre or nombre_separado
        if not apellido and not nombre:
            lectura.errores.append(f"Fila {numero}: el legajo {legajo} no tiene apellido ni nombre; no se cargó.")
            continue
        cuil = _digitos(celda(fila, "cuil"))
        dni = _digitos(celda(fila, "dni")).lstrip("0")
        if cuil and len(cuil) != 11:
            lectura.avisos.append(f"Fila {numero}: el CUIL del legajo {legajo} no tiene 11 números; se dejó vacío.")
            cuil = ""
        if not dni and cuil:
            dni = cuil[2:10].lstrip("0")
        fecha = leer_fecha(celda(fila, "fecha_ingreso"))
        if fecha is None:
            lectura.avisos.append(f"Fila {numero}: no se entiende la fecha de ingreso del legajo {legajo}; "
                                  "se dejó vacía.")
            fecha = ""
        correo = _texto(celda(fila, "correo")).lower()
        if correo and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", correo):
            lectura.avisos.append(f"Fila {numero}: el mail del legajo {legajo} no es válido; se dejó vacío.")
            correo = ""
        lectura.personas[legajo] = {
            "legajo": legajo, "apellido": apellido, "nombre": nombre, "dni": dni,
            "cuil": formatear_cuil(cuil), "convenio": _texto(celda(fila, "convenio")),
            "categoria": _texto(celda(fila, "categoria")), "centro_costos": _texto(celda(fila, "centro_costos")),
            "sector": _texto(celda(fila, "sector")), "sector_codigo": _texto(celda(fila, "sector_codigo")),
            "puesto": _texto(celda(fila, "puesto")), "puesto_codigo": _texto(celda(fila, "puesto_codigo")),
            "fecha_ingreso": fecha, "correo": correo,
            "condicion": condicion_de(celda(fila, "condicion"), palabras),
        }
    if not lectura.personas and not lectura.errores:
        lectura.errores.append("Debajo de los títulos no hay ninguna persona.")
    return lectura


def datos_que_trae(columnas: Iterable[str]) -> set[str]:
    """Qué datos de la persona vinieron en este Excel (los demás se conservan como estaban)."""
    presentes = set(columnas)
    return {dato for dato in DATOS if presentes & set(ORIGEN_DATO.get(dato, (dato,)))}


@dataclass
class Comparacion:
    altas: list[dict[str, str]] = field(default_factory=list)
    cambios: list[dict[str, object]] = field(default_factory=list)
    bajas: list[dict[str, str]] = field(default_factory=list)
    sin_cambios: int = 0


def nombre_completo(persona: Mapping[str, object]) -> str:
    apellido, nombre = str(persona.get("apellido") or ""), str(persona.get("nombre") or "")
    return f"{apellido}, {nombre}" if apellido and nombre else (apellido or nombre)


def comparar(actuales: Mapping[str, Mapping[str, object]], nuevas: Mapping[str, Mapping[str, str]],
             traidos: set[str]) -> Comparacion:
    """Altas (incluye a quien vuelve después de una baja), cambios de datos y bajas."""
    resultado = Comparacion()
    for legajo, nueva in nuevas.items():
        actual = actuales.get(legajo)
        if actual is None or not actual.get("activo", True):
            resultado.altas.append({"legajo": legajo, "nombre": nombre_completo(nueva),
                                    "reingreso": "si" if actual is not None else ""})
            continue
        diferencias = [
            {"campo": dato, "titulo": TITULOS_DATOS.get(dato, dato),
             "antes": str(actual.get(dato) or ""), "despues": nueva.get(dato, "")}
            for dato in DATOS if dato in traidos and str(actual.get(dato) or "") != nueva.get(dato, "")
        ]
        if diferencias:
            resultado.cambios.append({"legajo": legajo, "nombre": nombre_completo(nueva),
                                      "diferencias": diferencias})
        else:
            resultado.sin_cambios += 1
    for legajo, actual in actuales.items():
        if actual.get("activo", True) and legajo not in nuevas:
            resultado.bajas.append({"legajo": legajo, "nombre": nombre_completo(actual)})
    resultado.altas.sort(key=lambda x: x["nombre"])
    resultado.cambios.sort(key=lambda x: str(x["nombre"]))
    resultado.bajas.sort(key=lambda x: x["nombre"])
    return resultado


def aplicar(actuales: Mapping[str, Mapping[str, object]], nuevas: Mapping[str, Mapping[str, str]],
            traidos: set[str], empresa: str, momento: str) -> dict[str, dict[str, object]]:
    """El padrón después de la carga. Las bajas se marcan (activo = False), nunca se borran."""
    empresa = normalizar_empresa(empresa)
    resultado: dict[str, dict[str, object]] = {}
    for legajo, actual in actuales.items():
        persona = dict(actual)
        if legajo not in nuevas and persona.get("activo", True):
            persona.update(activo=False, baja_en=momento, actualizado_en=momento)
        resultado[legajo] = persona
    for legajo, nueva in nuevas.items():
        anterior = resultado.get(legajo)
        persona = dict(anterior or {})
        datos = {dato: nueva.get(dato, "") for dato in DATOS if dato in traidos or anterior is None}
        cambio = anterior is None or not anterior.get("activo", True) or any(
            str(anterior.get(k) or "") != v for k, v in datos.items())
        persona.update(datos)
        persona.update(legajo=legajo, empresa=empresa, activo=True)
        if anterior is None or not anterior.get("activo", True):
            persona.update(alta_en=momento, baja_en="")
        if cambio:
            persona["actualizado_en"] = momento
        resultado[legajo] = persona
    return resultado
