"""Fichadas del reloj leídas del Excel que exporta el sistema del reloj (Time).

No hay conexión directa con el reloj ni un ejemplo del archivo: RRHH exporta un Excel por empresa
y lo sube en Gestión. Las columnas se buscan por el título (no por la posición) con la lista de
nombres posibles de Parámetros, así un cambio de orden o de nombre no rompe la carga.

La fecha y la hora pueden venir en una sola celda o en dos, como fecha de Excel (número de serie),
como fecha con formato o como texto (31/12/2026 08:05). Si el Excel no dice si es entrada o
salida, se deduce por el orden dentro del día (Parámetros).
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

# (clave, título en pantalla). Hace falta algo que identifique a la persona y la fecha.
CAMPOS: tuple[tuple[str, str], ...] = (
    ("legajo", "Legajo"),
    ("dni", "DNI"),
    ("cuil", "CUIL"),
    ("nombre", "Nombre (sólo para mostrar)"),
    ("fecha_hora", "Fecha y hora (en una sola columna)"),
    ("fecha", "Fecha"),
    ("hora", "Hora"),
    ("tipo", "Entrada o salida"),
    ("reloj", "Reloj o equipo"),
)
TITULOS = dict(CAMPOS)

# Nombres de columna que se reconocen si en Parámetros no se cambió nada. No importan las
# mayúsculas, las tildes ni los signos: «Nº Legajo» y «nro legajo» son lo mismo.
COLUMNAS_POR_DEFECTO: dict[str, list[str]] = {
    "legajo": ["Legajo", "Nro. legajo", "Nº legajo", "N° legajo", "Número de legajo", "Nro. de legajo", "Leg.",
               "Legajo Nº", "ID empleado", "Nro. empleado", "Número de empleado", "Código de empleado",
               "Cód. empleado", "AC-No.", "Emp No.", "Employee ID", "User ID", "ID de usuario"],
    "dni": ["DNI", "Documento", "Nro. documento", "N° documento", "Nro. doc.", "Número de documento", "Doc."],
    "cuil": ["CUIL", "C.U.I.L.", "CUIL/CUIT", "Nro. CUIL", "CUIT"],
    "nombre": ["Apellido y nombre", "Apellido y nombres", "Nombre y apellido", "Nombre", "Empleado", "Agente",
               "Persona", "Name"],
    "fecha_hora": ["Fecha y hora", "Fecha/hora", "Fecha hora", "Fecha-hora", "Fichada", "Marca", "Marcación",
                   "Fecha de fichada y hora", "Momento", "Registro", "Date time", "Datetime", "Time"],
    "fecha": ["Fecha", "Día", "Fecha de fichada", "Fecha fichada", "Fecha marca", "Fecha de marcación", "Date"],
    "hora": ["Hora", "Hora de fichada", "Hora fichada", "Hora marca", "Hora de marcación", "Horario"],
    "tipo": ["Entrada/salida", "Entrada o salida", "E/S", "Tipo", "Tipo de fichada", "Tipo de marca", "Sentido",
             "Movimiento", "Estado", "Evento", "State", "Check type", "In/Out"],
    "reloj": ["Reloj", "Equipo", "Terminal", "Dispositivo", "Lector", "Punto de marcación", "Ubicación",
              "Device", "Terminal ID"],
}
PALABRAS_ENTRADA_POR_DEFECTO = ["entrada", "ent", "e", "ingreso", "in", "c in", "check in", "i", "0"]
PALABRAS_SALIDA_POR_DEFECTO = ["salida", "sal", "s", "egreso", "out", "c out", "check out", "o", "1"]

ENTRADA = "ENTRADA"
SALIDA = "SALIDA"
INTERMEDIA = "INTERMEDIA"

# Qué hacer cuando el Excel no dice si es entrada o salida.
ALTERNAR = "alternar"  # 1.ª del día entrada, 2.ª salida, 3.ª entrada…
PRIMERA_ULTIMA = "primera_ultima"  # la primera es entrada, la última salida; las del medio, intermedias
MODOS_SIN_TIPO = {ALTERNAR: "Alternar: la 1.ª del día es entrada, la 2.ª salida, la 3.ª entrada…",
                  PRIMERA_ULTIMA: "La primera del día es entrada y la última salida (las del medio no cuentan)"}
# Cómo leer una fecha escrita como texto cuando el día y el mes pueden confundirse (03/04/2026).
DIA_MES = "dia_mes"
MES_DIA = "mes_dia"
ORDENES_FECHA = {DIA_MES: "Día/mes/año (31/12/2026)", MES_DIA: "Mes/día/año (12/31/2026)"}

FILAS_DONDE_BUSCAR_ENCABEZADO = 20
TOPE_FILAS = 200_000
_ORIGEN_EXCEL = date(1899, 12, 30)


def normalizar_texto(valor: object) -> str:
    """Sin tildes, en minúscula y con un espacio entre palabras: «Nº Legajo» → «n legajo»."""
    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", texto.casefold()).split())


def _lista(valores: object, tope: int = 30, largo: int = 80) -> list[str]:
    if not isinstance(valores, Iterable) or isinstance(valores, str | bytes):
        return []
    limpias = [" ".join(str(v).split()) for v in valores if str(v).strip()]
    if len(limpias) > tope or any(len(v) > largo for v in limpias):
        raise ValueError("Hay demasiados nombres en una lista o alguno es muy largo.")
    return limpias


def parametros_completos(guardado: Mapping[str, object] | None) -> dict[str, object]:
    """Lo guardado en Parámetros con los valores por defecto donde no hay nada."""
    guardado = guardado or {}
    columnas = dict(guardado.get("columnas") or {})  # type: ignore[call-overload]
    sin_tipo = guardado.get("sin_tipo")
    orden = guardado.get("orden_fecha")
    return {
        "columnas": {campo: list(columnas.get(campo) or COLUMNAS_POR_DEFECTO[campo]) for campo, _ in CAMPOS},
        "palabras_entrada": list(guardado.get("palabras_entrada") or PALABRAS_ENTRADA_POR_DEFECTO),  # type: ignore[call-overload]
        "palabras_salida": list(guardado.get("palabras_salida") or PALABRAS_SALIDA_POR_DEFECTO),  # type: ignore[call-overload]
        "sin_tipo": sin_tipo if sin_tipo in MODOS_SIN_TIPO else ALTERNAR,
        "orden_fecha": orden if orden in ORDENES_FECHA else DIA_MES,
    }


def validar_parametros(datos: Mapping[str, object]) -> dict[str, object]:
    columnas_entrada = datos.get("columnas") or {}
    if not isinstance(columnas_entrada, Mapping):
        columnas_entrada = {}
    columnas = {campo: _lista(columnas_entrada.get(campo)) for campo, _ in CAMPOS}
    if not (columnas["legajo"] or columnas["dni"] or columnas["cuil"]):
        raise ValueError("Escribí al menos un nombre de columna para el legajo, el DNI o el CUIL.")
    if not (columnas["fecha_hora"] or columnas["fecha"]):
        raise ValueError("Escribí al menos un nombre de columna para la fecha.")
    entrada = [normalizar_texto(p) for p in _lista(datos.get("palabras_entrada"))]
    salida = [normalizar_texto(p) for p in _lista(datos.get("palabras_salida"))]
    if set(entrada) & set(salida):
        raise ValueError("Una misma palabra no puede indicar entrada y salida a la vez.")
    sin_tipo = datos.get("sin_tipo") or ALTERNAR
    orden = datos.get("orden_fecha") or DIA_MES
    if sin_tipo not in MODOS_SIN_TIPO:
        raise ValueError("Elegí cómo deducir la entrada y la salida.")
    if orden not in ORDENES_FECHA:
        raise ValueError("Elegí cómo leer las fechas escritas como texto.")
    return {"columnas": columnas, "palabras_entrada": [p for p in entrada if p],
            "palabras_salida": [p for p in salida if p], "sin_tipo": sin_tipo, "orden_fecha": orden}


@dataclass(frozen=True, slots=True)
class FichadaLeida:
    """Una fila del Excel ya entendida (todavía sin saber a qué persona del padrón corresponde)."""

    fila: int
    legajo: str
    dni: str
    cuil: str
    nombre: str
    momento: datetime
    tipo: str | None
    reloj: str


@dataclass
class Lectura:
    registros: list[FichadaLeida] = field(default_factory=list)
    invalidas: list[dict[str, object]] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    columnas: dict[str, str] = field(default_factory=dict)
    fila_encabezado: int = 0
    leidas: int = 0


def ubicar_encabezado(filas: Sequence[Sequence[object]], columnas: Mapping[str, Sequence[str]]
                      ) -> tuple[int, dict[str, int]]:
    """La fila de títulos es la que más columnas reconoce entre las primeras 20."""
    buscados = {campo: {normalizar_texto(n) for n in columnas.get(campo, [])} - {""} for campo, _ in CAMPOS}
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
    return " ".join(str(valor).split())


def _digitos(valor: object) -> str:
    return re.sub(r"\D", "", _texto(valor))


def _hora_de_fraccion(fraccion: float) -> time:
    segundos = min(round(fraccion * 86400), 86399)
    return time(segundos // 3600, segundos % 3600 // 60, segundos % 60)


def _anio_valido(dia: date) -> bool:
    return 2000 <= dia.year <= 2100


_FECHA = re.compile(r"(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})")
_HORA = re.compile(r"(\d{1,2})[:hH](\d{2})(?:[:.](\d{2})(?:[.,]\d+)?)?\s*(a\.?\s*m\.?|p\.?\s*m\.?)?", re.IGNORECASE)


def _hora_de_texto(texto: str) -> time | None:
    hallada = _HORA.search(texto)
    if not hallada:
        return None
    hora, minuto = int(hallada.group(1)), int(hallada.group(2))
    segundo = int(hallada.group(3) or 0)
    sufijo = (hallada.group(4) or "").replace(".", "").replace(" ", "").lower()
    if sufijo == "pm" and hora < 12:
        hora += 12
    elif sufijo == "am" and hora == 12:
        hora = 0
    if hora > 23 or minuto > 59 or segundo > 59:
        return None
    return time(hora, minuto, segundo)


def _fecha_de_texto(texto: str, orden: str) -> date | None:
    hallada = _FECHA.search(texto)
    if not hallada:
        return None
    a, b, c = hallada.groups()
    try:
        if len(a) == 4:
            return date(int(a), int(b), int(c))
        anio = int(c) + (2000 if len(c) <= 2 else 0)
        primero, segundo = int(a), int(b)
        # Si uno pasa de 12 no hay dudas; si no, manda lo elegido en Parámetros.
        if primero > 12:
            dia, mes = primero, segundo
        elif segundo > 12 or orden == MES_DIA:
            dia, mes = segundo, primero
        else:
            dia, mes = primero, segundo
        return date(anio, mes, dia)
    except ValueError:
        return None


def leer_momento(valor: object, orden: str = DIA_MES) -> tuple[date | None, time | None]:
    """Fecha y hora de una celda. Cualquiera de las dos puede faltar (None).

    Una fecha de Excel sin hora llega como medianoche: se toma como «sin hora». Número de serie de
    Excel: la parte entera son los días desde el 30/12/1899 y la fracción, la hora del día."""
    if valor is None or valor == "":
        return None, None
    if isinstance(valor, datetime):
        redondeado = (valor.replace(tzinfo=None) + timedelta(microseconds=500_000)).replace(microsecond=0)
        hora = redondeado.time()
        return redondeado.date(), (hora if hora != time(0) else None)
    if isinstance(valor, date):
        return valor, None
    if isinstance(valor, time):
        return None, valor.replace(microsecond=0, tzinfo=None)
    if isinstance(valor, int | float) and not isinstance(valor, bool):
        numero = float(valor)
        if 0 <= numero < 1:
            return None, _hora_de_fraccion(numero)
        if 1 <= numero < 2958466:
            dias = int(numero)
            fraccion = numero - dias
            hora = _hora_de_fraccion(fraccion) if fraccion > 1e-9 else None
            return _ORIGEN_EXCEL + timedelta(days=dias), hora
        return None, None
    texto = str(valor).strip()
    if re.fullmatch(r"\d+([.,]\d+)?", texto):
        return leer_momento(float(texto.replace(",", ".")), orden)
    dia = _fecha_de_texto(texto, orden)
    resto = texto[_FECHA.search(texto).end():] if dia else texto  # type: ignore[union-attr]
    return dia, _hora_de_texto(resto)


def leer_hora(valor: object) -> time | None:
    """La hora de una columna «Hora»: texto 08:05, hora de Excel (fracción del día) o fecha y hora."""
    if isinstance(valor, datetime):
        return valor.time().replace(microsecond=0, tzinfo=None)
    if isinstance(valor, int | float) and not isinstance(valor, bool):
        numero = float(valor)
        return _hora_de_fraccion(numero - int(numero)) if numero >= 0 else None
    if isinstance(valor, str) and re.fullmatch(r"\s*\d+([.,]\d+)?\s*", valor):
        return leer_hora(float(valor.strip().replace(",", ".")))
    return leer_momento(valor)[1] if not isinstance(valor, str) else _hora_de_texto(valor)


def leer_tipo(valor: object, entrada: Iterable[str], salida: Iterable[str]) -> str | None:
    texto = normalizar_texto(valor)
    if not texto:
        return None
    for palabras, tipo in ((entrada, ENTRADA), (salida, SALIDA)):
        for palabra in palabras:
            palabra = normalizar_texto(palabra)
            if palabra and (texto == palabra or (len(palabra) >= 3 and texto.startswith(palabra + " "))):
                return tipo
    return None


def leer_fichadas(filas: Sequence[Sequence[object]], parametros: Mapping[str, object]) -> Lectura:
    columnas_param: Mapping[str, Sequence[str]] = parametros["columnas"]  # type: ignore[assignment]
    orden = str(parametros.get("orden_fecha") or DIA_MES)
    entrada: list[str] = list(parametros.get("palabras_entrada") or [])  # type: ignore[call-overload]
    salida: list[str] = list(parametros.get("palabras_salida") or [])  # type: ignore[call-overload]
    indice, columnas = ubicar_encabezado(filas, columnas_param)
    identifica = any(c in columnas for c in ("legajo", "dni", "cuil"))
    fecha = "fecha_hora" in columnas or "fecha" in columnas
    if indice < 0 or not identifica or not fecha:
        faltan = [n for n, ok in (("el legajo (o el DNI o el CUIL)", identifica), ("la fecha", fecha)) if not ok]
        raise ValueError(f"No se encontró la columna de {' ni la de '.join(faltan)} en las primeras "
                         f"{FILAS_DONDE_BUSCAR_ENCABEZADO} filas. Revisá los títulos del Excel o agregalos en "
                         "Parámetros → Reloj y fichadas.")
    lectura = Lectura(fila_encabezado=indice + 1,
                      columnas={campo: _texto(filas[indice][j]) for campo, j in columnas.items()})
    datos = filas[indice + 1:]
    if len(datos) > TOPE_FILAS:
        raise ValueError(f"El Excel tiene más de {TOPE_FILAS:,} filas. Exportá un período más corto.".replace(",", "."))

    def celda(fila: Sequence[object], campo: str) -> object:
        j = columnas.get(campo)
        return fila[j] if j is not None and j < len(fila) else None

    tipos_no_reconocidos: set[str] = set()
    for numero, fila in enumerate(datos, start=indice + 2):
        if not any(c not in (None, "") and str(c).strip() for c in fila):
            continue
        lectura.leidas += 1
        legajo = _texto(celda(fila, "legajo"))
        dni = _digitos(celda(fila, "dni"))
        cuil = _digitos(celda(fila, "cuil"))
        nombre = _texto(celda(fila, "nombre"))[:120]
        if not (legajo or dni or cuil):
            lectura.invalidas.append({"fila": numero, "motivo": "No tiene legajo, DNI ni CUIL."})
            continue
        if "fecha_hora" in columnas:
            original = celda(fila, "fecha_hora")
            dia, hora = leer_momento(original, orden)
            if dia is None and "fecha" in columnas:
                dia = leer_momento(celda(fila, "fecha"), orden)[0]
            if hora is None and "hora" in columnas:
                hora = leer_hora(celda(fila, "hora"))
            if hora is None and isinstance(original, datetime):
                hora = time(0)  # columna «fecha y hora»: una medianoche es una fichada a las 00:00
        else:
            dia, hora = leer_momento(celda(fila, "fecha"), orden)
            if "hora" in columnas and celda(fila, "hora") not in (None, ""):
                hora = leer_hora(celda(fila, "hora"))
            original = celda(fila, "fecha")
        if dia is None or not _anio_valido(dia):
            lectura.invalidas.append({"fila": numero, "motivo": f"La fecha «{_texto(original)[:40]}» no se entiende."})
            continue
        if hora is None:
            lectura.invalidas.append({"fila": numero, "motivo": "Falta la hora de la fichada."})
            continue
        valor_tipo = celda(fila, "tipo")
        tipo = leer_tipo(valor_tipo, entrada, salida) if "tipo" in columnas else None
        if "tipo" in columnas and tipo is None and _texto(valor_tipo):
            tipos_no_reconocidos.add(_texto(valor_tipo)[:30])
        lectura.registros.append(FichadaLeida(numero, legajo, dni, cuil, nombre, datetime.combine(dia, hora), tipo,
                                              _texto(celda(fila, "reloj"))[:60]))
    if "tipo" not in columnas:
        lectura.avisos.append("El Excel no dice si cada fichada es entrada o salida: se deduce por el orden "
                              "dentro del día (se cambia en Parámetros → Reloj y fichadas).")
    if tipos_no_reconocidos:
        lectura.avisos.append("No se reconoció si es entrada o salida en: "
                              + ", ".join(f"«{t}»" for t in sorted(tipos_no_reconocidos)[:10])
                              + ". Se dedujo por el orden; agregá esas palabras en Parámetros → Reloj y fichadas.")
    return lectura


def _normalizar_legajo(valor: str) -> str:
    valor = valor.strip()
    if valor.isdigit():
        return valor.lstrip("0") or "0"
    return valor.casefold()


class Identificador:
    """Busca a la persona en el padrón: primero por legajo, después por DNI y por CUIL."""

    def __init__(self, personas: Iterable[Mapping[str, object]]) -> None:
        self._legajos: dict[str, str] = {}
        self._dnis: dict[str, str] = {}
        self._cuils: dict[str, str] = {}
        for persona in personas:
            legajo = _texto(persona.get("legajo"))
            if not legajo:
                continue
            self._legajos.setdefault(_normalizar_legajo(legajo), legajo)
            cuil = _digitos(persona.get("cuil"))
            dni = _digitos(persona.get("dni")) or (cuil[2:10] if len(cuil) == 11 else "")
            if dni:
                self._dnis.setdefault(dni.lstrip("0"), legajo)
            if len(cuil) == 11:
                self._cuils.setdefault(cuil, legajo)

    @property
    def vacio(self) -> bool:
        return not self._legajos

    def legajo_de(self, leida: FichadaLeida) -> str | None:
        if leida.legajo and (encontrado := self._legajos.get(_normalizar_legajo(leida.legajo))):
            return encontrado
        if leida.dni and (encontrado := self._dnis.get(leida.dni.lstrip("0"))):
            return encontrado
        if len(leida.cuil) == 11:
            return self._cuils.get(leida.cuil) or self._dnis.get(leida.cuil[2:10].lstrip("0"))
        return None


@dataclass(frozen=True, slots=True)
class FichadaIdentificada:
    """Lista para guardar: la persona del padrón, cuándo, entrada o salida y si el tipo se dedujo."""

    legajo: str
    momento: datetime
    tipo: str
    inferido: bool
    reloj: str


def completar_tipos(fichadas: Sequence[tuple[str, FichadaLeida]], modo: str) -> list[FichadaIdentificada]:
    """(legajo, fichada leída) → fichadas con tipo. Las que no lo traen se deducen por el orden
    dentro del día de cada persona."""
    por_dia: dict[tuple[str, date], list[FichadaLeida]] = defaultdict(list)
    for legajo, leida in fichadas:
        por_dia[(legajo, leida.momento.date())].append(leida)
    resultado: list[FichadaIdentificada] = []
    for (legajo, _), del_dia in sorted(por_dia.items(), key=lambda x: (x[0][1], x[0][0])):
        del_dia = sorted(del_dia, key=lambda f: (f.momento, f.fila))
        for posicion, leida in enumerate(del_dia):
            if leida.tipo:
                resultado.append(FichadaIdentificada(legajo, leida.momento, leida.tipo, False, leida.reloj))
                continue
            if modo == PRIMERA_ULTIMA:
                tipo = ENTRADA if posicion == 0 else SALIDA if posicion == len(del_dia) - 1 else INTERMEDIA
            else:
                tipo = ENTRADA if posicion % 2 == 0 else SALIDA
            resultado.append(FichadaIdentificada(legajo, leida.momento, tipo, True, leida.reloj))
    return resultado
