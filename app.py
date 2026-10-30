from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

import pandas as pd
import streamlit as st


APP_DIR = Path(__file__).resolve().parent
DB_PATH = APP_DIR / "inventario_moda.db"
UPLOADS_DIR = APP_DIR / "uploads"
SCHEMA_VERSION = 2

CATEGORIES = [
    "Vestido de novia",
    "Vestido de 15 años",
    "Traje de hombre",
    "Traje de niño",
    "Otro",
]
STATUSES = ["Disponible", "Alquilado", "En Arreglos", "No Disponible"]
STATUS_BADGES = {
    "Disponible": "🟢 Disponible",
    "Alquilado": "🔴 Alquilado",
    "En Arreglos": "🟡 En Arreglos",
    "No Disponible": "⚫ No Disponible",
}
MAINTENANCE_TYPES = ["Tintorería", "Lavandería", "Costura", "Reparación"]
CURRENCY_RATES_COP = {"COP": 1, "USD": 4000, "EUR": 4300}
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
            fecha_inicio TEXT NOT NULL,
            fecha_fin TEXT NOT NULL,
            monto_cobrado_cop INTEGER NOT NULL CHECK (monto_cobrado_cop >= 0),
            divisa_origen TEXT NOT NULL DEFAULT 'COP'
                CHECK (divisa_origen IN ('COP', 'USD', 'EUR')),
            monto_origen REAL NOT NULL DEFAULT 0 CHECK (monto_origen >= 0),
            detalles_piezas TEXT NOT NULL DEFAULT '',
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
                    id, sku, nombre, categoria, marca, talla, color, tela,
                    costo_produccion_cop, precio_base_cop, estado, nota_estado,
                    foto_path, foto_url_legacy
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    old.get("id"),
                    old.get("sku") or f"LEGACY-{old.get('id', '')}",
                    old.get("nombre") or "Prenda migrada",
                    old.get("categoria") or "Otro",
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
                    id, prenda_id, cliente, fecha_inicio, fecha_fin,
                    monto_cobrado_cop, divisa_origen, monto_origen, detalles_piezas
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    old.get("id"),
                    old.get("prenda_id"),
                    old.get("cliente") or "Cliente migrado",
                    old.get("fecha_inicio") or date.today().isoformat(),
                    old.get("fecha_fin") or date.today().isoformat(),
                    int(amount_cop or 0),
                    old_currency,
                    float(amount_origin or 0),
                    old.get("detalles_piezas") or "",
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
        elif "foto_url_legacy" not in table_columns(connection, "prendas"):
            connection.execute(
                "ALTER TABLE prendas ADD COLUMN foto_url_legacy TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def fetch_all(query: str, parameters: tuple = ()) -> list[sqlite3.Row]:
    with db_connection() as connection:
        return connection.execute(query, parameters).fetchall()


def fetch_one(query: str, parameters: tuple = ()) -> sqlite3.Row | None:
    with db_connection() as connection:
        return connection.execute(query, parameters).fetchone()


def money_cop(value: int | float | None) -> str:
    amount = int(round(float(value or 0)))
    return f"COP {amount:,}".replace(",", ".")


def garment_label(row: sqlite3.Row | dict) -> str:
    return f"{row['sku']} · {row['nombre']} · {row['talla']}"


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


def render_catalog() -> None:
    st.subheader("Catálogo visual")
    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre COLLATE NOCASE")
    if not garments:
        st.info("Aún no hay prendas. Registra la primera en «➕ Registrar Prenda».")
        return

    category_col, status_col = st.columns(2)
    categories = sorted({row["categoria"] for row in garments})
    selected_category = category_col.selectbox(
        "Filtrar por categoría", ["Todas"] + categories, key="catalog_category"
    )
    selected_status = status_col.selectbox(
        "Filtrar por estado", ["Todos"] + STATUSES, key="catalog_status"
    )
    filtered = [
        row
        for row in garments
        if (selected_category == "Todas" or row["categoria"] == selected_category)
        and (selected_status == "Todos" or row["estado"] == selected_status)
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
                        f"**Talla:** {garment['talla']}  \n"
                        f"**Color:** {garment['color'] or 'No indicado'}  \n"
                        f"**Tela:** {garment['tela'] or 'No indicada'}"
                    )
                    st.write(f"**Precio base:** {money_cop(garment['precio_base_cop'])}")
                    st.write(
                        f"**Nota física:** {garment['nota_estado'] or 'Sin observaciones'}"
                    )


def render_garment_registration() -> None:
    st.subheader("Registrar prenda")
    with st.form("new_garment_form", clear_on_submit=True):
        first, second = st.columns(2)
        sku = first.text_input("SKU *", placeholder="Ej.: NOV-001")
        name = second.text_input("Nombre *")
        category = first.selectbox("Categoría", CATEGORIES)
        brand = second.text_input("Marca")
        size = first.text_input("Talla *")
        color = second.text_input("Color")
        fabric = first.text_input("Tela / composición")
        production_cost = second.number_input(
            "Costo de adquisición o producción (COP)",
            min_value=0,
            step=10000,
        )
        base_price = first.number_input("Precio base de alquiler (COP)", min_value=0, step=10000)
        status = second.selectbox("Estado inicial", STATUSES)
        condition_note = st.text_area("Nota técnica / estado físico")
        uploaded_photo = st.file_uploader(
            "Foto desde galería o cámara",
            type=["jpg", "jpeg", "png", "webp"],
            help="En móviles, el selector del dispositivo puede ofrecer la cámara.",
        )
        submitted = st.form_submit_button("Guardar prenda", type="primary")

    if submitted:
        if not sku.strip() or not name.strip() or not size.strip():
            st.error("Completa el SKU, el nombre y la talla.")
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
                        sku, nombre, categoria, marca, talla, color, tela,
                        costo_produccion_cop, precio_base_cop, estado,
                        nota_estado, foto_path, foto_url_legacy
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                    """,
                    (
                        sku.strip(),
                        name.strip(),
                        category,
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
    with st.form("edit_garment_form"):
        left, right = st.columns(2)
        st.text_input("SKU", value=selected["sku"], disabled=True)
        edit_name = left.text_input("Nombre", value=selected["nombre"])
        category_index = CATEGORIES.index(selected["categoria"]) if selected["categoria"] in CATEGORIES else 0
        edit_category = right.selectbox("Categoría", CATEGORIES, index=category_index)
        edit_brand = left.text_input("Marca", value=selected["marca"])
        edit_size = right.text_input("Talla", value=selected["talla"])
        edit_color = left.text_input("Color", value=selected["color"])
        edit_fabric = right.text_input("Tela / composición", value=selected["tela"])
        edit_production_cost = left.number_input(
            "Costo de adquisición o producción (COP)",
            min_value=0,
            value=int(selected["costo_produccion_cop"]),
            step=10000,
        )
        edit_base_price = right.number_input(
            "Precio base de alquiler (COP)",
            min_value=0,
            value=int(selected["precio_base_cop"]),
            step=10000,
        )
        edit_status = left.selectbox(
            "Estado",
            STATUSES,
            index=STATUSES.index(selected["estado"]),
        )
        edit_note = st.text_area("Nota técnica / estado físico", value=selected["nota_estado"])
        replacement_photo = st.file_uploader(
            "Sustituir foto local",
            type=["jpg", "jpeg", "png", "webp"],
            key=f"replace_photo_{selected['id']}",
        )
        save_changes = st.form_submit_button("Guardar cambios", type="primary")

    if save_changes:
        if not edit_name.strip() or not edit_size.strip():
            st.error("El nombre y la talla son obligatorios.")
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
                    SET nombre = ?, categoria = ?, marca = ?, talla = ?, color = ?,
                        tela = ?, costo_produccion_cop = ?, precio_base_cop = ?,
                        estado = ?, nota_estado = ?, foto_path = ?,
                        foto_url_legacy = CASE WHEN ? = '' THEN foto_url_legacy ELSE '' END
                    WHERE id = ?
                    """,
                    (
                        edit_name.strip(),
                        edit_category,
                        edit_brand.strip(),
                        edit_size.strip(),
                        edit_color.strip(),
                        edit_fabric.strip(),
                        int(edit_production_cost),
                        int(edit_base_price),
                        edit_status,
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
    available = fetch_all(
        "SELECT * FROM prendas WHERE estado = 'Disponible' ORDER BY nombre COLLATE NOCASE"
    )
    if not available:
        st.info("No hay prendas disponibles para alquilar.")
        return

    currency_col, amount_col = st.columns(2)
    currency = currency_col.selectbox(
        "Divisa de cobro",
        list(CURRENCY_RATES_COP),
        key="rental_currency",
    )
    origin_amount = amount_col.number_input(
        f"Monto cobrado ({currency})",
        min_value=0.0,
        step=10000.0 if currency == "COP" else 10.0,
        key="rental_origin_amount",
    )
    rate = CURRENCY_RATES_COP[currency]
    amount_cop = int(round(origin_amount * rate))
    st.metric("Equivalente a registrar", money_cop(amount_cop))
    st.caption("Tasas de referencia: 1 USD = COP 4.000 · 1 EUR = COP 4.300.")

    options = {garment_label(row): row for row in available}
    with st.form("new_rental_form", clear_on_submit=True):
        selected_label = st.selectbox("Prenda", list(options))
        customer = st.text_input("Cliente *")
        first, second = st.columns(2)
        start_date = first.date_input("Fecha de entrega", value=date.today())
        end_date = second.date_input("Fecha de devolución", value=date.today())
        details = st.text_area("Piezas o accesorios incluidos")
        submitted = st.form_submit_button("Confirmar alquiler", type="primary")

    if submitted:
        if not customer.strip():
            st.error("Indica el nombre del cliente.")
            return
        if end_date < start_date:
            st.error("La fecha de devolución no puede ser anterior a la fecha de entrega.")
            return
        garment = options[selected_label]
        overlap = fetch_one(
            """
            SELECT id FROM alquileres
            WHERE prenda_id = ? AND fecha_inicio <= ? AND fecha_fin >= ?
            LIMIT 1
            """,
            (garment["id"], end_date.isoformat(), start_date.isoformat()),
        )
        if overlap:
            st.error("La prenda ya tiene un alquiler que coincide con esas fechas.")
            return
        try:
            with db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO alquileres (
                        prenda_id, cliente, fecha_inicio, fecha_fin,
                        monto_cobrado_cop, divisa_origen, monto_origen, detalles_piezas
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        garment["id"],
                        customer.strip(),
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
            st.success("Alquiler registrado y prenda marcada como «Alquilado».")
            st.rerun()
        except sqlite3.IntegrityError as error:
            st.error(f"No se pudo registrar el alquiler: {error}")

    rentals = fetch_all(
        """
        SELECT a.id, p.sku, p.nombre AS prenda, a.cliente, a.fecha_inicio,
               a.fecha_fin, a.divisa_origen, a.monto_origen,
               a.monto_cobrado_cop, a.detalles_piezas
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
                "Entrega": row["fecha_inicio"],
                "Devolución": row["fecha_fin"],
                "Monto origen": f"{row['divisa_origen']} {row['monto_origen']:,.2f}",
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
    garments = fetch_all(
        "SELECT * FROM prendas WHERE estado != 'Alquilado' ORDER BY nombre COLLATE NOCASE"
    )
    if not garments:
        st.info("No hay prendas disponibles para registrar arreglos.")
        return
    options = {garment_label(row): row for row in garments}
    with st.form("maintenance_form", clear_on_submit=True):
        selected_label = st.selectbox("Prenda", list(options))
        maintenance_type = st.selectbox("Tipo de gasto", MAINTENANCE_TYPES)
        cost = st.number_input("Costo del mantenimiento (COP)", min_value=0, step=10000)
        maintenance_date = st.date_input("Fecha", value=date.today())
        description = st.text_area("Descripción del arreglo o servicio")
        note = st.text_area("Observaciones físicas actuales")
        target_status = st.selectbox(
            "Estado después del trabajo",
            ["Disponible", "En Arreglos", "No Disponible"],
        )
        submitted = st.form_submit_button("Guardar gasto y estado", type="primary")

    if submitted:
        garment = options[selected_label]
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
            st.success("Gasto registrado y estado actualizado.")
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

    catalog_tab, garment_tab, rental_tab, maintenance_tab, finance_tab = st.tabs(
        [
            "🖼️ Catálogo Visual",
            "➕ Registrar Prenda",
            "📝 Nuevo Alquiler",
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
    with maintenance_tab:
        render_maintenance()
    with finance_tab:
        render_financial_report()


if __name__ == "__main__":
    main()
