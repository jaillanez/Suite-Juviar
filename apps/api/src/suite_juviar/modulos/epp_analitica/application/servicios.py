from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from suite_juviar.plataforma.empresas import normalizar_empresa

from ..domain.modelos import (
    AGRUPACIONES,
    SIN_CENTRO,
    ComparacionInvalida,
    CostoAcumulado,
    CostoPersona,
    ExportacionNoPermitida,
    MetricasItem,
    MovimientoEPP,
)
from ..domain.puertos import FuenteEntregas, PrecioItem


def _empresa(valor: str | None) -> str:
    return str(normalizar_empresa((valor or "").strip().upper()))


class AnalizarEPP:
    def __init__(self, fuente: FuenteEntregas, precios: PrecioItem, muestra_minima: int = 5):
        if muestra_minima < 2:
            raise ValueError("La muestra mínima debe ser al menos 2.")
        self.fuente = fuente
        self.precios = precios
        self.muestra_minima = muestra_minima

    @property
    def datos_simulados(self) -> bool:
        return self.fuente.simulada or self.precios.simulada

    def metricas(self, desde: date, hasta: date) -> list[MetricasItem]:
        movimientos = self.fuente.listar(desde, hasta)
        por_item: dict[tuple[str, str, str], list[MovimientoEPP]] = defaultdict(list)
        for movimiento in movimientos:
            por_item[(movimiento.item_codigo, movimiento.sector, movimiento.puesto)].append(
                movimiento
            )
        salida = []
        for (item, sector, puesto), filas in sorted(por_item.items()):
            fechas: dict[str, list[MovimientoEPP]] = defaultdict(list)
            for fila in filas:
                fechas[fila.legajo].append(fila)
            duraciones = [
                (ordenadas[i].fecha - ordenadas[i - 1].fecha).days
                for valores in fechas.values()
                for ordenadas in [sorted(valores, key=lambda f: f.fecha)]
                for i in range(1, len(ordenadas))
                if ordenadas[i].motivo_entrega.upper() in {"ROTURA", "DESGASTE"}
            ]
            suficiente = len(duraciones) >= self.muestra_minima
            reclamos = Counter(f.reclamo_calidad for f in filas if f.reclamo_calidad)
            total_reclamos = sum(reclamos.values())
            costo, sin_precio, _ = self._valorizar(filas)
            salida.append(
                MetricasItem(
                    item_codigo=item,
                    sector=sector,
                    puesto=puesto,
                    consumo=sum(f.cantidad for f in filas),
                    reclamos=dict(reclamos),
                    reclamos_total=total_reclamos,
                    reclamos_proporcion=round(total_reclamos / len(filas), 4),
                    muestra_entregas=len(filas),
                    muestra_duracion=len(duraciones),
                    duracion_promedio_dias=(
                        sum(duraciones) / len(duraciones) if suficiente else None
                    ),
                    estado_duracion="CALCULADO" if suficiente else "SIN_DATOS_SUFICIENTES",
                    elemento_codigo=filas[0].elemento_codigo,
                    costo=costo,
                    unidades_sin_precio=sin_precio,
                )
            )
        return salida

    def _valorizar(self, filas: list[MovimientoEPP]) -> tuple[Decimal, int, set[str]]:
        """Suma con el precio vigente el día de cada entrega. Lo que no tiene precio no suma: se
        devuelve aparte (unidades y artículos) para avisarlo, nunca como cero."""
        total = Decimal(0)
        sin_precio = 0
        articulos: set[str] = set()
        for fila in filas:
            precio = self.precios.obtener(fila.item_codigo, fila.fecha)
            if precio is None:
                sin_precio += fila.cantidad
                articulos.add(fila.item_codigo)
            else:
                total += precio * fila.cantidad
        return total, sin_precio, articulos

    def costos(self, desde: date, hasta: date, por: str = "persona",
               empresa: str | None = None) -> list[CostoAcumulado]:
        """Costo acumulado de las entregas del período por persona, sector o centro de costos."""
        if por not in AGRUPACIONES:
            raise ValueError("Agrupá por persona, sector o centro de costos.")
        empresa = _empresa(empresa) if empresa else None
        grupos: dict[str, list[MovimientoEPP]] = defaultdict(list)
        for fila in self.fuente.listar(desde, hasta):
            if empresa and _empresa(fila.empresa) != empresa:
                continue
            if por == "persona":
                clave = fila.legajo
            elif por == "sector":
                clave = fila.sector
            else:
                clave = fila.centro_costos or SIN_CENTRO
            grupos[clave].append(fila)
        salida = []
        for clave, filas in grupos.items():
            costo, sin_precio, articulos = self._valorizar(filas)
            primera = filas[0]
            if por == "persona":
                nombre = primera.persona or clave
            elif por == "sector":
                nombre = primera.sector_nombre or clave
            else:
                nombre = clave
            empresas = sorted({_empresa(f.empresa) for f in filas if f.empresa})
            salida.append(CostoAcumulado(
                clave=clave, nombre=nombre, empresa=" y ".join(empresas),
                entregas=len({f.entrega_id for f in filas}), unidades=sum(f.cantidad for f in filas),
                costo=costo, unidades_sin_precio=sin_precio, articulos_sin_precio=tuple(sorted(articulos)),
            ))
        return sorted(salida, key=lambda c: (-c.costo, c.nombre))

    def costos_por_persona(self, desde: date, hasta: date) -> list[CostoPersona]:
        totales: dict[str, Decimal] = defaultdict(Decimal)
        faltantes: set[str] = set()
        personas: set[str] = set()
        for fila in self.fuente.listar(desde, hasta):
            personas.add(fila.legajo)
            precio = self.precios.obtener(fila.item_codigo, fila.fecha)
            if precio is None:
                faltantes.add(fila.legajo)
            else:
                totales[fila.legajo] += precio * fila.cantidad
        return [
            CostoPersona(
                legajo=legajo,
                costo=None if legajo in faltantes else totales[legajo],
                faltante=("Falta precio real de Compras" if legajo in faltantes else None),
            )
            for legajo in sorted(personas)
        ]

    def comparar(self, item_a: str, item_b: str, desde: date, hasta: date):
        movimientos = self.fuente.listar(desde, hasta)
        elementos = {
            codigo: {m.elemento_codigo for m in movimientos if m.item_codigo == codigo}
            for codigo in (item_a, item_b)
        }
        if not elementos[item_a] or not elementos[item_b]:
            raise ComparacionInvalida("Ambos ítems deben tener entregas en el período.")
        if elementos[item_a] != elementos[item_b] or len(elementos[item_a]) != 1:
            raise ComparacionInvalida("Sólo se comparan ítems del mismo elemento normativo.")
        metricas = self.metricas(desde, hasta)
        resultados = {
            codigo: [m for m in metricas if m.item_codigo == codigo] for codigo in (item_a, item_b)
        }
        razones = {
            codigo: (
                None
                if filas and all(f.estado_duracion == "CALCULADO" for f in filas)
                else f"{codigo}: sin datos suficientes; requiere {self.muestra_minima} reposiciones concluyentes"
            )
            for codigo, filas in resultados.items()
        }
        precios = {codigo: self.precios.obtener(codigo, hasta) for codigo in (item_a, item_b)}
        return {
            "habilitado": not any(razones.values()),
            "items": resultados,
            "razones": razones,
            "precios": precios,
            "precio_leyenda": "Algún modelo todavía no tiene precio cargado (sin precio)"
            if any(v is None for v in precios.values())
            else None,
            "muestra_minima": self.muestra_minima,
            "fecha_corte": hasta.isoformat(),
        }

    def exportacion(self, desde: date, hasta: date, elemento: str | None = None,
                    sector: str | None = None, puesto: str | None = None) -> dict[str, object]:
        """Estadísticas de descarte y reemplazo para Excel; nunca con datos simulados."""
        movimientos = [
            m for m in self.fuente.listar(desde, hasta)
            if (not elemento or m.elemento_codigo == elemento)
            and (not sector or m.sector == sector) and (not puesto or m.puesto == puesto)
        ]
        if self.datos_simulados or any(m.item_codigo.startswith("SIM-") for m in movimientos):
            raise ExportacionNoPermitida(
                "Los datos simulados no se pueden exportar como evidencia."
            )
        metricas = [
            m for m in self.metricas(desde, hasta)
            if (not elemento or m.elemento_codigo == elemento)
            and (not sector or m.sector == sector) and (not puesto or m.puesto == puesto)
        ]
        reemplazos: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        for m in movimientos:
            reemplazos[(m.elemento_codigo, m.item_codigo)][m.motivo_entrega.upper()] += m.cantidad
        return {
            "desde": desde, "hasta": hasta,
            "filtros": {"elemento": elemento, "sector": sector, "puesto": puesto},
            "metricas": metricas,
            "reemplazos": {clave: dict(motivos) for clave, motivos in sorted(reemplazos.items())},
            "muestra_minima": self.muestra_minima,
        }
