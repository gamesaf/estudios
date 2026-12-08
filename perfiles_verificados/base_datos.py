"""Persistencia PostgreSQL para planes, sesiones de estudio y tests corregidos."""

import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Iterator
from uuid import uuid4

from perfiles_verificados import identidad

import psycopg2
import streamlit as st
from psycopg2.extras import RealDictCursor

DAYS_OF_WEEK = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")


@contextmanager
def _connection() -> Iterator[RealDictCursor]:
    try:
        database_url = st.secrets["DB_URL"]
    except (FileNotFoundError, KeyError) as error:
        raise ValueError(
            "Configura DB_URL en .streamlit/secrets.toml antes de iniciar la app."
        ) from error
    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("DB_URL está vacío o no es una cadena válida.")
    if "[YOUR-PASSWORD]" in database_url:
        raise ValueError(
            "Reemplaza [YOUR-PASSWORD] en DB_URL por la contraseña real "
            "de la base de datos de Supabase."
        )

    try:
        connection = psycopg2.connect(database_url)
    except psycopg2.OperationalError as error:
        if "could not translate host name" in str(error).lower():
            raise ValueError(
                "No se pudo resolver el host de DB_URL. Verifica la URI de "
                "conexión de Supabase; si la conexión directa no funciona en "
                "tu red, usa la URI de Session pooler del panel de Supabase."
            ) from error
        raise
    try:
        with connection:
            with connection.cursor(cursor_factory=RealDictCursor) as cursor:
                yield cursor
    finally:
        connection.close()


def _usuario_actual() -> str:
    usuario = identidad.sesion_actual(st.session_state)
    if usuario is None:
        raise PermissionError("Inicia sesión con tu nombre y contraseña.")
    return usuario


def obtener_perfil() -> dict[str, Any] | None:
    with _connection() as connection:
        connection.execute("SELECT nombre FROM perfiles_estudio WHERE id = %s",
                           (_usuario_actual(),))
        return connection.fetchone()


def _intento_permitido(cursor, clave: str, maximo: int) -> bool:
    # Una sola operación atómica evita saltarse el límite con sesiones paralelas.
    cursor.execute(
        """INSERT INTO estudios_intentos_acceso (clave, vence, intentos)
           VALUES (%s, NOW() + INTERVAL '15 minutes', 1)
           ON CONFLICT (clave) DO UPDATE SET
               vence = CASE WHEN estudios_intentos_acceso.vence <= NOW()
                            THEN EXCLUDED.vence ELSE estudios_intentos_acceso.vence END,
               intentos = CASE WHEN estudios_intentos_acceso.vence <= NOW() THEN 1
                               ELSE LEAST(estudios_intentos_acceso.intentos + 1, %s) END
           RETURNING intentos""",
        (clave, maximo + 1),
    )
    permitido = cursor.fetchone()["intentos"] <= maximo
    cursor.execute("DELETE FROM estudios_intentos_acceso WHERE vence < NOW() - INTERVAL '1 hour'")
    return permitido


def registrar(nombre: str, contraseña: str) -> str | None:
    visible, normalizado = identidad.normalizar(nombre)
    # Cadencia global conservadora para el formulario público de registro.
    with _connection() as connection:
        if not _intento_permitido(connection, "alta:global", 100):
            return None
    huella = identidad.hash_nuevo(contraseña)
    usuario = "local:" + uuid4().hex
    with _connection() as connection:
        connection.execute(
            """INSERT INTO perfiles_estudio (id, nombre, usuario_normalizado, password_hash)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (usuario_normalizado) DO NOTHING RETURNING id""",
            (usuario, visible, normalizado, huella),
        )
        fila = connection.fetchone()
    return fila["id"] if fila else None


def autenticar(nombre: str, contraseña: str) -> str | None:
    _, normalizado = identidad.normalizar(nombre)
    clave = "login:" + normalizado
    # Limita hashes tanto de un usuario concreto como de nombres al azar.
    with _connection() as connection:
        if not _intento_permitido(connection, "login:global", 300):
            return None
    with _connection() as connection:
        if not _intento_permitido(connection, clave, 8):
            return None
        connection.execute(
            "SELECT id, password_hash FROM perfiles_estudio WHERE usuario_normalizado = %s",
            (normalizado,),
        )
        perfil = connection.fetchone()
    if not identidad.coincide(contraseña, perfil["password_hash"] if perfil else None):
        return None
    with _connection() as connection:
        connection.execute("DELETE FROM estudios_intentos_acceso WHERE clave = %s", (clave,))
    return perfil["id"]


def inicializar_base_datos() -> None:
    """Migra el esquema una vez, sin borrar ni asignar exámenes históricos."""
    with _connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(804629115)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS estudios_perfiles_schema (version INTEGER PRIMARY KEY)"
        )
        connection.execute(
            "SELECT EXISTS(SELECT 1 FROM estudios_perfiles_schema WHERE version = 2) AS migrado"
        )
        if connection.fetchone()["migrado"]:
            return
        connection.execute(
            """CREATE TABLE IF NOT EXISTS perfiles_estudio (
                id TEXT PRIMARY KEY, nombre TEXT NOT NULL
            )"""
        )
        connection.execute(
            "ALTER TABLE perfiles_estudio ADD COLUMN IF NOT EXISTS usuario_normalizado TEXT"
        )
        connection.execute(
            "ALTER TABLE perfiles_estudio ADD COLUMN IF NOT EXISTS password_hash TEXT"
        )
        # Conserva cualquier dato histórico de OAuth sin usarlo en el acceso nuevo.
        connection.execute(
            "SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE "
            "table_schema = current_schema() AND table_name = 'perfiles_estudio' "
            "AND column_name = 'correo') AS tenia_correo"
        )
        if connection.fetchone()["tenia_correo"]:
            connection.execute("ALTER TABLE perfiles_estudio ALTER COLUMN correo DROP NOT NULL")
        connection.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS uq_perfiles_usuario_normalizado
               ON perfiles_estudio(usuario_normalizado)"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS estudios_intentos_acceso (
                clave TEXT PRIMARY KEY, vence TIMESTAMPTZ NOT NULL, intentos INTEGER NOT NULL
            )"""
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS planes_estudio (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                asignatura TEXT NOT NULL,
                tipo_asignatura TEXT NOT NULL,
                creado_en TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP::text),
                plan_json TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            SELECT column_name AS name
            FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = %s
            """,
            ("planes_estudio",),
        )
        columns = {row["name"] for row in connection.fetchall()}
        if "fecha_examen" not in columns:
            connection.execute("ALTER TABLE planes_estudio ADD COLUMN fecha_examen TEXT")
        if "horas_diarias" not in columns:
            connection.execute(
                "ALTER TABLE planes_estudio ADD COLUMN horas_diarias REAL NOT NULL DEFAULT 2"
            )
        if "es_demo" not in columns:
            connection.execute(
                "ALTER TABLE planes_estudio ADD COLUMN es_demo INTEGER NOT NULL DEFAULT 0"
            )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sesiones_estudio (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                plan_id BIGINT NOT NULL REFERENCES planes_estudio(id) ON DELETE CASCADE,
                posicion INTEGER NOT NULL,
                bloque INTEGER NOT NULL,
                titulo TEXT NOT NULL,
                apuntes TEXT NOT NULL,
                test_json TEXT NOT NULL,
                fecha_sesion TEXT NOT NULL,
                completada INTEGER NOT NULL DEFAULT 0,
                color_tema TEXT NOT NULL DEFAULT '',
                UNIQUE(plan_id, posicion)
            )
            """
        )
        connection.execute(
            """
            SELECT column_name AS name
            FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = %s
            """,
            ("sesiones_estudio",),
        )
        session_columns = {row["name"] for row in connection.fetchall()}
        if "completada" not in session_columns:
            connection.execute(
                "ALTER TABLE sesiones_estudio ADD COLUMN completada INTEGER NOT NULL DEFAULT 0"
            )
        if "color_tema" not in session_columns:
            connection.execute(
                "ALTER TABLE sesiones_estudio ADD COLUMN color_tema TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS intentos_test (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                sesion_id BIGINT NOT NULL REFERENCES sesiones_estudio(id) ON DELETE CASCADE,
                nota REAL NOT NULL,
                feedback_json TEXT NOT NULL,
                creado_en TEXT NOT NULL DEFAULT (CURRENT_TIMESTAMP::text)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sesiones_fecha ON sesiones_estudio(fecha_sesion)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_intentos_sesion ON intentos_test(sesion_id)"
        )
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS uq_intentos_test_sesion
            ON intentos_test(sesion_id)
            """
        )

        connection.execute(
            """ALTER TABLE planes_estudio ADD COLUMN IF NOT EXISTS propietario_id TEXT
               REFERENCES perfiles_estudio(id)"""
        )
        connection.execute(
            """CREATE INDEX IF NOT EXISTS idx_planes_propietario
               ON planes_estudio(propietario_id)"""
        )
        # El backend conecta directamente como dueño de las tablas; la API
        # pública de Supabase no debe poder leerlas ni escribirlas.
        tablas = "perfiles_estudio, planes_estudio, sesiones_estudio, intentos_test, estudios_intentos_acceso"
        for tabla in tablas.split(", "):
            connection.execute(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY")
        connection.execute(f"REVOKE ALL ON TABLE {tablas} FROM PUBLIC")
        connection.execute("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")
        for row in connection.fetchall():
            connection.execute(f"REVOKE ALL ON TABLE {tablas} FROM {row['rolname']}")
        connection.execute("ALTER TABLE estudios_perfiles_schema ENABLE ROW LEVEL SECURITY")
        connection.execute("REVOKE ALL ON TABLE estudios_perfiles_schema FROM PUBLIC")
        connection.execute("INSERT INTO estudios_perfiles_schema (version) VALUES (2)")


def _insert_session(
    connection: RealDictCursor,
    plan_id: int,
    position: int,
    session: dict[str, Any],
    scheduled_date: str,
    color_tema: str = "",
) -> None:
    test = dict(
        session.get("test_evaluacion") or {"tipo": "Repaso", "preguntas": []}
    )
    test["elementos_visuales_sugeridos"] = session.get(
        "elementos_visuales_sugeridos", []
    )
    notes = (
        session.get("apuntes_sintetizados_modal")
        or session.get("apuntes_sintetizados")
        or ""
    )
    if isinstance(notes, dict):
        notes = json.dumps(notes, ensure_ascii=False)
    elif not isinstance(notes, str):
        raise ValueError("Los apuntes sintetizados deben ser texto o un objeto JSON.")
    connection.execute(
        """
        INSERT INTO sesiones_estudio
            (plan_id, posicion, bloque, titulo, apuntes, test_json, fecha_sesion, color_tema)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
        """,
        (
            plan_id,
            position,
            int(session.get("bloque", position + 1)),
            session.get("titulo_sesion") or f"Bloque {position + 1}",
            notes,
            json.dumps(test, ensure_ascii=False),
            scheduled_date,
            session.get("color_tema") or color_tema,
        ),
    )


def fechas_estudio_disponibles(
    fecha_examen: date,
    dias_estudio: list[int],
    fecha_inicio: date | None = None,
) -> list[date]:
    """Devuelve los días seleccionados desde el inicio hasta antes del examen."""
    selected_days = set(dias_estudio)
    if not selected_days or any(day < 0 or day > 6 for day in selected_days):
        raise ValueError("Selecciona al menos un día válido para estudiar.")

    current_date = fecha_inicio or date.today()
    available_dates = []
    while current_date < fecha_examen:
        if current_date.weekday() in selected_days:
            available_dates.append(current_date)
        current_date += timedelta(days=1)
    return available_dates


def guardar_plan(
    asignatura: str,
    tipo_asignatura: str,
    horas_diarias: float,
    fecha_examen: date | None,
    datos_plan: dict[str, Any],
    dias_estudio: list[int] | None = None,
    es_demo: bool = False,
) -> int:
    """Guarda un plan y sus sesiones en una sola transacción."""
    usuario = _usuario_actual()
    canonical_sessions = "planificacion_sesiones" in datos_plan
    sessions = datos_plan.get("planificacion_sesiones") or datos_plan.get(
        "planificacion", []
    )
    today = date.today()
    selected_days = set(range(7) if dias_estudio is None else dias_estudio)
    if not selected_days or any(day < 0 or day > 6 for day in selected_days):
        raise ValueError("Selecciona al menos un día válido para estudiar.")

    scheduled_dates: list[date] = []
    if sessions:
        if fecha_examen:
            candidate_dates = fechas_estudio_disponibles(
                fecha_examen, list(selected_days), today
            )
            if not candidate_dates:
                raise ValueError(
                    "No hay días seleccionados para estudiar antes del examen."
                )

            with _connection() as connection:
                connection.execute(
                    """
                    SELECT s.fecha_sesion, COUNT(*) AS total
                    FROM sesiones_estudio AS s
                    JOIN planes_estudio AS p ON p.id = s.plan_id
                    WHERE s.completada = 0 AND p.es_demo = 0 AND p.propietario_id = %s
                    GROUP BY s.fecha_sesion
                    """,
                    (usuario,),
                )
                session_load_rows = connection.fetchall()
                connection.execute(
                    """
                    SELECT fecha_examen
                    FROM planes_estudio
                    WHERE es_demo = 0 AND fecha_examen IS NOT NULL AND propietario_id = %s
                    """,
                    (usuario,),
                )
                exam_date_rows = connection.fetchall()

            session_load = {
                date.fromisoformat(row["fecha_sesion"]): int(row["total"])
                for row in session_load_rows
            }
            for row in exam_date_rows:
                other_exam_date = date.fromisoformat(row["fecha_examen"])
                session_load[other_exam_date] = (
                    session_load.get(other_exam_date, 0) + len(sessions) + 1
                )

            for index in range(len(sessions)):
                target_index = (
                    round(index * (len(candidate_dates) - 1) / (len(sessions) - 1))
                    if len(sessions) > 1
                    else 0
                )
                chosen_index = min(
                    range(len(candidate_dates)),
                    key=lambda candidate_index: (
                        abs(candidate_index - target_index)
                        + session_load.get(candidate_dates[candidate_index], 0),
                        candidate_index,
                    ),
                )
                chosen_date = candidate_dates[chosen_index]
                scheduled_dates.append(chosen_date)
                session_load[chosen_date] = session_load.get(chosen_date, 0) + 1
        else:
            current_date = today
            while len(scheduled_dates) < len(sessions):
                if current_date.weekday() in selected_days:
                    scheduled_dates.append(current_date)
                current_date += timedelta(days=1)

    if canonical_sessions:
        for session, scheduled_date in zip(sessions, scheduled_dates):
            session["dia_asignado"] = DAYS_OF_WEEK[scheduled_date.weekday()]

    with _connection() as connection:
        connection.execute(
            """
            INSERT INTO planes_estudio
                (asignatura, tipo_asignatura, horas_diarias, fecha_examen, plan_json, es_demo, propietario_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                asignatura.strip(),
                tipo_asignatura,
                horas_diarias,
                fecha_examen.isoformat() if fecha_examen else None,
                json.dumps(datos_plan, ensure_ascii=False),
                int(es_demo),
                usuario,
            ),
        )
        plan_id = int(connection.fetchone()["id"])
        for position, session in enumerate(sessions):
            _insert_session(
                connection,
                plan_id,
                position,
                session,
                scheduled_dates[position].isoformat(),
                datos_plan.get("color_tema", ""),
            )
    return plan_id


def obtener_examenes() -> list[dict[str, Any]]:
    with _connection() as connection:
        connection.execute(
            """
            SELECT p.id, p.asignatura, p.tipo_asignatura, p.creado_en,
                   p.fecha_examen, p.horas_diarias, p.plan_json, p.es_demo,
                   COUNT(DISTINCT i.id) AS tests_realizados,
                   COUNT(DISTINCT s.id) AS sesiones_totales,
                   COUNT(DISTINCT CASE WHEN s.completada = 1 THEN s.id END)
                       AS sesiones_realizadas,
                   MAX(i.nota) AS nota_maxima,
                   AVG(i.nota) AS nota_media
            FROM planes_estudio AS p
            LEFT JOIN sesiones_estudio AS s ON s.plan_id = p.id
            LEFT JOIN intentos_test AS i ON i.sesion_id = s.id
            WHERE p.propietario_id = %s
            GROUP BY p.id
            ORDER BY p.id DESC
            """,
            (_usuario_actual(),),
        )
        rows = connection.fetchall()
    return [dict(row) for row in rows]


def marcar_sesion_realizada(sesion_id: int) -> None:
    """Marca una sesión como realizada; la operación es idempotente."""
    with _connection() as connection:
        connection.execute(
            """UPDATE sesiones_estudio AS s SET completada = 1
               FROM planes_estudio AS p
               WHERE s.id = %s AND s.plan_id = p.id AND p.propietario_id = %s""",
            (sesion_id, _usuario_actual()),
        )
        if connection.rowcount == 0:
            raise ValueError(f"No se encontró la sesión con ID {sesion_id}.")


def obtener_intento_sesion(sesion_id: int) -> dict[str, Any] | None:
    """Devuelve el intento más reciente de una sesión, si existe."""
    with _connection() as connection:
        connection.execute(
            """
            SELECT i.* FROM intentos_test AS i
            JOIN sesiones_estudio AS s ON s.id = i.sesion_id
            JOIN planes_estudio AS p ON p.id = s.plan_id
            WHERE i.sesion_id = %s AND p.propietario_id = %s
            ORDER BY i.creado_en DESC, i.id DESC
            LIMIT 1
            """,
            (sesion_id, _usuario_actual()),
        )
        row = connection.fetchone()
    return dict(row) if row else None


def obtener_sesiones(plan_id: int | None = None) -> list[dict[str, Any]]:
    query = """
        SELECT s.*, p.asignatura, p.tipo_asignatura, p.fecha_examen,
               (SELECT COUNT(*) FROM intentos_test AS i WHERE i.sesion_id = s.id)
                   AS intentos_realizados
        FROM sesiones_estudio AS s
        JOIN planes_estudio AS p ON p.id = s.plan_id
        WHERE p.propietario_id = %s
    """
    parameters: tuple[Any, ...] = (_usuario_actual(),)
    if plan_id is not None:
        query += " AND s.plan_id = %s"
        parameters += (plan_id,)
    query += " ORDER BY s.fecha_sesion, s.posicion"
    with _connection() as connection:
        connection.execute(query, parameters)
        rows = connection.fetchall()
    return [dict(row) for row in rows]


def obtener_intentos(plan_id: int) -> list[dict[str, Any]]:
    with _connection() as connection:
        connection.execute(
            """
            SELECT i.*, s.bloque, s.titulo, s.test_json
            FROM intentos_test AS i
            JOIN sesiones_estudio AS s ON s.id = i.sesion_id
            JOIN planes_estudio AS p ON p.id = s.plan_id
            WHERE s.plan_id = %s AND p.propietario_id = %s
            ORDER BY i.creado_en DESC, i.id DESC
            """,
            (plan_id, _usuario_actual()),
        )
        rows = connection.fetchall()
    return [dict(row) for row in rows]


def guardar_intento(sesion_id: int, nota: float, feedback: dict[str, Any]) -> None:
    with _connection() as connection:
        connection.execute(
            """INSERT INTO intentos_test (sesion_id, nota, feedback_json)
               SELECT s.id, %s, %s FROM sesiones_estudio AS s
               JOIN planes_estudio AS p ON p.id = s.plan_id
               WHERE s.id = %s AND p.propietario_id = %s
               ON CONFLICT (sesion_id) DO NOTHING""",
            (nota, json.dumps(feedback, ensure_ascii=False), sesion_id, _usuario_actual()),
        )
        if connection.rowcount == 0:
            raise ValueError("No se pudo guardar el intento: sesión no disponible o ya corregida.")


def eliminar_examen(plan_id: int) -> None:
    with _connection() as connection:
        connection.execute(
            "DELETE FROM planes_estudio WHERE id = %s AND propietario_id = %s",
            (plan_id, _usuario_actual()),
        )
        if connection.rowcount == 0:
            raise ValueError(f"No se encontró el plan con ID {plan_id}.")


def contar_planes_demo() -> int:
    with _connection() as connection:
        connection.execute(
            "SELECT COUNT(*) AS total FROM planes_estudio WHERE es_demo = 1 AND propietario_id = %s",
            (_usuario_actual(),),
        )
        row = connection.fetchone()
    return int(row["total"])


def eliminar_planes_demo() -> int:
    with _connection() as connection:
        connection.execute(
            "DELETE FROM planes_estudio WHERE es_demo = 1 AND propietario_id = %s",
            (_usuario_actual(),),
        )
        deleted_count = connection.rowcount
    return deleted_count
