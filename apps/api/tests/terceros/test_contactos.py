import pytest

from suite_juviar.plataforma.terceros.application.contactos import GestionarContactos
from suite_juviar.plataforma.terceros.infrastructure.contactos_postgres import (
    ContactosPostgreSQL,
)

ADMIN = ["ver_informes", "pedir_turnos", "administrar_contactos"]


class Repo:
    def __init__(self):
        self.contactos = [
            {"telefono": "5491", "tareas": ADMIN, "activo": True},
            {"telefono": "5492", "tareas": ["ver_informes"], "activo": True},
        ]
        self.operaciones = []

    def listar(self, _): return list(self.contactos)
    def eventos(self, _): return []
    def guardar_tareas(self, *args): self.operaciones.append(("tareas", args))
    def baja(self, *args): self.operaciones.append(("baja", args))
    def reemplazar(self, *args): self.operaciones.append(("reemplazo", args))


def test_no_deja_quitar_la_administracion_al_ultimo_admin():
    servicio = GestionarContactos(Repo())
    with pytest.raises(ValueError):
        servicio.tareas("20-1", "5491", {"ver_informes"}, "bodega")


def test_reemplazo_exige_numero_distinto_y_motivo():
    servicio = GestionarContactos(Repo())
    with pytest.raises(ValueError):
        servicio.reemplazar("20-1", "5491", "5491", "bodega", "cambio")
    with pytest.raises(ValueError):
        servicio.reemplazar("20-1", "5491", "5493", "bodega", " ")


def test_reemplazo_delega_una_operacion_atomica():
    repo = Repo()
    GestionarContactos(repo).reemplazar("20-1", "5491", "5493", "bodega", "perdió teléfono")
    assert repo.operaciones == [
        ("reemplazo", ("20-1", "5491", "5493", "bodega", "perdió teléfono"))
    ]


def test_repositorio_tambien_protege_al_ultimo_admin_bajo_bloqueo():
    contactos = [{"telefono": "5491", "tareas": ADMIN}]
    with pytest.raises(ValueError, match="sin administrador"):
        ContactosPostgreSQL._exigir_otro_administrador(
            contactos, "5491", ["ver_informes"]
        )


# --- Teléfonos por vincular ------------------------------------------------------------------

from suite_juviar.plataforma.terceros.busqueda import clave_nombre


def test_clave_nombre_ignora_puntos_orden_y_forma_societaria():
    assert clave_nombre("GOMEZ ANA MARIA.") == clave_nombre("Gómez  Ana María")
    assert clave_nombre("ACME S.R.L") == clave_nombre("ACME SRL") == clave_nombre("Acme S. R. L.")
    assert clave_nombre("SUC DIAZ JOSE") == clave_nombre("SUCESION DE DIAZ JOSE")
    assert clave_nombre("DIAZ JOSE") != clave_nombre("DIAZ JOSE LUIS")


class RepoPendientes:
    def __init__(self):
        self.filas = [
            {"id": 1, "telefono_crudo": "+54 9 2640 00-0001", "telefono": None, "nombre_excel": "GOMEZ ANA MARIA.",
             "sucursal": "CH", "motivo": "ambiguo"},
            {"id": 2, "telefono_crudo": "PEREZ CARLOS - HIJO", "telefono": None, "nombre_excel": "GOMEZ ANA MARIA.",
             "sucursal": "CH", "motivo": "ambiguo"},
            {"id": 3, "telefono_crudo": "264 000-0002", "telefono": None, "nombre_excel": "RUIZ PABLO",
             "sucursal": "CH", "motivo": "ambiguo"},
            {"id": 4, "telefono_crudo": "264 000-0003", "telefono": None, "nombre_excel": "VIDELA OSCAR",
             "sucursal": "MA", "motivo": "sin_coincidencia"},
            {"id": 5, "telefono_crudo": "264 000-0004", "telefono": None, "nombre_excel": "PEREZ JUAN",
             "sucursal": "CH", "motivo": "sin_coincidencia"},
            {"id": 6, "telefono_crudo": "264 000-0001", "telefono": None, "nombre_excel": "Gomez Ana Maria",
             "sucursal": "CH", "motivo": "ambiguo"},
        ]
        self.resueltos, self.marcados, self.descartados = [], [], []
        self.activos = set()

    def pendientes(self):
        hechos = {r[0] for r in self.resueltos} | {m[0] for m in self.marcados} | {d[0] for d in self.descartados}
        return [f for f in self.filas if f["id"] not in hechos]

    def productores_con_entregas(self):
        return [
            {"clientecuit": "27000000001", "razonsocial": "GOMEZ ANA MARIA", "codigos": ["Z00001"], "entregas": 40},
            {"clientecuit": "20111111111", "razonsocial": "RUIZ PABLO", "codigos": ["A1"], "entregas": 3},
            {"clientecuit": "20222222222", "razonsocial": "RUIZ PABLO.", "codigos": ["A2"], "entregas": 5},
            {"clientecuit": "20333333333", "razonsocial": "PEREZ JUAN", "codigos": ["A3"], "entregas": 1},
        ]

    def resolver_pendiente(self, pendiente_id, clientecuit, tareas, actor, motivo):
        telefono = next(f for f in self.filas if f["id"] == pendiente_id)["telefono_crudo"]
        clave = (clientecuit, "".join(c for c in telefono if c.isdigit())[-10:])
        if clave in self.activos:
            raise ValueError("el contacto ya existe y está activo")
        self.activos.add(clave)
        self.resueltos.append((pendiente_id, clientecuit, sorted(tareas), motivo))

    def marcar_pendiente_resuelto(self, pendiente_id, clientecuit, telefono, actor, motivo):
        self.marcados.append((pendiente_id, clientecuit, telefono, motivo))

    def descartar_pendiente(self, pendiente_id, actor, nota):
        self.descartados.append((pendiente_id, nota))


def test_cada_telefono_por_vincular_tiene_su_caso():
    casos = {f["id"]: f["caso"] for f in GestionarContactos(RepoPendientes()).pendientes()}
    assert casos == {1: "listo", 2: "sin_numero", 3: "elegir", 4: "sin_entregas", 5: "listo", 6: "listo"}
    repetido = next(f for f in GestionarContactos(RepoPendientes()).pendientes() if f["id"] == 3)
    assert [p["clientecuit"] for p in repetido["candidatos"]] == ["20222222222", "20111111111"]


def test_vincular_coincidencias_de_una_vez():
    repo = RepoPendientes()
    resultado = GestionarContactos(repo).vincular_coincidencias(
        "bodega", lambda tel: "Ese celular ya está cargado como personal de la empresa." if tel.endswith("0000004") else None)
    assert resultado["vinculados"] == 1 and resultado["ya_estaban"] == 1
    assert resultado["no_vinculados"] == [{"nombre": "PEREZ JUAN",
                                           "motivo": "Ese celular ya está cargado como personal de la empresa."}]
    assert repo.resueltos == [(1, "27000000001", ADMIN_ORDENADO, "el nombre de la planilla coincide con el productor")]
    assert repo.marcados[0][:2] == (6, "27000000001")


ADMIN_ORDENADO = sorted(ADMIN)


def test_descartar_las_filas_sin_numero():
    repo = RepoPendientes()
    assert GestionarContactos(repo).descartar_sin_numero("bodega") == 1
    assert repo.descartados == [(2, "la planilla no trae un número de celular")]
