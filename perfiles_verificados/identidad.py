"""Verificación local de contraseñas y nombres de cuenta."""
from functools import lru_cache
import secrets
from threading import BoundedSemaphore
from time import monotonic
import unicodedata

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

_minimo = 15
_maximo = 128
_ph = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, type=Type.ID)
_capacidad = BoundedSemaphore(2)
CLAVE_SESION = "_estudios_sesion_privada"
DURACION_SESION = 8 * 60 * 60


def normalizar(nombre: str) -> tuple[str, str]:
    visible = " ".join(unicodedata.normalize("NFKC", nombre).split())
    if not 3 <= len(visible) <= 48 or not all(c.isalnum() or c in " ._-" for c in visible):
        raise ValueError("Usa un nombre de 3 a 48 caracteres, con letras, números, espacios, punto, guion o guion bajo.")
    clave = visible.casefold()
    return visible, clave


def hash_nuevo(contraseña: str) -> str:
    if not _minimo <= len(contraseña) <= _maximo:
        raise ValueError("Usa una contraseña de 15 a 128 caracteres.")
    with _capacidad:
        return _ph.hash(contraseña)


@lru_cache(maxsize=1)
def _huella_desconocida() -> str:
    return hash_nuevo(secrets.token_urlsafe(32))


def coincide(contraseña: str, huella: str | None) -> bool:
    if not _minimo <= len(contraseña) <= _maximo:
        return False
    candidata = huella or _huella_desconocida()
    try:
        with _capacidad:
            coincide_hash = _ph.verify(candidata, contraseña)
        return bool(huella and coincide_hash)
    except (InvalidHashError, VerificationError):
        return False


def abrir_sesion(state, usuario: str) -> None:
    state[CLAVE_SESION] = (usuario, monotonic() + DURACION_SESION)


def sesion_actual(state) -> str | None:
    valor = state.get(CLAVE_SESION)
    if not isinstance(valor, tuple) or len(valor) != 2:
        return None
    usuario, vence = valor
    if isinstance(usuario, str) and usuario.startswith("local:") and monotonic() < vence:
        return usuario
    cerrar_sesion(state)
    return None


def cerrar_sesion(state) -> None:
    # Evita que una cuenta reutilice la selección, archivos o resultados de otra.
    for key in list(state):
        del state[key]
