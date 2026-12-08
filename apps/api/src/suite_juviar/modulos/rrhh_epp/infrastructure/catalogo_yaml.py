"""Catálogo RD 068/11 y matriz sector + puesto desde YAML.

El catálogo se regenera desde el Excel de RRHH. La matriz usa como base los 19
sectores del esquema de ENAV y agrega requisitos específicos por puesto.

Al cargar valida que la matriz no apunte a códigos inexistentes. Es preferible
que la aplicación no arranque a que un operario vea en pantalla un elemento
que no existe.
"""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import yaml

from ..domain.modelos_mvp import ElementoEPP, ItemCatalogo, RequisitoEPP

FRECUENCIAS = {"SEMESTRAL", "ANUAL", "A_DEMANDA"}
TEMPORADAS = {"VERANO", "INVIERNO", "TODO_EL_ANIO"}
PESO = {"BASE": 0, "SECTOR": 1, "PUESTO": 2}


def _orden_codigo(codigo: str) -> tuple[int, str]:
    """Orden natural para códigos textuales: 9, 10, 104, 104-B, 114."""
    numero, _, sufijo = codigo.partition("-")
    return (int(numero) if numero.isdigit() else 9999, sufijo)


class ErrorDeCatalogo(Exception):
    pass


class CatalogoYAML:
    def __init__(
        self,
        ruta_catalogo: str | Path,
        ruta_matriz: str | Path,
        ruta_vida_util: str | Path | None = None,
        ruta_items: str | Path | None = None,
        ruta_cambios_matriz: str | Path | None = None,
        sin_simulados: bool = False,
    ) -> None:
        # Producción: los ítems SIM-* del YAML de ejemplo nunca se cargan; el catálogo de ítems
        # arranca con lo que cargó Higiene y Seguridad desde Gestión (vacío la primera vez).
        self._sin_simulados = sin_simulados
        # Los cambios hechos desde Gestión se guardan aparte del YAML base y se reaplican al
        # arrancar: así no se pierden al reiniciar ni al instalar una versión nueva.
        self._ruta_cambios = Path(ruta_cambios_matriz) if ruta_cambios_matriz else None
        self._ruta_catalogo = Path(ruta_catalogo)
        self._ruta_matriz = Path(ruta_matriz)
        self._ruta_vida_util = Path(ruta_vida_util) if ruta_vida_util else None
        self._ruta_items = Path(ruta_items) if ruta_items else None
        self._vida_familia: dict[str, dict] = {}
        self._vida_codigo: dict[str, dict] = {}
        self._elementos: dict[str, ElementoEPP] = {}
        self._items: dict[str, ItemCatalogo] = {}
        self._base: list[RequisitoEPP] = []
        self._sectores: dict[str, dict] = {}
        self._puestos: dict[str, list[RequisitoEPP]] = {}
        self._estado_matriz = "DESCONOCIDO"
        self._version_norma = ""
        self._estado_vida_util = "SIN_TABLA"
        self._estado_items = "SIN_CATALOGO"
        self._dueno_items = "SIN_DEFINIR"
        self._historial_matriz: list[dict[str, object]] = []
        self._validacion_matriz: dict[str, str] | None = None
        self._items_editados = False
        self._elementos_editados: set[str] = set()
        self._cargar_vida_util()
        self._cargar_catalogo()
        self._cargar_items()
        self._cargar_matriz()
        self._cargar_cambios_matriz()

    def _cargar_cambios_matriz(self) -> None:
        if not self._ruta_cambios or not self._ruta_cambios.exists():
            return
        try:
            datos = json.loads(self._ruta_cambios.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Archivo dañado: se aparta para revisarlo y se sigue con la matriz base.
            self._ruta_cambios.replace(self._ruta_cambios.with_suffix(".danado"))
            return
        self._cargar_catalogo_guardado(datos)
        editados = set()
        for puesto, requisitos in (datos.get("puestos") or {}).items():
            validos = []
            for r in requisitos if isinstance(requisitos, list) else []:
                if (isinstance(r, dict) and r.get("codigo") in self._elementos
                        and r.get("frecuencia") in FRECUENCIAS
                        and r.get("temporada") in TEMPORADAS):
                    validos.append(RequisitoEPP(
                        codigo=str(r["codigo"]), cantidad=max(1, int(r.get("cantidad") or 1)),
                        frecuencia=r["frecuencia"], temporada=r["temporada"],
                        obligatorio=bool(r.get("obligatorio", True)),
                        fundamento=str(r.get("fundamento") or "")[:500], origen="PUESTO",
                    ))
            self._puestos[str(puesto)] = validos
            editados.add(str(puesto))
        self._editados = editados
        self._historial_matriz = list(datos.get("historial") or [])
        validacion = datos.get("validacion")
        # La firma de HyS sólo vale para la matriz exacta que firmó.
        if isinstance(validacion, dict) and validacion.get("huella") == self._huella():
            self._estado_matriz = "VALIDADA_HYS"
            self._validacion_matriz = validacion
        elif editados:
            self._estado_matriz = "PROPUESTA_SIN_VALIDAR"
            self._validacion_matriz = None

    def _cargar_catalogo_guardado(self, datos: dict) -> None:
        """Elementos e ítems editados o importados desde Gestión (sobreviven al reinicio)."""
        campos_elemento = set(ElementoEPP.__dataclass_fields__)
        for fila in datos.get("elementos") or []:
            try:
                elemento = ElementoEPP(**{k: v for k, v in fila.items() if k in campos_elemento})
            except (AttributeError, TypeError):
                continue  # fila dañada: se ignora y queda la del YAML base
            if elemento.codigo:
                self._elementos[elemento.codigo] = elemento
                self._elementos_editados.add(elemento.codigo)
        if datos.get("items") is None:
            return
        campos_item = set(ItemCatalogo.__dataclass_fields__)
        items: dict[str, ItemCatalogo] = {}
        for fila in datos.get("items") or []:
            if not isinstance(fila, dict) or fila.get("elemento_codigo") not in self._elementos:
                continue
            try:
                item = ItemCatalogo(**{k: v for k, v in fila.items() if k in campos_item})
            except TypeError:
                continue
            if not (self._sin_simulados and self._es_simulado(item)):
                items[item.codigo_interno] = item
        self._items = items
        self._items_editados = True
        self._estado_items = str(datos.get("estado_items") or self._estado_items)
        if self._sin_simulados and self._estado_items == "SIMULADO":
            self._estado_items = "SIN_CATALOGO" if not items else "CARGADO_GESTION"

    @staticmethod
    def _es_simulado(item: ItemCatalogo) -> bool:
        return item.codigo_interno.startswith("SIM-") or item.estado == "SIMULADO"

    def _huella(self) -> str:
        import hashlib

        contenido = {p: [asdict(r) for r in self._puestos.get(p, [])] for p in sorted(self._puestos)}
        base = self._ruta_matriz.read_bytes()
        return hashlib.sha256(base + json.dumps(contenido, sort_keys=True).encode()).hexdigest()

    def _guardar_cambios_matriz(self) -> None:
        if not self._ruta_cambios:
            return
        editados = getattr(self, "_editados", set())
        datos = {
            "puestos": {p: [asdict(r) for r in self._puestos.get(p, [])] for p in sorted(editados)},
            "historial": self._historial_matriz,
            "estado": self._estado_matriz,
            "validacion": self._validacion_matriz,
            "elementos": [asdict(self._elementos[c]) for c in sorted(self._elementos_editados)
                          if c in self._elementos],
            "items": [asdict(i) for i in self.listar_items()] if self._items_editados else None,
            "estado_items": self._estado_items,
        }
        self._ruta_cambios.parent.mkdir(parents=True, exist_ok=True)
        temporal = self._ruta_cambios.with_suffix(".tmp")
        temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
        temporal.replace(self._ruta_cambios)

    @property
    def estado_matriz(self) -> str:
        """PROPUESTA_SIN_VALIDAR mientras Higiene y Seguridad no la firme."""
        return self._estado_matriz

    @property
    def version_norma(self) -> str:
        return self._version_norma

    @property
    def sectores_conocidos(self) -> list[str]:
        return sorted(self._sectores)

    @property
    def estado_vida_util(self) -> str:
        return self._estado_vida_util

    @property
    def estado_items(self) -> str:
        return self._estado_items

    @property
    def dueno_items(self) -> str:
        return self._dueno_items

    @property
    def tiene_items_simulados(self) -> bool:
        return any(self._es_simulado(item) for item in self._items.values())

    def _cargar_vida_util(self) -> None:
        if not self._ruta_vida_util or not self._ruta_vida_util.exists():
            return
        datos = yaml.safe_load(self._ruta_vida_util.read_text(encoding="utf-8")) or {}
        self._estado_vida_util = str(datos.get("estado") or "DESCONOCIDO")
        self._vida_familia = datos.get("por_familia") or {}
        self._vida_codigo = datos.get("por_codigo") or {}

    def _vida_util(self, codigo: str, familia: str) -> tuple[int | None, str]:
        if codigo in self._vida_codigo:
            definicion = self._vida_codigo[codigo]
            return definicion.get("dias"), str(definicion.get("criterio") or "")
        if familia in self._vida_familia:
            definicion = self._vida_familia[familia]
            return definicion.get("dias"), str(definicion.get("criterio") or "")
        return None, ""

    def _cargar_catalogo(self) -> None:
        datos = yaml.safe_load(self._ruta_catalogo.read_text(encoding="utf-8")) or {}
        self._version_norma = str(datos.get("version_norma") or "")
        for fila in datos.get("elementos") or []:
            codigo = str(fila["codigo"]).strip()
            if codigo in self._elementos:
                raise ErrorDeCatalogo(f"Código {codigo} duplicado en el catálogo.")
            familia = str(fila.get("familia") or "Otros")
            dias, criterio = self._vida_util(codigo, familia)
            self._elementos[codigo] = ElementoEPP(
                codigo=codigo,
                producto=str(fila["producto"]),
                tipo_modelo=str(fila.get("tipo_modelo") or ""),
                marca=str(fila.get("marca") or ""),
                posee_certificacion=bool(fila.get("posee_certificacion")),
                certificacion=fila.get("certificacion"),
                unidad=str(fila.get("unidad") or "unidad"),
                vida_util_dias=(
                    fila.get("vida_util_dias") if fila.get("vida_util_dias") is not None else dias
                ),
                familia=familia,
                destino_declarado=fila.get("destino_declarado"),
                criterio_vida_util=str(fila.get("criterio_vida_util") or criterio),
            )
        if not self._elementos:
            raise ErrorDeCatalogo(f"{self._ruta_catalogo.name} está vacío.")

    def _cargar_items(self) -> None:
        if not self._ruta_items or not self._ruta_items.exists():
            return
        datos = yaml.safe_load(self._ruta_items.read_text(encoding="utf-8")) or {}
        if self._sin_simulados and str(datos.get("estado") or "") == "SIMULADO":
            return
        self._estado_items = str(datos.get("estado") or "DESCONOCIDO")
        self._dueno_items = str(datos.get("dueno_dato") or "SIN_DEFINIR")
        for fila in datos.get("items") or []:
            codigo = str(fila.get("codigo_interno") or "").strip()
            elemento_codigo = str(fila.get("elemento_codigo") or "").strip()
            if not codigo:
                raise ErrorDeCatalogo("Hay un ítem sin código interno.")
            if codigo in self._items:
                raise ErrorDeCatalogo(f"Código interno {codigo} duplicado.")
            if elemento_codigo not in self._elementos:
                raise ErrorDeCatalogo(
                    f"El ítem {codigo} apunta al elemento inexistente {elemento_codigo}."
                )
            self._items[codigo] = ItemCatalogo(
                codigo_interno=codigo,
                elemento_codigo=elemento_codigo,
                marca=str(fila.get("marca") or "SIN_DATO"),
                modelo=str(fila.get("modelo") or "SIN_DATO"),
                talle=str(fila.get("talle") or "SIN_DATO"),
                color=str(fila.get("color") or "SIN_DATO"),
                estado=str(fila.get("estado") or self._estado_items),
            )
            if self._sin_simulados and self._es_simulado(self._items[codigo]):
                del self._items[codigo]
        simulados = {
            item.codigo_interno.startswith("SIM-") or item.estado == "SIMULADO"
            for item in self._items.values()
        }
        if len(simulados) > 1:
            raise ErrorDeCatalogo(
                "El catálogo de ítems no admite una fusión de registros reales y SIM-*. "
                "La carga aprobada por Higiene y Seguridad debe reemplazar el archivo completo."
            )

    def _leer_requisitos(self, filas: list[dict] | None, contexto: str) -> list[RequisitoEPP]:
        requisitos: list[RequisitoEPP] = []
        for fila in filas or []:
            codigo = str(fila["codigo"]).strip()
            if codigo not in self._elementos:
                raise ErrorDeCatalogo(
                    f"{contexto} pide el código {codigo}, que no está en "
                    f"{self._ruta_catalogo.name}."
                )
            frecuencia = str(fila.get("frecuencia") or "A_DEMANDA")
            temporada = str(fila.get("temporada") or "TODO_EL_ANIO")
            if frecuencia not in FRECUENCIAS:
                raise ErrorDeCatalogo(f"{contexto}/{codigo}: frecuencia inválida '{frecuencia}'.")
            if temporada not in TEMPORADAS:
                raise ErrorDeCatalogo(f"{contexto}/{codigo}: temporada inválida '{temporada}'.")
            requisitos.append(
                RequisitoEPP(
                    codigo=codigo,
                    cantidad=int(fila.get("cantidad") or 1),
                    frecuencia=frecuencia,
                    temporada=temporada,
                    obligatorio=bool(fila.get("obligatorio", True)),
                    fundamento=str(fila.get("fundamento") or ""),
                    origen=contexto.split(" ")[0].upper(),
                )
            )
        return requisitos

    def _cargar_matriz(self) -> None:
        datos = yaml.safe_load(self._ruta_matriz.read_text(encoding="utf-8")) or {}
        self._estado_matriz = str(datos.get("estado") or "DESCONOCIDO")
        self._base = self._leer_requisitos(
            (datos.get("base_operativa") or {}).get("elementos"),
            "BASE operativa",
        )
        for codigo, definicion in (datos.get("sectores") or {}).items():
            self._sectores[str(codigo).strip()] = {
                "nombre": str(definicion.get("nombre") or codigo),
                "aplica_base": bool(definicion.get("aplica_base", True)),
                "elementos": self._leer_requisitos(
                    definicion.get("elementos"),
                    f"SECTOR {codigo}",
                ),
            }
        for codigo, definicion in (datos.get("puestos") or {}).items():
            self._puestos[str(codigo).strip()] = self._leer_requisitos(
                definicion.get("elementos"),
                f"PUESTO {codigo}",
            )

    def obtener_elemento(self, codigo: str) -> ElementoEPP | None:
        return self._elementos.get(str(codigo).strip())

    def listar_elementos(self) -> list[ElementoEPP]:
        return sorted(self._elementos.values(), key=lambda e: _orden_codigo(e.codigo))

    def guardar_elemento(self, elemento: ElementoEPP) -> ElementoEPP:
        self._elementos[elemento.codigo] = elemento
        self._elementos_editados.add(elemento.codigo)
        self._guardar_cambios_matriz()
        return elemento

    def baja_elemento(self, codigo: str) -> ElementoEPP:
        elemento = self.obtener_elemento(codigo)
        if elemento is None:
            raise ErrorDeCatalogo(f"No existe el elemento {codigo}.")
        actualizado = replace(elemento, activo=False)
        self._elementos[codigo] = actualizado
        self._elementos_editados.add(codigo)
        for item in self.items_de(codigo):
            self._items[item.codigo_interno] = replace(item, activo=False)
            self._items_editados = True
        self._guardar_cambios_matriz()
        return actualizado

    def obtener_item(self, codigo_interno: str) -> ItemCatalogo | None:
        return self._items.get(str(codigo_interno).strip())

    def items_de(self, elemento_codigo: str) -> list[ItemCatalogo]:
        return sorted(
            (
                item
                for item in self._items.values()
                if item.elemento_codigo == str(elemento_codigo).strip()
            ),
            key=lambda item: item.codigo_interno,
        )

    def listar_items(self) -> list[ItemCatalogo]:
        return sorted(self._items.values(), key=lambda item: item.codigo_interno)

    def guardar_item(self, item: ItemCatalogo) -> ItemCatalogo:
        if item.elemento_codigo not in self._elementos:
            raise ErrorDeCatalogo(f"El elemento {item.elemento_codigo} no existe.")
        self._items[item.codigo_interno] = item
        self._items_editados = True
        self._guardar_cambios_matriz()
        return item

    def baja_item(self, codigo: str) -> ItemCatalogo:
        item = self.obtener_item(codigo)
        if item is None:
            raise ErrorDeCatalogo(f"No existe el ítem {codigo}.")
        actualizado = replace(item, activo=False)
        self._items[codigo] = actualizado
        self._items_editados = True
        self._guardar_cambios_matriz()
        return actualizado

    def reemplazar_items(self, items: list[ItemCatalogo]) -> None:
        entrantes = {item.codigo_interno: item for item in items}
        for codigo, existente in self._items.items():
            if codigo not in entrantes:
                entrantes[codigo] = replace(existente, activo=False)
        self._items = entrantes
        self._estado_items = "IMPORTADO_HYS"
        self._items_editados = True
        self._guardar_cambios_matriz()

    def matriz_puesto(self, puesto: str) -> list[RequisitoEPP]:
        return list(self._puestos.get(puesto, []))

    def guardar_matriz_puesto(
        self, puesto: str, requisitos: list[RequisitoEPP], autor: str
    ) -> dict[str, object]:
        for requisito in requisitos:
            if requisito.codigo not in self._elementos:
                raise ErrorDeCatalogo(f"No existe el elemento {requisito.codigo}.")
        momento = datetime.now(UTC).isoformat()
        self._puestos[puesto] = requisitos
        self._estado_matriz = "PROPUESTA_SIN_VALIDAR"
        self._validacion_matriz = None
        cambio = {"puesto": puesto, "autor": autor, "momento": momento,
                  "elementos": [r.codigo for r in requisitos]}
        self._historial_matriz.append(cambio)
        self._editados = getattr(self, "_editados", set()) | {puesto}
        self._guardar_cambios_matriz()
        return cambio

    def validar_matriz(self, actor: str) -> dict[str, str]:
        self._estado_matriz = "VALIDADA_HYS"
        self._validacion_matriz = {
            "firmada_por": actor, "firmada_en": datetime.now(UTC).isoformat(),
            "huella": self._huella(),
        }
        self._guardar_cambios_matriz()
        return self._validacion_matriz

    @property
    def historial_matriz(self) -> list[dict[str, object]]:
        return list(self._historial_matriz)

    @property
    def validacion_matriz(self) -> dict[str, str] | None:
        return self._validacion_matriz

    def requisitos_de(self, sector_codigo: str, puesto_codigo: str) -> list[RequisitoEPP]:
        """Compone base + sector + puesto sin repetir ni reducir cantidades."""
        sector = self._sectores.get(str(sector_codigo).strip())
        acumulado: dict[str, RequisitoEPP] = {}

        def sumar(requisitos: list[RequisitoEPP]) -> None:
            for requisito in requisitos:
                previo = acumulado.get(requisito.codigo)
                if (
                    previo is None
                    or PESO[requisito.origen] > PESO[previo.origen]
                    or (
                        PESO[requisito.origen] == PESO[previo.origen]
                        and requisito.cantidad > previo.cantidad
                    )
                ):
                    acumulado[requisito.codigo] = requisito

        if sector is None or sector["aplica_base"]:
            sumar(self._base)
        if sector is not None:
            sumar(sector["elementos"])
        sumar(self._puestos.get(str(puesto_codigo).strip(), []))
        return sorted(
            acumulado.values(),
            key=lambda requisito: (
                not requisito.obligatorio,
                self._elementos[requisito.codigo].familia,
                _orden_codigo(requisito.codigo),
            ),
        )

    def sector_definido(self, sector_codigo: str) -> bool:
        return str(sector_codigo).strip() in self._sectores

    def nombre_sector(self, sector_codigo: str) -> str:
        sector = self._sectores.get(str(sector_codigo).strip())
        return str(sector["nombre"]) if sector else str(sector_codigo)

    def aplica_base(self, sector_codigo: str) -> bool:
        sector = self._sectores.get(str(sector_codigo).strip())
        return bool(sector["aplica_base"]) if sector else True

    FAMILIAS_CRITICAS: ClassVar[frozenset[str]] = frozenset(
        {
            "Guantes",
            "Calzado de seguridad",
            "Protección ocular",
            "Protección auditiva",
            "Protección respiratoria",
            "Protección de cráneo",
            "Protección contra caídas",
            "Protección facial",
            "Filtros y cartuchos",
            "Protección para soldadura",
        }
    )
    REFERENCIAS_DEROGADAS: ClassVar[tuple[str, ...]] = (
        "896/99",
        "896/1999",
        "SELLO S",
    )

    def alertas(self) -> list[dict[str, object]]:
        """Auditoría informativa: nunca bloquea una entrega."""
        salida: list[dict[str, object]] = []
        for elemento in self.listar_elementos():
            motivos: list[str] = []
            if not elemento.marca:
                motivos.append("sin marca declarada")
            if not elemento.tipo_modelo:
                motivos.append("sin tipo/modelo declarado")
            if not elemento.posee_certificacion and elemento.familia in self.FAMILIAS_CRITICAS:
                motivos.append(
                    f"sin certificación declarada, y {elemento.familia.lower()} debería tenerla"
                )
            certificacion = (elemento.certificacion or "").upper()
            for comilla in ('"', "'", "\u201c", "\u201d", "\u00ab", "\u00bb"):
                certificacion = certificacion.replace(comilla, "")
            if any(referencia in certificacion for referencia in self.REFERENCIAS_DEROGADAS):
                motivos.append(
                    "cita una referencia derogada por la Res. SIC 18/2025 "
                    "(que eliminó el sello S y reemplazó a la Res. 896/99)"
                )
            if elemento.vida_util_dias is None and elemento.familia != "Protección lumbar":
                motivos.append("sin vida útil definida: el sistema no puede avisar vencimiento")
            if motivos:
                salida.append(
                    {
                        "codigo": elemento.codigo,
                        "producto": elemento.producto,
                        "tipo_modelo": elemento.tipo_modelo,
                        "familia": elemento.familia,
                        "motivos": motivos,
                    }
                )
        return salida
