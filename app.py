from __future__ import annotations

import sqlite3
import streamlit as st
import hashlib
import re
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator
import pandas as pd


APP_DIR = Path(__file__).resolve().parent
DB_PATH = APP_DIR / "inventario_moda.db"
UPLOADS_DIR = APP_DIR / "uploads"
SCHEMA_VERSION = 3


def actualizar_estado_prenda(prenda_id: int, nuevo_estado: str):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "UPDATE prendas SET estado = ? WHERE id = ?", (nuevo_estado, prenda_id)
    )
    conn.commit()
    conn.close()


def mostrar_flujo_estados():
    st.subheader("👗 Flujo de Estado del Vestuario")

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    try:
        c.execute("SELECT id, nombre, talla, estado FROM prendas")
        prendas = c.fetchall()
    except sqlite3.OperationalError:
        prendas = []
    finally:
        conn.close()

    if not prendas:
        st.info("No hay prendas registradas todavía.")
        return

    OPCIONES = ["Disponible", "Alquilado", "En Arreglos", "No Disponible"]

    for prenda in prendas:
        prenda_id, nombre, talla, estado_actual = prenda
        estado_actual = estado_actual if estado_actual else "Disponible"

        col1, col2, col3 = st.columns([3, 2, 2])

        with col1:
            st.write(f"**{nombre}** (Talla: {talla})")

        with col2:
            if estado_actual == "Disponible":
                st.success(estado_actual)
            elif estado_actual == "Alquilado":
                st.warning(estado_actual)
            elif estado_actual == "En Tintorería":
                st.info(estado_actual)
            else:
                st.error(estado_actual)

        with col3:
            idx = (
                OPCIONES.index(estado_actual) if estado_actual in OPCIONES else 0
            )
            nuevo_estado = st.selectbox(
                "Estado",
                OPCIONES,
                index=idx,
                key=f"estado_btn_{prenda_id}",
                label_visibility="collapsed",
            )

            if nuevo_estado != estado_actual:
                actualizar_estado_prenda(prenda_id, nuevo_estado)
                st.rerun()

CATEGORIES = [
    "Vestido de novia",
    "Vestido de 15 años",
    "Traje de hombre",
    "Traje de niño",
    "Otro",
]
OCCASIONS = ["Sin indicar", "Bodas", "Quinceaños", "Grados", "Gala", "Otro"]
STATUSES = ["Disponible", "Alquilado", "En Arreglos", "No Disponible"]
NON_RENTAL_STATUSES = ["Disponible", "En Arreglos", "No Disponible"]
STATUS_BADGES = {
    "Disponible": "🟢 Disponible",
    "Alquilado": "🔴 Alquilado",
    "En Arreglos": "🟡 En Arreglos",
    "No Disponible": "⚫ No Disponible",
}
MAINTENANCE_TYPES = ["Tintorería", "Lavandería", "Costura", "Reparación"]
CURRENCY_RATES_COP = {"COP": 1, "USD": 3800, "EUR": 4000}
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

GARMENT_COLUMNS = {
    "id",
    "sku",
    "nombre",
    "categoria",
    "marca",
    "talla",
    "color",
    "tela",
    "costo_produccion_cop",
    "precio_base_cop",
    "estado",
    "nota_estado",
    "foto_path",
}
RENTAL_COLUMNS = {
    "id",
    "prenda_id",
    "cliente",
    "fecha_inicio",
    "fecha_fin",
    "monto_cobrado_cop",
    "divisa_origen",
    "monto_origen",
    "detalles_piezas",
}
MAINTENANCE_COLUMNS = {
    "id",
    "prenda_id",
    "tipo",
    "costo_cop",
    "fecha",
    "descripcion",
}


@contextmanager
def db_connection() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(DB_PATH, timeout=20)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def create_current_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS prendas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT NOT NULL UNIQUE COLLATE NOCASE,
            nombre TEXT NOT NULL,
            categoria TEXT NOT NULL,
            ocasion TEXT NOT NULL DEFAULT '',
            marca TEXT NOT NULL DEFAULT '',
            talla TEXT NOT NULL,
            color TEXT NOT NULL DEFAULT '',
            tela TEXT NOT NULL DEFAULT '',
            costo_produccion_cop INTEGER NOT NULL DEFAULT 0
                CHECK (costo_produccion_cop >= 0),
            precio_base_cop INTEGER NOT NULL DEFAULT 0
                CHECK (precio_base_cop >= 0),
            estado TEXT NOT NULL DEFAULT 'Disponible'
                CHECK (estado IN ('Disponible', 'Alquilado', 'En Arreglos', 'No Disponible')),
            nota_estado TEXT NOT NULL DEFAULT '',
            foto_path TEXT NOT NULL DEFAULT '',
            foto_url_legacy TEXT NOT NULL DEFAULT ''
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS alquileres (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prenda_id INTEGER NOT NULL,
            cliente TEXT NOT NULL,
            cedula TEXT NOT NULL DEFAULT '',
            telefono TEXT NOT NULL DEFAULT '',
            fecha_inicio TEXT NOT NULL,
            fecha_fin TEXT NOT NULL,
            monto_cobrado_cop INTEGER NOT NULL CHECK (monto_cobrado_cop >= 0),
            divisa_origen TEXT NOT NULL DEFAULT 'COP'
                CHECK (divisa_origen IN ('COP', 'USD', 'EUR')),
            monto_origen REAL NOT NULL DEFAULT 0 CHECK (monto_origen >= 0),
            detalles_piezas TEXT NOT NULL DEFAULT '',
            estado TEXT NOT NULL DEFAULT 'Devuelto'
                CHECK (estado IN ('Activo', 'Devuelto')),
            fecha_devolucion_real TEXT,
            FOREIGN KEY (prenda_id) REFERENCES prendas(id) ON DELETE RESTRICT,
            CHECK (fecha_fin >= fecha_inicio)
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS mantenimientos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prenda_id INTEGER NOT NULL,
            tipo TEXT NOT NULL
                CHECK (tipo IN ('Tintorería', 'Lavandería', 'Costura', 'Reparación')),
            costo_cop INTEGER NOT NULL CHECK (costo_cop >= 0),
            fecha TEXT NOT NULL,
            descripcion TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (prenda_id) REFERENCES prendas(id) ON DELETE RESTRICT
        )
        """
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_alquileres_prenda ON alquileres(prenda_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_mantenimientos_prenda ON mantenimientos(prenda_id)"
    )


def table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }


def table_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {
        row["name"]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }


def existing_rows(connection: sqlite3.Connection, table: str) -> list[dict]:
    if table not in table_names(connection):
        return []
    return [
        dict(row)
        for row in connection.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
    ]


def legacy_money_to_cop(amount: object, currency: str = "EUR") -> int:
    try:
        numeric = float(amount or 0)
    except (TypeError, ValueError):
        numeric = 0
    return int(round(numeric * CURRENCY_RATES_COP.get(currency, 1)))


def migrate_legacy_database(connection: sqlite3.Connection) -> None:
    """Rebuild the old euro-based schema while keeping IDs and all user records."""
    backup_path = DB_PATH.with_name("inventario_moda.pre_cop_migration.sqlite")
    if DB_PATH.exists() and not backup_path.exists():
        backup = sqlite3.connect(backup_path)
        try:
            connection.backup(backup)
        finally:
            backup.close()

    garments = existing_rows(connection, "prendas")
    rentals = existing_rows(connection, "alquileres")
    maintenance = existing_rows(connection, "mantenimientos")
    active_rental_ids: set[int] = set()
    rented_garment_ids = {
        int(garment["id"])
        for garment in garments
        if garment.get("id") is not None
        and garment.get("estado") == "Alquilado"
    }
    for garment_id in rented_garment_ids:
        candidates = [
            rental for rental in rentals
            if int(rental.get("prenda_id") or -1) == garment_id
        ]
        if candidates:
            latest = max(
                candidates,
                key=lambda rental: (
                    rental.get("fecha_inicio") or "",
                    int(rental.get("id") or 0),
                ),
            )
            if latest.get("id") is not None:
                active_rental_ids.add(int(latest["id"]))

    # SQLite cannot alter the old CHECK constraints. Rebuilding all three tables
    # in one transaction preserves the rows and restores the foreign keys.
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for table in ("alquileres", "mantenimientos", "prendas"):
            if table in table_names(connection):
                connection.execute(f"DROP TABLE {table}")
        create_current_schema(connection)

        for old in garments:
            old_status = str(old.get("estado") or "Disponible")
            status = {
                "En Lavandería": "En Arreglos",
                "Reparación": "En Arreglos",
            }.get(old_status, old_status)
            if status not in STATUSES:
                status = "No Disponible"
            old_price = old.get("precio_base_cop")
            if old_price is None:
                old_price = legacy_money_to_cop(old.get("precio_alquiler", 0), "EUR")
            connection.execute(
                """
                INSERT INTO prendas (
                    id, sku, nombre, categoria, ocasion, marca, talla, color, tela,
                    costo_produccion_cop, precio_base_cop, estado, nota_estado,
                    foto_path, foto_url_legacy
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    old.get("id"),
                    old.get("sku") or f"LEGACY-{old.get('id', '')}",
                    old.get("nombre") or "Prenda migrada",
                    old.get("categoria") or "Otro",
                    old.get("ocasion") or "",
                    old.get("marca") or "",
                    old.get("talla") or "Sin talla",
                    old.get("color") or "",
                    old.get("tela") or old.get("composicion") or "",
                    int(old.get("costo_produccion_cop") or 0),
                    int(old_price or 0),
                    status,
                    old.get("nota_estado") or "",
                    old.get("foto_path") or "",
                    old.get("foto_url_legacy") or old.get("foto_url") or "",
                ),
            )

        for old in rentals:
            old_currency = str(old.get("divisa_origen") or "EUR").upper()
            if old_currency not in CURRENCY_RATES_COP:
                old_currency = "EUR"
            amount_origin = old.get("monto_origen")
            if amount_origin is None:
                amount_origin = old.get("precio_cobrado", 0)
            amount_cop = old.get("monto_cobrado_cop")
            if amount_cop is None:
                amount_cop = legacy_money_to_cop(amount_origin, old_currency)
            connection.execute(
                """
                INSERT INTO alquileres (
                    id, prenda_id, cliente, cedula, telefono, fecha_inicio, fecha_fin,
                    monto_cobrado_cop, divisa_origen, monto_origen, detalles_piezas,
                    estado, fecha_devolucion_real
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    old.get("id"),
                    old.get("prenda_id"),
                    old.get("cliente") or "Cliente migrado",
                    old.get("cedula") or "",
                    old.get("telefono") or "",
                    old.get("fecha_inicio") or date.today().isoformat(),
                    old.get("fecha_fin") or date.today().isoformat(),
                    int(amount_cop or 0),
                    old_currency,
                    float(amount_origin or 0),
                    old.get("detalles_piezas") or "",
                    old.get("estado")
                    if old.get("estado") in {"Activo", "Devuelto"}
                    else ("Activo" if old.get("id") in active_rental_ids else "Devuelto"),
                    old.get("fecha_devolucion_real"),
                ),
            )

        for old in maintenance:
            old_currency = str(old.get("divisa_origen") or "EUR").upper()
            if old_currency not in CURRENCY_RATES_COP:
                old_currency = "EUR"
            amount_cop = old.get("costo_cop")
            if amount_cop is None:
                amount_cop = legacy_money_to_cop(old.get("costo", 0), old_currency)
            old_type = str(old.get("tipo") or "Reparación")
            if old_type not in MAINTENANCE_TYPES:
                old_type = "Reparación"
            connection.execute(
                """
                INSERT INTO mantenimientos (id, prenda_id, tipo, costo_cop, fecha, descripcion)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    old.get("id"),
                    old.get("prenda_id"),
                    old_type,
                    int(amount_cop or 0),
                    old.get("fecha") or date.today().isoformat(),
                    old.get("descripcion") or "",
                ),
            )

        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def ensure_schema_extensions(connection: sqlite3.Connection) -> None:
    additions = {
        "prendas": {
            "ocasion": "TEXT NOT NULL DEFAULT ''",
            "foto_url_legacy": "TEXT NOT NULL DEFAULT ''",
        },
        "alquileres": {
            "cedula": "TEXT NOT NULL DEFAULT ''",
            "telefono": "TEXT NOT NULL DEFAULT ''",
            "estado": "TEXT NOT NULL DEFAULT 'Devuelto' CHECK (estado IN ('Activo', 'Devuelto'))",
            "fecha_devolucion_real": "TEXT",
        },
    }
    missing = {
        table: {
            column: definition
            for column, definition in columns.items()
            if column not in table_columns(connection, table)
        }
        for table, columns in additions.items()
    }
    missing = {table: columns for table, columns in missing.items() if columns}
    if not missing:
        return

    backup_path = DB_PATH.with_name("inventario_moda.pre_usability_upgrade.sqlite")
    if DB_PATH.exists() and not backup_path.exists():
        backup = sqlite3.connect(backup_path)
        try:
            connection.backup(backup)
        finally:
            backup.close()

    rental_status_is_new = "estado" in missing.get("alquileres", {})
    for table, columns in missing.items():
        for column, definition in columns.items():
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    if rental_status_is_new:
        rented_garments = connection.execute(
            "SELECT id FROM prendas WHERE estado = 'Alquilado'"
        ).fetchall()
        for garment in rented_garments:
            latest = connection.execute(
                """
                SELECT id FROM alquileres
                WHERE prenda_id = ?
                ORDER BY fecha_inicio DESC, id DESC
                LIMIT 1
                """,
                (garment["id"],),
            ).fetchone()
            if latest:
                connection.execute(
                    """
                    UPDATE alquileres
                    SET estado = 'Activo', fecha_devolucion_real = NULL
                    WHERE id = ?
                    """,
                    (latest["id"],),
                )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_alquileres_prenda ON alquileres(prenda_id)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_mantenimientos_prenda ON mantenimientos(prenda_id)"
    )


def initialize_database() -> None:
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    with db_connection() as connection:
        tables = table_names(connection)
        if "prendas" not in tables:
            create_current_schema(connection)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return

        all_tables_exist = {"prendas", "alquileres", "mantenimientos"} <= tables
        current_schema = (
            all_tables_exist
            and GARMENT_COLUMNS <= table_columns(connection, "prendas")
            and RENTAL_COLUMNS <= table_columns(connection, "alquileres")
            and MAINTENANCE_COLUMNS <= table_columns(connection, "mantenimientos")
        )
        if not current_schema:
            migrate_legacy_database(connection)
        ensure_schema_extensions(connection)
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def fetch_all(query: str, parameters: tuple = ()) -> list[sqlite3.Row]:
    with db_connection() as connection:
        return connection.execute(query, parameters).fetchall()


def fetch_one(query: str, parameters: tuple = ()) -> sqlite3.Row | None:
    with db_connection() as connection:
        return connection.execute(query, parameters).fetchone()


def money_cop(value: int | float | None) -> str:
    amount = int(round(float(value or 0)))
    return f"${amount:,} COP".replace(",", ".")


def parse_cop_input(value: object) -> int | None:
    raw = str(value or "").strip()
    if not raw:
        return 0
    normalized = re.sub(r"(?i)COP", "", raw)
    normalized = (
        normalized.replace("$", "")
        .replace(".", "")
        .replace(",", "")
        .replace(" ", "")
    )
    return int(normalized) if normalized.isdigit() else None


def format_cop_input(value: int | float) -> str:
    return money_cop(value)


def money_origin(value: int | float, currency: str) -> str:
    if currency == "COP":
        return money_cop(value)
    formatted = f"{float(value or 0):,.2f}"
    formatted = formatted.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{currency} {formatted}"


def normalize_cop_widget(key: str) -> None:
    amount = parse_cop_input(st.session_state.get(key, ""))
    if amount is not None:
        st.session_state[key] = format_cop_input(amount)


def cop_input(label: str, key: str, default: int = 0, help_text: str | None = None) -> int | None:
    if key not in st.session_state:
        st.session_state[key] = format_cop_input(default)
    st.text_input(
        label,
        key=key,
        on_change=normalize_cop_widget,
        args=(key,),
        placeholder="$200.000 COP",
        help=help_text or "Escribe el valor en pesos; se agrupa automáticamente por miles.",
    )
    amount = parse_cop_input(st.session_state.get(key, ""))
    if amount is None:
        st.error("Escribe solo cifras y separadores de miles.")
    else:
        st.caption(f"Valor: {money_cop(amount)}")
    return amount


def garment_label(row: sqlite3.Row | dict) -> str:
    return f"{row['sku']} · {row['nombre']} · {row['talla']}"


def active_rental_for_garment(garment_id: int) -> sqlite3.Row | None:
    return fetch_one(
        """
        SELECT * FROM alquileres
        WHERE prenda_id = ? AND estado = 'Activo'
        ORDER BY fecha_inicio DESC, id DESC
        LIMIT 1
        """,
        (garment_id,),
    )


def change_garment_status(
    garment_id: int,
    target_status: str,
    close_active_rental: bool = False,
) -> None:
    if target_status not in STATUSES:
        raise ValueError("Estado no válido.")
    if target_status == "Alquilado":
        raise ValueError("Registra un alquiler para marcar una prenda como alquilada.")
    with db_connection() as connection:
        connection.execute(
            "UPDATE prendas SET estado = ? WHERE id = ?",
            (target_status, garment_id),
        )
        if close_active_rental:
            connection.execute(
                """
                UPDATE alquileres
                SET estado = 'Devuelto', fecha_devolucion_real = ?
                WHERE prenda_id = ? AND estado = 'Activo'
                """,
                (date.today().isoformat(), garment_id),
            )


def record_rental_return(rental_id: int, target_status: str) -> None:
    if target_status not in {"Disponible", "En Arreglos"}:
        raise ValueError("La devolución debe dejar la prenda disponible o en arreglos.")
    with db_connection() as connection:
        rental = connection.execute(
            "SELECT prenda_id FROM alquileres WHERE id = ? AND estado = 'Activo'",
            (rental_id,),
        ).fetchone()
        if not rental:
            raise ValueError("Este alquiler ya no está activo.")
        connection.execute(
            """
            UPDATE alquileres
            SET estado = 'Devuelto', fecha_devolucion_real = ?
            WHERE id = ? AND estado = 'Activo'
            """,
            (date.today().isoformat(), rental_id),
        )
        connection.execute(
            "UPDATE prendas SET estado = ? WHERE id = ?",
            (target_status, rental["prenda_id"]),
        )


def rental_history(garment_id: int) -> list[dict]:
    rentals = fetch_all(
        """
        SELECT cliente, cedula, telefono, fecha_inicio, fecha_fin,
               fecha_devolucion_real, monto_cobrado_cop, detalles_piezas, estado
        FROM alquileres
        WHERE prenda_id = ?
        """,
        (garment_id,),
    )
    maintenance = fetch_all(
        """
        SELECT tipo, costo_cop, fecha, descripcion
        FROM mantenimientos
        WHERE prenda_id = ?
        """,
        (garment_id,),
    )
    events = []
    for row in rentals:
        events.append(
            {
                "fecha": row["fecha_inicio"],
                "evento": "Alquiler",
                "cliente": " · ".join(
                    value for value in (row["cliente"], row["cedula"], row["telefono"]) if value
                ),
                "detalle": (
                    f"Salida {row['fecha_inicio']} · Devolución prevista {row['fecha_fin']} · "
                    f"{row['estado']}"
                    f"{' · Recibida ' + row['fecha_devolucion_real'] if row['fecha_devolucion_real'] else ''} · "
                    f"{row['detalles_piezas'] or 'Sin piezas adicionales'}"
                ),
                "monto": money_cop(row["monto_cobrado_cop"]),
            }
        )
    for row in maintenance:
        events.append(
            {
                "fecha": row["fecha"],
                "evento": f"Mantenimiento · {row['tipo']}",
                "cliente": "",
                "detalle": row["descripcion"] or "Sin descripción",
                "monto": money_cop(row["costo_cop"]),
            }
        )
    return sorted(events, key=lambda event: event["fecha"], reverse=True)


def safe_sku_filename(sku: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", sku.strip()).strip(".-")
    if not clean:
        clean = "prenda"
    if clean != sku.strip():
        suffix = hashlib.sha1(sku.encode("utf-8")).hexdigest()[:8]
        clean = f"{clean}-{suffix}"
    return clean


def save_uploaded_photo(sku: str, uploaded_file) -> str:
    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("La foto debe ser JPG, PNG o WEBP.")
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    relative_path = Path("uploads") / f"{safe_sku_filename(sku)}{suffix}"
    target = APP_DIR / relative_path
    target.write_bytes(uploaded_file.getvalue())
    return relative_path.as_posix()


def resolve_local_photo(relative_path: str) -> Path | None:
    if not relative_path:
        return None
    uploads_root = UPLOADS_DIR.resolve()
    candidate = (APP_DIR / relative_path).resolve()
    if candidate == uploads_root or uploads_root not in candidate.parents:
        return None
    return candidate if candidate.is_file() else None


def delete_unused_photo(relative_path: str) -> None:
    photo = resolve_local_photo(relative_path)
    if photo:
        try:
            photo.unlink(missing_ok=True)
        except OSError:
            pass

@st.dialog("📄 Ficha Técnica y Rendimiento Completo", width="large")
def ver_ficha_completa_dialog(garment, garment_id, precio_base, total_recaudado, rental_count, arreglos_count, gasto_mantenimiento=0.0):
    nombre_prenda = garment["nombre"] if "nombre" in garment.keys() and garment["nombre"] else f"Prenda {garment_id}"
    st.title(f"👗 {nombre_prenda}")
    st.caption(f"ID único de registro: `{garment_id}`")
    
    st.markdown("---")
    
    # Fila 1: Indicadores Financieros y Rentabilidad
    st.subheader("📊 Indicadores Financieros")
    f1_col1, f1_col2, f1_col3 = st.columns(3)
    with f1_col1:
        st.metric("💰 Precio Base", money_cop(precio_base))
    with f1_col2:
        st.metric("📈 Recaudación Total", money_cop(total_recaudado))
    with f1_col3:
        ganancia_neta = total_recaudado - gasto_mantenimiento
        st.metric("💵 Rentabilidad Neta", money_cop(ganancia_neta))

    st.markdown("---")

    # Fila 2: Operativa y Mantenimiento
    st.subheader("🛠️ Operativa de Prenda")
    f2_col1, f2_col2 = st.columns(2)
    with f2_col1:
        st.metric("🔄 Alquileres Realizados", f"{rental_count} veces")
    with f2_col2:
        st.metric(
            "🛠️ Arreglos / Mantenimiento", 
            f"{arreglos_count} veces", 
            delta=f"-{money_cop(gasto_mantenimiento)} en taller" if gasto_mantenimiento > 0 else "Sin costes", 
            delta_color="inverse"
        )

    st.markdown("---")
    
    # Fila 3: Ficha técnica y estado físico en tarjetas independientes
    col_d1, col_d2 = st.columns(2)
    with col_d1:
        with st.container(border=True):
            st.markdown("#### 📐 Ficha Técnica")
            st.write(f"**Talla:** {garment['talla'] if 'talla' in garment.keys() and garment['talla'] else 'N/A'}")
            st.write(f"**Categoría:** {garment['categoria'] if 'categoria' in garment.keys() and garment['categoria'] else 'N/A'}")
            if "color" in garment.keys():
                st.write(f"**Color / Estilo:** {garment['color'] if garment['color'] else 'N/A'}")
    
    with col_d2:
        with st.container(border=True):
            st.markdown("#### 📝 Estado Físico y Notas")
            st.write(f"**Observaciones:** {garment['nota_estado'] if 'nota_estado' in garment.keys() and garment['nota_estado'] else 'Sin observaciones registradas.'}")
            if "fecha_registro" in garment.keys():
                st.write(f"**Fecha de Alta:** {garment['fecha_registro']}")

def render_catalog() -> None:
    st.subheader("Catálogo visual")
    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre COLLATE NOCASE")
    if not garments:
        st.info("Aún no hay prendas. Registra la primera en «➕ Registrar Prenda».")
        return

    flash = st.session_state.pop("catalog_status_flash", None)
    if flash:
        st.success(flash)

    category_col, size_col, status_col, occasion_col = st.columns(4)
    categories = sorted({row["categoria"] for row in garments})
    sizes = sorted({row["talla"] for row in garments})
    occasions = sorted({row["ocasion"] or "Sin indicar" for row in garments})
    selected_category = category_col.selectbox(
        "Filtrar por categoría", ["Todas"] + categories, key="catalog_category"
    )
    selected_size = size_col.selectbox(
        "Filtrar por talla", ["Todas"] + sizes, key="catalog_size"
    )
    selected_status = status_col.selectbox(
        "Filtrar por estado", ["Todos"] + STATUSES, key="catalog_status"
    )
    selected_occasion = occasion_col.selectbox(
        "Filtrar por ocasión", ["Todas"] + occasions, key="catalog_occasion"
    )
    filtered = [
        row
        for row in garments
        if (selected_category == "Todas" or row["categoria"] == selected_category)
        and (selected_size == "Todas" or row["talla"] == selected_size)
        and (selected_status == "Todos" or row["estado"] == selected_status)
        and (
            selected_occasion == "Todas"
            or (row["ocasion"] or "Sin indicar") == selected_occasion
        )
    ]
    st.caption(f"{len(filtered)} de {len(garments)} prendas")
    if not filtered:
        st.info("No hay prendas para esos filtros.")
        return

    for start in range(0, len(filtered), 3):
        columns = st.columns(3)
        for column, garment in zip(columns, filtered[start : start + 3]):
            with column:
                with st.container(border=True):
                    photo = resolve_local_photo(garment["foto_path"])
                    if photo:
                        st.image(str(photo), width="stretch")
                    elif garment["foto_url_legacy"]:
                        st.info(
                            "Esta prenda conserva una referencia de foto anterior. "
                            "Sube una imagen local desde «Registrar Prenda»."
                        )
                    else:
                        st.info("Sin foto local todavía.")
                    st.markdown(f"### {garment['nombre']}")
                    st.caption(f"{garment['sku']} · {garment['categoria']}")
                    st.markdown(f"**{STATUS_BADGES.get(garment['estado'], '⚫ No Disponible')}**")
                    st.write(
                        f"**Marca:** {garment['marca'] or 'No indicada'}  \n"
                        f"**Ocasión / colección:** {garment['ocasion'] or 'Sin indicar'}  \n"
                        f"**Talla:** {garment['talla']}  \n"
                        f"**Color:** {garment['color'] or 'No indicado'}  \n"
                        f"**Tela:** {garment['tela'] or 'No indicada'}"
                    )
                    st.write(f"**Precio base:** {money_cop(garment['precio_base_cop'])}")
                    st.write(
                        f"**Nota física:** {garment['nota_estado'] or 'Sin observaciones'}"
                    )

                    if garment["estado"] == "Alquilado":
                        rental = active_rental_for_garment(garment["id"])
                        with st.expander("Ficha del cliente del alquiler actual"):
                            if rental:
                                st.write(
                                    f"**Nombre:** {rental['cliente']}  \n"
                                    f"**Cédula:** {rental['cedula'] or 'No indicada'}  \n"
                                    f"**Teléfono:** {rental['telefono'] or 'No indicado'}  \n"
                                    f"**Salida:** {rental['fecha_inicio']}  \n"
                                    f"**Devolución:** {rental['fecha_fin']}  \n"
                                    f"**Precio cobrado:** {money_cop(rental['monto_cobrado_cop'])}  \n"
                                    f"**Piezas incluidas:** {rental['detalles_piezas'] or 'Ninguna indicada'}"
                                )
                            else:
                                st.info("No hay un alquiler activo asociado a esta prenda.")

                    with st.expander("Historial de la prenda · Vida de la prenda"):
                            garment_id = garment["id"]

                            # 1. Obtención del precio base
                            precio_base = (
                                garment["precio_base_cop"]
                                if "precio_base_cop" in garment.keys() and garment["precio_base_cop"]
                                else 0.0
                            )

                            # 2. Recaudación total y recuento de alquileres
                            rental_count = fetch_one(
                                "SELECT COUNT(*) AS total FROM alquileres WHERE prenda_id = ?",
                                (garment_id,),
                            )["total"]

                            res_recaudado = fetch_one(
                                "SELECT COALESCE(SUM(monto_cobrado_cop), 0) FROM alquileres WHERE CAST(prenda_id AS TEXT) = CAST(? AS TEXT)",
                                (garment_id,),
                            )
                            total_recaudado = (
                                res_recaudado[0] if res_recaudado and res_recaudado[0] is not None 
                                else 0.0
                            )

                            # 3. Arreglos y Gasto real desde la tabla 'mantenimientos'
                            arreglos_count = 0
                            gasto_mantenimiento = 0.0
                            try:
                                res_maint = fetch_one(
                                    "SELECT COUNT(*), COALESCE(SUM(costo_cop), 0) FROM mantenimientos WHERE prenda_id = ?",
                                    (garment_id,),
                                )
                                if res_maint:
                                    arreglos_count = res_maint[0] if res_maint[0] is not None else 0
                                    gasto_mantenimiento = float(res_maint[1]) if res_maint[1] is not None else 0.0
                            except Exception:
                                arreglos_count = 0
                                gasto_mantenimiento = 0.0

                            # 4. Botón Ficha Completa
                            if st.button("🔍 Ver Ficha Completa (Pantalla Ampliada)", key=f"btn_modal_{garment_id}", use_container_width=True):
                                ver_ficha_completa_dialog(garment, garment_id, precio_base, total_recaudado, rental_count, arreglos_count, gasto_mantenimiento)

                        

            
                                

                            st.markdown("---")

                            events = rental_history(garment_id)
                            if events:
                                df_events = pd.DataFrame(events)

                                busqueda_cliente = st.text_input(
                                    "🔍 Buscar cliente en el historial:",
                                    placeholder="Escribe el nombre del cliente...",
                                    key=f"search_hist_{garment_id}",
                                )

                                if busqueda_cliente and "cliente" in df_events.columns:
                                    df_events = df_events[
                                        df_events["cliente"]
                                        .astype(str)
                                        .str.contains(busqueda_cliente, case=False, na=False)
                                    ]

                                st.dataframe(
                                    df_events,
                                    use_container_width=True,
                                    hide_index=True,
                                )
                            else:
                                st.caption("Todavía no hay alquileres ni mantenimientos.")
                    status_key = f"catalog_status_{garment['id']}"
                    last_status_key = f"catalog_saved_status_{garment['id']}"
                    confirm_key = f"catalog_return_confirm_{garment['id']}"
                    if last_status_key not in st.session_state:
                        st.session_state[last_status_key] = garment["estado"]
                        st.session_state[status_key] = garment["estado"]
                    elif st.session_state[last_status_key] != garment["estado"]:
                        st.session_state[status_key] = garment["estado"]
                        st.session_state.pop(confirm_key, None)
                        st.session_state[last_status_key] = garment["estado"]
                    target_status = st.selectbox(
                        "Cambio rápido de estado",
                        STATUSES,
                        key=status_key,
                    )
                    leaving_rented_state = (
                        garment["estado"] == "Alquilado"
                        and target_status != "Alquilado"
                    )
                    confirmed_return = False
                    if leaving_rented_state:
                        confirmed_return = st.checkbox(
                            "Confirmo que la prenda ya fue devuelta",
                            key=confirm_key,
                        )
                    elif target_status == "Alquilado" and garment["estado"] != "Alquilado":
                        st.caption("Para alquilarla, registra cliente y fechas en «Nuevo Alquiler».")
                    if st.button(
                        "Aplicar estado",
                        key=f"apply_status_{garment['id']}",
                        disabled=target_status == "Alquilado" and garment["estado"] != "Alquilado",
                    ):
                        if target_status == garment["estado"]:
                            st.info("La prenda ya tiene ese estado.")
                        elif leaving_rented_state and not confirmed_return:
                            st.error("Confirma primero que recibiste la prenda.")
                        else:
                            try:
                                change_garment_status(
                                    garment["id"],
                                    target_status,
                                    close_active_rental=leaving_rented_state,
                                )
                                st.session_state["catalog_status_flash"] = (
                                    f"Estado actualizado a «{target_status}»."
                                )
                                st.rerun()
                            except ValueError as error:
                                st.error(str(error))


def render_garment_registration() -> None:
    st.subheader("Registrar prenda")
    new_garment_keys = [
        "new_production_cost_cop",
        "new_base_price_cop",
        "new_garment_sku",
        "new_garment_name",
        "new_garment_category",
        "new_garment_occasion",
        "new_garment_brand",
        "new_garment_size",
        "new_garment_color",
        "new_garment_fabric",
        "new_garment_status",
        "new_garment_note",
        "new_garment_photo",
    ]
    if st.session_state.pop("reset_new_garment_form", False):
        for key in new_garment_keys:
            st.session_state.pop(key, None)
    price_col_1, price_col_2 = st.columns(2)
    with price_col_1:
        production_cost = cop_input(
            "Costo de adquisición o producción (COP)",
            "new_production_cost_cop",
        )
    with price_col_2:
        base_price = cop_input(
            "Precio base de alquiler (COP)",
            "new_base_price_cop",
        )

    first, second = st.columns(2)
    sku = first.text_input("SKU *", placeholder="Ej.: NOV-001", key="new_garment_sku")
    name = second.text_input("Nombre *", key="new_garment_name")
    category = first.selectbox("Categoría", CATEGORIES, key="new_garment_category")
    occasion = second.selectbox("Ocasión / colección", OCCASIONS, key="new_garment_occasion")
    brand = second.text_input("Marca", key="new_garment_brand")
    size = first.text_input("Talla *", key="new_garment_size")
    color = second.text_input("Color", key="new_garment_color")
    fabric = first.text_input("Tela / composición", key="new_garment_fabric")
    status = second.selectbox("Estado inicial", NON_RENTAL_STATUSES, key="new_garment_status")
    second.caption("El estado «Alquilado» se asigna al registrar un alquiler.")
    condition_note = st.text_area("Nota técnica / estado físico", key="new_garment_note")
    uploaded_photo = st.file_uploader(
        "Foto desde galería o cámara",
        type=["jpg", "jpeg", "png", "webp"],
        help="En móviles, el selector del dispositivo puede ofrecer la cámara.",
        key="new_garment_photo",
    )
    submitted = st.button("Guardar prenda", type="primary", key="save_new_garment")

    if submitted:
        if not sku.strip() or not name.strip() or not size.strip():
            st.error("Completa el SKU, el nombre y la talla.")
            return
        if production_cost is None or base_price is None:
            st.error("Revisa los campos de dinero: deben contener solo cifras.")
            return
        duplicate = fetch_one("SELECT id FROM prendas WHERE sku = ? COLLATE NOCASE", (sku.strip(),))
        if duplicate:
            st.error("Ese SKU ya existe. Usa la opción de edición para sustituir la foto.")
            return
        photo_path = ""
        try:
            if uploaded_photo is not None:
                photo_path = save_uploaded_photo(sku, uploaded_photo)
            with db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO prendas (
                        sku, nombre, categoria, ocasion, marca, talla, color, tela,
                        costo_produccion_cop, precio_base_cop, estado,
                        nota_estado, foto_path, foto_url_legacy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                    """,
                    (
                        sku.strip(),
                        name.strip(),
                        category,
                        "" if occasion == "Sin indicar" else occasion,
                        brand.strip(),
                        size.strip(),
                        color.strip(),
                        fabric.strip(),
                        int(production_cost),
                        int(base_price),
                        status,
                        condition_note.strip(),
                        photo_path,
                    ),
                )
            st.success("Prenda guardada.")
            st.session_state["reset_new_garment_form"] = True
            st.rerun()
        except sqlite3.IntegrityError:
            delete_unused_photo(photo_path)
            st.error("No se pudo guardar: el SKU ya está registrado.")
        except (OSError, ValueError) as error:
            delete_unused_photo(photo_path)
            st.error(f"No se pudo guardar la foto: {error}")

    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre COLLATE NOCASE")
    if not garments:
        return
    st.divider()
    st.markdown("#### Editar ficha o sustituir foto")
    labels = {garment_label(row): row for row in garments}
    selected_label = st.selectbox("Prenda", list(labels), key="edit_garment_choice")
    selected = labels[selected_label]
    edit_price_col_1, edit_price_col_2 = st.columns(2)
    with edit_price_col_1:
        edit_production_cost = cop_input(
            "Costo de adquisición o producción (COP)",
            f"edit_production_cost_{selected['id']}",
            int(selected["costo_produccion_cop"]),
        )
    with edit_price_col_2:
        edit_base_price = cop_input(
            "Precio base de alquiler (COP)",
            f"edit_base_price_{selected['id']}",
            int(selected["precio_base_cop"]),
        )
    garment_id = selected["id"]
    left, right = st.columns(2)
    st.text_input("SKU", value=selected["sku"], disabled=True, key=f"edit_sku_{garment_id}")
    edit_name = left.text_input(
        "Nombre", value=selected["nombre"], key=f"edit_name_{garment_id}"
    )
    category_index = CATEGORIES.index(selected["categoria"]) if selected["categoria"] in CATEGORIES else 0
    edit_category = right.selectbox(
        "Categoría", CATEGORIES, index=category_index, key=f"edit_category_{garment_id}"
    )
    current_occasion = selected["ocasion"] or "Sin indicar"
    occasion_index = OCCASIONS.index(current_occasion) if current_occasion in OCCASIONS else 0
    edit_occasion = right.selectbox(
        "Ocasión / colección",
        OCCASIONS,
        index=occasion_index,
        key=f"edit_occasion_{garment_id}",
    )
    edit_brand = left.text_input(
        "Marca", value=selected["marca"], key=f"edit_brand_{garment_id}"
    )
    edit_size = right.text_input(
        "Talla", value=selected["talla"], key=f"edit_size_{garment_id}"
    )
    edit_color = left.text_input(
        "Color", value=selected["color"], key=f"edit_color_{garment_id}"
    )
    edit_fabric = right.text_input(
        "Tela / composición", value=selected["tela"], key=f"edit_fabric_{garment_id}"
    )
    edit_note = st.text_area(
        "Nota técnica / estado físico",
        value=selected["nota_estado"],
        key=f"edit_note_{garment_id}",
    )
    replacement_photo = st.file_uploader(
        "Sustituir foto local",
        type=["jpg", "jpeg", "png", "webp"],
        key=f"replace_photo_{garment_id}",
    )
    save_changes = st.button(
        "Guardar cambios",
        type="primary",
        key=f"save_edit_garment_{garment_id}",
    )

    if save_changes:
        if not edit_name.strip() or not edit_size.strip():
            st.error("El nombre y la talla son obligatorios.")
            return
        if edit_production_cost is None or edit_base_price is None:
            st.error("Revisa los campos de dinero: deben contener solo cifras.")
            return
        previous_photo = selected["foto_path"]
        new_photo = previous_photo
        try:
            if replacement_photo is not None:
                new_photo = save_uploaded_photo(selected["sku"], replacement_photo)
            with db_connection() as connection:
                connection.execute(
                    """
                    UPDATE prendas
                    SET nombre = ?, categoria = ?, ocasion = ?, marca = ?, talla = ?, color = ?,
                        tela = ?, costo_produccion_cop = ?, precio_base_cop = ?,
                        nota_estado = ?, foto_path = ?,
                        foto_url_legacy = CASE WHEN ? = '' THEN foto_url_legacy ELSE '' END
                    WHERE id = ?
                    """,
                    (
                        edit_name.strip(),
                        edit_category,
                        "" if edit_occasion == "Sin indicar" else edit_occasion,
                        edit_brand.strip(),
                        edit_size.strip(),
                        edit_color.strip(),
                        edit_fabric.strip(),
                        int(edit_production_cost),
                        int(edit_base_price),
                        edit_note.strip(),
                        new_photo,
                        new_photo if replacement_photo is not None else "",
                        selected["id"],
                    ),
                )
            if previous_photo and previous_photo != new_photo:
                delete_unused_photo(previous_photo)
            st.success("Cambios guardados.")
            st.rerun()
        except (sqlite3.IntegrityError, OSError, ValueError) as error:
            if replacement_photo is not None and new_photo != previous_photo:
                delete_unused_photo(new_photo)
            st.error(f"No se pudieron guardar los cambios: {error}")


def render_rental_registration() -> None:
    st.subheader("Nuevo alquiler")
    if st.session_state.pop("reset_new_rental_form", False):
        for key in (
            "rental_currency",
            "rental_origin_amount_cop",
            "rental_origin_amount_foreign",
            "rental_garment",
            "rental_customer",
            "rental_customer_id",
            "rental_customer_phone",
            "rental_start_date",
            "rental_end_date",
            "rental_details",
        ):
            st.session_state.pop(key, None)
    available = fetch_all(
        "SELECT * FROM prendas WHERE estado = 'Disponible' ORDER BY nombre COLLATE NOCASE"
    )
    if available:
        currency_col, amount_col = st.columns(2)
        currency = currency_col.selectbox(
            "Divisa de cobro",
            list(CURRENCY_RATES_COP),
            key="rental_currency",
        )
        if currency == "COP":
            with amount_col:
                origin_amount = cop_input(
                    "Monto cobrado (COP)",
                    "rental_origin_amount_cop",
                )
        else:
            origin_amount = amount_col.number_input(
                f"Monto cobrado ({currency})",
                min_value=0.0,
                step=10.0,
                key="rental_origin_amount_foreign",
            )
        rate = CURRENCY_RATES_COP[currency]
        amount_cop = int(round((origin_amount or 0) * rate))
        st.metric("Equivalente a registrar", money_cop(amount_cop))
        st.caption("Tasas de referencia: 1 USD = COP 4.000 · 1 EUR = COP 4.300.")

        options = {garment_label(row): row for row in available}
        selected_label = st.selectbox(
            "Prenda", list(options), key="rental_garment"
        )
        customer = st.text_input("Cliente *", key="rental_customer")
        customer_id = st.text_input("Cédula *", key="rental_customer_id")
        customer_phone = st.text_input("Teléfono *", key="rental_customer_phone")
        first, second = st.columns(2)
        start_date = first.date_input(
            "Fecha de salida / entrega",
            value=date.today(),
            key="rental_start_date",
        )
        end_date = second.date_input(
            "Fecha prevista de devolución",
            value=date.today(),
            key="rental_end_date",
        )
        details = st.text_area(
            "Piezas o accesorios incluidos",
            key="rental_details",
        )
        submitted = st.button(
            "Confirmar alquiler",
            type="primary",
            key="save_new_rental",
        )

        if submitted:
            if not customer.strip() or not customer_id.strip() or not customer_phone.strip():
                st.error("Completa el nombre, la cédula y el teléfono del cliente.")
            elif origin_amount is None:
                st.error("Revisa el monto: escribe una cantidad válida en COP.")
            elif end_date < start_date:
                st.error("La fecha de devolución no puede ser anterior a la fecha de entrega.")
            else:
                garment = options[selected_label]
                overlap = fetch_one(
                    """
                    SELECT id FROM alquileres
                    WHERE prenda_id = ? AND estado = 'Activo'
                      AND fecha_inicio <= ? AND fecha_fin >= ?
                    LIMIT 1
                    """,
                    (garment["id"], end_date.isoformat(), start_date.isoformat()),
                )
                if overlap:
                    st.error("La prenda ya tiene un alquiler que coincide con esas fechas.")
                else:
                    try:
                        with db_connection() as connection:
                            connection.execute(
                                """
                                INSERT INTO alquileres (
                                    prenda_id, cliente, cedula, telefono,
                                    fecha_inicio, fecha_fin, monto_cobrado_cop,
                                    divisa_origen, monto_origen, detalles_piezas,
                                    estado, fecha_devolucion_real
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Activo', NULL)
                                """,
                                (
                                    garment["id"],
                                    customer.strip(),
                                    customer_id.strip(),
                                    customer_phone.strip(),
                                    start_date.isoformat(),
                                    end_date.isoformat(),
                                    amount_cop,
                                    currency,
                                    float(origin_amount),
                                    details.strip(),
                                ),
                            )
                            connection.execute(
                                "UPDATE prendas SET estado = 'Alquilado' WHERE id = ?",
                                (garment["id"],),
                            )
                        st.session_state["reset_new_rental_form"] = True
                        st.session_state["rental_flash"] = (
                            "Alquiler registrado y prenda marcada como «Alquilado»."
                        )
                        st.rerun()
                    except sqlite3.IntegrityError as error:
                        st.error(f"No se pudo registrar el alquiler: {error}")
    else:
        st.info("No hay prendas disponibles para alquilar.")

    rental_flash = st.session_state.pop("rental_flash", None)
    if rental_flash:
        st.success(rental_flash)

    rentals = fetch_all(
        """
        SELECT a.id, p.sku, p.nombre AS prenda, a.cliente, a.fecha_inicio,
               a.cedula, a.telefono, a.fecha_fin, a.divisa_origen, a.monto_origen,
               a.monto_cobrado_cop, a.detalles_piezas, a.estado,
               a.fecha_devolucion_real
        FROM alquileres a
        JOIN prendas p ON p.id = a.prenda_id
        ORDER BY a.fecha_inicio DESC, a.id DESC
        """
    )
    st.markdown("#### Historial de alquileres")
    if rentals:
        data = [
            {
                "SKU": row["sku"],
                "Prenda": row["prenda"],
                "Cliente": row["cliente"],
                "Cédula": row["cedula"],
                "Teléfono": row["telefono"],
                "Entrega": row["fecha_inicio"],
                "Devolución prevista": row["fecha_fin"],
                "Estado": row["estado"],
                "Monto origen": money_origin(row["monto_origen"], row["divisa_origen"]),
                "Cobrado (COP)": money_cop(row["monto_cobrado_cop"]),
                "Piezas incluidas": row["detalles_piezas"],
            }
            for row in rentals
        ]
        st.dataframe(pd.DataFrame(data), width="stretch", hide_index=True)
    else:
        st.info("Aún no hay alquileres registrados.")


def render_maintenance() -> None:
    st.subheader("Arreglos y estado")
    flash = st.session_state.pop("maintenance_flash", None)
    if flash:
        st.success(flash)
    garments = fetch_all(
        "SELECT * FROM prendas WHERE estado != 'Alquilado' ORDER BY nombre COLLATE NOCASE"
    )
    if not garments:
        st.info("No hay prendas disponibles para registrar arreglos.")
        return
    options = {garment_label(row): row for row in garments}
    selected_label = st.selectbox("Prenda", list(options), key="maintenance_garment")
    garment = options[selected_label]
    garment_id = garment["id"]
    cost_key = f"maintenance_cost_{garment['id']}"
    maintenance_widget_keys = [
        cost_key,
        f"maintenance_type_{garment_id}",
        f"maintenance_date_{garment_id}",
        f"maintenance_description_{garment_id}",
        f"maintenance_note_{garment_id}",
        f"maintenance_target_status_{garment_id}",
    ]
    if st.session_state.pop(f"reset_maintenance_{garment_id}", False):
        for key in maintenance_widget_keys:
            st.session_state.pop(key, None)
    cost = cop_input("Costo del mantenimiento (COP)", cost_key)
    maintenance_type = st.selectbox(
        "Tipo de gasto",
        MAINTENANCE_TYPES,
        key=f"maintenance_type_{garment_id}",
    )
    maintenance_date = st.date_input(
        "Fecha",
        value=date.today(),
        key=f"maintenance_date_{garment_id}",
    )
    description = st.text_area(
        "Descripción del arreglo o servicio",
        key=f"maintenance_description_{garment_id}",
    )
    note = st.text_area(
        "Observaciones físicas actuales",
        key=f"maintenance_note_{garment_id}",
    )
    target_status = st.selectbox(
        "Estado después del trabajo",
        NON_RENTAL_STATUSES,
        key=f"maintenance_target_status_{garment_id}",
    )
    submitted = st.button(
        "Guardar gasto y estado",
        type="primary",
        key=f"save_maintenance_{garment_id}",
    )

    if submitted:
        if cost is None:
            st.error("Revisa el costo: escribe una cantidad válida en COP.")
            return
        try:
            with db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO mantenimientos (prenda_id, tipo, costo_cop, fecha, descripcion)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        garment["id"],
                        maintenance_type,
                        int(cost),
                        maintenance_date.isoformat(),
                        description.strip(),
                    ),
                )
                connection.execute(
                    """
                    UPDATE prendas
                    SET estado = ?,
                        nota_estado = CASE WHEN ? = '' THEN nota_estado ELSE ? END
                    WHERE id = ?
                    """,
                    (target_status, note.strip(), note.strip(), garment["id"]),
                )
            st.session_state[f"reset_maintenance_{garment_id}"] = True
            st.session_state["maintenance_flash"] = "Gasto registrado y estado actualizado."
            st.rerun()
        except sqlite3.IntegrityError as error:
            st.error(f"No se pudo guardar el mantenimiento: {error}")

    history = fetch_all(
        """
        SELECT m.fecha, p.sku, p.nombre AS prenda, m.tipo, m.costo_cop, m.descripcion
        FROM mantenimientos m
        JOIN prendas p ON p.id = m.prenda_id
        ORDER BY m.fecha DESC, m.id DESC
        """
    )
    st.markdown("#### Historial de arreglos")
    if history:
        data = [
            {
                "Fecha": row["fecha"],
                "SKU": row["sku"],
                "Prenda": row["prenda"],
                "Tipo": row["tipo"],
                "Costo (COP)": money_cop(row["costo_cop"]),
                "Descripción": row["descripcion"],
            }
            for row in history
        ]
        st.dataframe(pd.DataFrame(data), width="stretch", hide_index=True)
    else:
        st.info("Aún no hay gastos de mantenimiento.")


def render_active_rentals() -> None:
    st.subheader("Alquileres activos")
    flash = st.session_state.pop("return_flash", None)
    if flash:
        st.success(flash)
    active_rentals = fetch_all(
        """
        SELECT
            a.id AS rental_id, a.cliente, a.cedula, a.telefono,
            a.fecha_inicio, a.fecha_fin, a.monto_cobrado_cop,
            a.divisa_origen, a.monto_origen, a.detalles_piezas,
            p.id AS garment_id, p.sku, p.nombre AS prenda, p.talla, p.color
        FROM alquileres a
        JOIN prendas p ON p.id = a.prenda_id
        WHERE a.estado = 'Activo'
        ORDER BY a.fecha_fin, a.id
        """
    )
    if not active_rentals:
        st.info("No hay alquileres activos.")
        return

    today = date.today()
    for rental in active_rentals:
        due_date = date.fromisoformat(rental["fecha_fin"])
        days_remaining = (due_date - today).days
        with st.container(border=True):
            st.markdown(f"### {rental['sku']} · {rental['prenda']}")
            st.caption(f"Talla {rental['talla']} · {rental['color'] or 'Color no indicado'}")
            if days_remaining > 0:
                st.success(f"🟢 A tiempo · Devuelve en {days_remaining} día(s)")
            elif days_remaining == 0:
                st.warning("🟡 Devuelve hoy")
            else:
                st.error(f"🔴 Retrasado · {abs(days_remaining)} día(s) de mora")
            st.write(
                f"**Cliente:** {rental['cliente']}  \n"
                f"**Cédula:** {rental['cedula'] or 'No indicada'}  \n"
                f"**Teléfono:** {rental['telefono'] or 'No indicado'}  \n"
                f"**Salida:** {rental['fecha_inicio']} · "
                f"**Devolución prevista:** {rental['fecha_fin']}  \n"
                f"**Precio cobrado:** {money_cop(rental['monto_cobrado_cop'])} "
                f"({money_origin(rental['monto_origen'], rental['divisa_origen'])})  \n"
                f"**Piezas incluidas:** {rental['detalles_piezas'] or 'Ninguna indicada'}"
            )
            target_status = st.selectbox(
                "Estado después de recibir la prenda",
                ["Disponible", "En Arreglos"],
                key=f"return_status_{rental['rental_id']}",
            )
            confirmed = st.checkbox(
                "Confirmo que recibí físicamente la prenda",
                key=f"return_confirm_{rental['rental_id']}",
            )
            if st.button(
                "Marcar como Devuelto",
                key=f"mark_returned_{rental['rental_id']}",
                type="primary",
                disabled=not confirmed,
            ):
                try:
                    record_rental_return(rental["rental_id"], target_status)
                    st.session_state["return_flash"] = (
                        f"Devolución registrada; estado cambiado a «{target_status}»."
                    )
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))


def render_financial_report() -> None:
    st.subheader("Rentabilidad y finanzas")
    rows = fetch_all(
        """
        SELECT
            p.id, p.sku, p.nombre, p.categoria, p.estado,
            p.costo_produccion_cop,
            COALESCE((SELECT SUM(a.monto_cobrado_cop)
                      FROM alquileres a WHERE a.prenda_id = p.id), 0) AS ingresos_cop,
            COALESCE((SELECT SUM(m.costo_cop)
                      FROM mantenimientos m WHERE m.prenda_id = p.id), 0) AS gastos_cop,
            (SELECT COUNT(*) FROM alquileres a WHERE a.prenda_id = p.id) AS alquileres
        FROM prendas p
        ORDER BY p.nombre COLLATE NOCASE
        """
    )
    investment = sum(int(row["costo_produccion_cop"]) for row in rows)
    income = sum(int(row["ingresos_cop"]) for row in rows)
    expenses = sum(int(row["gastos_cop"]) for row in rows)
    net_profit = income - investment - expenses
    metrics = st.columns(4)
    metrics[0].metric("Inversión total", money_cop(investment))
    metrics[1].metric("Ingresos totales", money_cop(income))
    metrics[2].metric("Gastos de mantenimiento", money_cop(expenses))
    metrics[3].metric("Ganancia neta limpia", money_cop(net_profit))

    st.markdown("#### Rentabilidad por prenda")
    if not rows:
        st.info("Los resultados aparecerán cuando registres prendas y movimientos.")
        return
    report = pd.DataFrame(
        [
            {
                "SKU": row["sku"],
                "Prenda": row["nombre"],
                "Categoría": row["categoria"],
                "Estado": STATUS_BADGES.get(row["estado"], row["estado"]),
                "Inversión (COP)": money_cop(row["costo_produccion_cop"]),
                "Ingresos (COP)": money_cop(row["ingresos_cop"]),
                "Mantenimiento (COP)": money_cop(row["gastos_cop"]),
                "Ganancia neta (COP)": money_cop(
                    int(row["ingresos_cop"])
                    - int(row["costo_produccion_cop"])
                    - int(row["gastos_cop"])
                ),
                "Veces alquilada": int(row["alquileres"]),
            }
            for row in rows
        ]
    )
    st.dataframe(report, width="stretch", hide_index=True)
    st.download_button(
        "Descargar reporte CSV",
        report.to_csv(index=False).encode("utf-8-sig"),
        file_name="rentabilidad_prendas_cop.csv",
        mime="text/csv",
    )


def main() -> None:
    st.set_page_config(
        page_title="Atelier · Inventario y alquileres",
        layout="wide",
    )
    initialize_database()
    st.title("Atelier")
    st.caption("Inventario, alquileres y mantenimiento de prendas · Valores financieros en COP")

    catalog_tab, garment_tab, rental_tab, active_rentals_tab, maintenance_tab, finance_tab = st.tabs(
        [
            "🖼️ Catálogo Visual",
            "➕ Registrar Prenda",
            "📝 Nuevo Alquiler",
            "⏰ Alquileres Activos",
            "🛠️ Arreglos & Estado",
            "📊 Rentabilidad & Finanzas",
        ]
    )
    with catalog_tab:
        render_catalog()
    with garment_tab:
        render_garment_registration()
    with rental_tab:
        render_rental_registration()
    with active_rentals_tab:
        render_active_rentals()
    with maintenance_tab:
        render_maintenance()
    with finance_tab:
        render_financial_report()


if __name__ == "__main__":
    main()

mostrar_flujo_estados() 
