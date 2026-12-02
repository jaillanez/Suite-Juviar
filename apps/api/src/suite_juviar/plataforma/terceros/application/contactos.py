from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from suite_juviar.plataforma.terceros.busqueda import clave_nombre
from suite_juviar.plataforma.terceros.domain.permisos import (
    TAREAS,
    validar_cambio,
    validar_tareas,
)


class Contactos(Protocol):
    def listar(self, clientecuit: str) -> list[dict]: ...
    def eventos(self, clientecuit: str) -> list[dict]: ...
    def guardar_tareas(self, clientecuit: str, telefono: str, tareas: list[str], actor: str) -> None: ...
    def baja(self, clientecuit: str, telefono: str, actor: str, motivo: str) -> None: ...
    def reemplazar(self, clientecuit: str, anterior: str, nuevo: str, actor: str, motivo: str) -> None: ...
    def alta(self, clientecuit: str, telefono: str, tareas: list[str], actor: str, motivo: str) -> None: ...
    def pendientes(self) -> list[dict]: ...
    def descartar_pendiente(self, pendiente_id: int, actor: str, nota: str) -> None: ...
    def buscar_productores(self, consulta: str) -> list[dict]: ...
    def productores(self) -> list[dict]: ...
    def productores_con_entregas(self) -> list[dict]: ...
    def resolver_pendiente(self, pendiente_id: int, clientecuit: str, tareas: set[str], actor: str,
                           motivo: str) -> None: ...
    def marcar_pendiente_resuelto(self, pendiente_id: int, clientecuit: str, telefono: str, actor: str,
                                  motivo: str) -> None: ...

# Qué pasa con cada teléfono de la planilla que no se pudo vincular solo.
LISTO, ELEGIR, SIN_ENTREGAS, SIN_NUMERO = "listo", "elegir", "sin_entregas", "sin_numero"
MOTIVO_COINCIDE = "el nombre de la planilla coincide con el productor"
MOTIVO_SIN_NUMERO = "la planilla no trae un número de celular"


class GestionarContactos:
    def __init__(self, repo: Contactos) -> None:
        self.repo = repo

    def listar(self, clientecuit: str) -> dict:
        return {
            "contactos": self.repo.listar(clientecuit),
            "eventos": self.repo.eventos(clientecuit),
            "tareas_disponibles": sorted(TAREAS),
        }

    def tareas(self, clientecuit: str, telefono: str, tareas: set[str], actor: str) -> None:
        nuevas = validar_tareas(tareas)
        actuales = {
            c["telefono"]: frozenset(c["tareas"])
            for c in self.repo.listar(clientecuit)
            if c["activo"]
        }
        validar_cambio(actuales, telefono, nuevas)
        self.repo.guardar_tareas(clientecuit, telefono, sorted(nuevas), actor)

    def alta(
        self, clientecuit: str, telefono: str, tareas: set[str], actor: str, motivo: str
    ) -> None:
        from suite_juviar.plataforma.terceros.telefono import normalizar

        nuevas = validar_tareas(tareas)
        self.repo.alta(
            clientecuit, normalizar(telefono), sorted(nuevas), actor, motivo.strip()
        )

    def pendientes(self) -> list[dict]:
        """Cada teléfono por vincular con su caso: un solo productor con ese nombre (listo para
        vincular), varios (hay que elegir), ninguno con entregas en el sistema, o sin número."""
        from suite_juviar.plataforma.terceros.telefono import TelefonoInvalido, normalizar

        por_nombre: dict[str, list[dict]] = {}
        for productor in self.repo.productores_con_entregas():
            por_nombre.setdefault(clave_nombre(productor["razonsocial"]), []).append(productor)
        salida = []
        for fila in self.repo.pendientes():
            fila = dict(fila)
            try:
                fila["telefono"] = normalizar(fila.get("telefono") or fila.get("telefono_crudo") or "")
            except TelefonoInvalido:
                fila["telefono"] = None
            candidatos = sorted(por_nombre.get(clave_nombre(fila["nombre_excel"]), []),
                                key=lambda p: -int(p.get("entregas") or 0))
            if fila["telefono"] is None:
                fila["caso"] = SIN_NUMERO
            elif len(candidatos) == 1:
                fila["caso"] = LISTO
            elif candidatos:
                fila["caso"] = ELEGIR
            else:
                fila["caso"] = SIN_ENTREGAS
            fila["candidatos"] = candidatos if fila["telefono"] else []
            fila["entregas"] = sum(int(p.get("entregas") or 0) for p in fila["candidatos"])
            salida.append(fila)
        return sorted(salida, key=lambda f: (-f["entregas"], f["nombre_excel"]))

    def vincular_coincidencias(self, actor: str, permitido: Callable[[str], str | None]) -> dict:
        """Vincula de una vez los teléfonos cuyo nombre coincide con un solo productor, con todos
        los permisos (como al vincular a mano). ``permitido(telefono)`` devuelve por qué no se
        puede (por ejemplo, es de un empleado) o None."""
        from suite_juviar.plataforma.terceros.domain.permisos import TAREAS

        resultado: dict = {"vinculados": 0, "ya_estaban": 0, "no_vinculados": []}
        for fila in self.pendientes():
            if fila["caso"] != LISTO:
                continue
            productor = fila["candidatos"][0]
            motivo = permitido(fila["telefono"])
            if motivo:
                resultado["no_vinculados"].append({"nombre": fila["nombre_excel"], "motivo": motivo})
                continue
            try:
                self.repo.resolver_pendiente(fila["id"], productor["clientecuit"], set(TAREAS), actor, MOTIVO_COINCIDE)
                resultado["vinculados"] += 1
            except ValueError as exc:
                if "ya existe" not in str(exc):
                    resultado["no_vinculados"].append({"nombre": fila["nombre_excel"], "motivo": str(exc)})
                    continue
                # El mismo celular ya estaba vinculado a ese productor (filas repetidas en la planilla).
                self.repo.marcar_pendiente_resuelto(fila["id"], productor["clientecuit"], fila["telefono"], actor,
                                                    "ya estaba vinculado")
                resultado["ya_estaban"] += 1
        return resultado

    def descartar_sin_numero(self, actor: str) -> int:
        filas = [f for f in self.pendientes() if f["caso"] == SIN_NUMERO]
        for fila in filas:
            self.repo.descartar_pendiente(fila["id"], actor, MOTIVO_SIN_NUMERO)
        return len(filas)

    def descartar_pendiente(self, pendiente_id: int, actor: str, nota: str) -> None:
        self.repo.descartar_pendiente(pendiente_id, actor, nota.strip())

    def buscar_productores(self, consulta: str) -> list[dict]:
        return self.repo.buscar_productores(consulta)

    def productores(self) -> list[dict]:
        return self.repo.productores()

    def dar_baja(self, clientecuit: str, telefono: str, actor: str, motivo: str) -> None:
        actuales = {
            c["telefono"]: frozenset(c["tareas"])
            for c in self.repo.listar(clientecuit)
            if c["activo"]
        }
        validar_cambio(actuales, telefono, None)
        self.repo.baja(clientecuit, telefono, actor, motivo)

    def reemplazar(
        self, clientecuit: str, anterior: str, nuevo: str, actor: str, motivo: str
    ) -> None:
        if anterior == nuevo:
            raise ValueError("el teléfono nuevo debe ser distinto")
        if not motivo.strip():
            raise ValueError("el reemplazo exige un motivo")
        self.repo.reemplazar(clientecuit, anterior, nuevo, actor, motivo.strip())
