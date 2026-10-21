from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st


APP_DIR = Path(__file__).resolve().parent
DB_PATH = APP_DIR / "inventario_moda.db"

CATEGORIES = [
    "Vestido de novia",
    "Vestido de 15 años",
    "Traje de hombre",
    "Traje de niño",
    "Otro",
]
STATUSES = ["Disponible", "Alquilado", "En Lavandería", "En Arreglos"]
MAINTENANCE_TYPES = ["Tintorería", "Costura", "Reparación"]

STATUS_MESSAGES = {
    "Disponible": st.success,
    "Alquilado": st.warning,
    "En Lavandería": st.info,
    "En Arreglos": st.error,
}


def connect_db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database() -> None:
    with connect_db() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS prendas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sku TEXT NOT NULL UNIQUE COLLATE NOCASE,
                nombre TEXT NOT NULL,
                categoria TEXT NOT NULL,
                talla TEXT NOT NULL,
                color TEXT NOT NULL,
                composicion TEXT NOT NULL DEFAULT '',
                foto_url TEXT NOT NULL DEFAULT '',
                precio_alquiler REAL NOT NULL DEFAULT 0 CHECK (precio_alquiler >= 0),
                estado TEXT NOT NULL DEFAULT 'Disponible'
                    CHECK (estado IN ('Disponible', 'Alquilado', 'En Lavandería', 'En Arreglos')),
                nota_estado TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS alquileres (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prenda_id INTEGER NOT NULL,
                cliente TEXT NOT NULL,
                fecha_inicio TEXT NOT NULL,
                fecha_fin TEXT NOT NULL,
                precio_cobrado REAL NOT NULL CHECK (precio_cobrado >= 0),
                FOREIGN KEY (prenda_id) REFERENCES prendas(id) ON DELETE RESTRICT,
                CHECK (fecha_fin >= fecha_inicio)
            );

            CREATE TABLE IF NOT EXISTS mantenimientos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prenda_id INTEGER NOT NULL,
                tipo TEXT NOT NULL CHECK (tipo IN ('Tintorería', 'Costura', 'Reparación')),
                costo REAL NOT NULL CHECK (costo >= 0),
                fecha TEXT NOT NULL,
                descripcion TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (prenda_id) REFERENCES prendas(id) ON DELETE RESTRICT
            );
            """
        )


def synchronize_current_rentals() -> None:
    today = date.today().isoformat()
    with connect_db() as connection:
        connection.execute(
            """
            UPDATE prendas
            SET estado = 'Alquilado'
            WHERE estado IN ('Disponible', 'Alquilado')
              AND EXISTS (
                  SELECT 1 FROM alquileres a
                  WHERE a.prenda_id = prendas.id
                    AND a.fecha_inicio <= ? AND a.fecha_fin >= ?
              )
            """,
            (today, today),
        )
        connection.execute(
            """
            UPDATE prendas
            SET estado = 'Disponible'
            WHERE estado = 'Alquilado'
              AND NOT EXISTS (
                  SELECT 1 FROM alquileres a
                  WHERE a.prenda_id = prendas.id
                    AND a.fecha_inicio <= ? AND a.fecha_fin >= ?
              )
            """,
            (today, today),
        )


def fetch_all(query: str, parameters: tuple = ()) -> list[sqlite3.Row]:
    with connect_db() as connection:
        return connection.execute(query, parameters).fetchall()


def money(value: float | int | None) -> str:
    return f"{float(value or 0):,.2f} €"


def get_garment_label(row: sqlite3.Row) -> str:
    return f"{row['sku']} · {row['nombre']} · {row['talla']}"


def render_status(status: str) -> None:
    STATUS_MESSAGES.get(status, st.info)(status)


def render_catalog() -> None:
    st.subheader("Catálogo de prendas")
    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre COLLATE NOCASE")
    if not garments:
        st.info("Todavía no hay prendas. Añade la primera desde la pestaña «Prendas».")
        return

    filter_row = st.columns(4)
    categories = sorted({row["categoria"] for row in garments})
    sizes = sorted({row["talla"] for row in garments})
    selected_category = filter_row[0].selectbox(
        "Categoría", ["Todas"] + categories, key="catalog_category"
    )
    selected_size = filter_row[1].selectbox(
        "Talla", ["Todas"] + sizes, key="catalog_size"
    )
    selected_status = filter_row[2].selectbox(
        "Estado", ["Todos"] + STATUSES, key="catalog_status"
    )
    search = filter_row[3].text_input("Buscar por nombre o SKU", key="catalog_search")

    filtered = [
        row
        for row in garments
        if (selected_category == "Todas" or row["categoria"] == selected_category)
        and (selected_size == "Todas" or row["talla"] == selected_size)
        and (selected_status == "Todos" or row["estado"] == selected_status)
        and (
            not search.strip()
            or search.strip().casefold() in row["nombre"].casefold()
            or search.strip().casefold() in row["sku"].casefold()
        )
    ]
    st.caption(f"{len(filtered)} de {len(garments)} prendas")
    if not filtered:
        st.info("No hay prendas que coincidan con esos filtros.")
        return

    for start in range(0, len(filtered), 3):
        columns = st.columns(3)
        for column, garment in zip(columns, filtered[start : start + 3]):
            with column:
                with st.container(border=True):
                    if garment["foto_url"].strip():
                        st.image(garment["foto_url"], use_container_width=True)
                    else:
                        st.info("Sin foto. Añade una URL de imagen en la ficha de la prenda.")
                    st.markdown(f"### {garment['nombre']}")
                    st.caption(f"{garment['sku']} · {garment['categoria']}")
                    render_status(garment["estado"])
                    st.write(
                        f"**Talla:** {garment['talla']}  \n"
                        f"**Color:** {garment['color']}  \n"
                        f"**Tela:** {garment['composicion'] or 'No indicada'}"
                    )
                    st.write(f"**Precio de alquiler:** {money(garment['precio_alquiler'])}")
                    st.write(f"**Nota de estado:** {garment['nota_estado'] or 'Sin comentarios'}")


def render_garments() -> None:
    st.subheader("Alta y edición de prendas")
    with st.expander("Añadir prenda", expanded=not fetch_all("SELECT id FROM prendas")):
        with st.form("new_garment_form", clear_on_submit=True):
            left, right = st.columns(2)
            sku = left.text_input("SKU *")
            name = right.text_input("Nombre *")
            category = left.selectbox("Categoría", CATEGORIES)
            size = right.text_input("Talla *", placeholder="Ej.: 38, M, 12 años")
            color = left.text_input("Color *")
            fabric = right.text_input("Composición / tela", placeholder="Ej.: satén, 100 % poliéster")
            photo_url = st.text_input("URL de la foto", placeholder="https://...")
            rental_price = st.number_input("Precio de alquiler (€)", min_value=0.0, step=5.0)
            status = st.selectbox("Estado inicial", STATUSES)
            condition_note = st.text_area("Nota sobre el estado físico")
            submitted = st.form_submit_button("Guardar prenda", type="primary")
            if submitted:
                if not sku.strip() or not name.strip() or not size.strip() or not color.strip():
                    st.error("Completa SKU, nombre, talla y color.")
                else:
                    try:
                        with connect_db() as connection:
                            connection.execute(
                                """
                                INSERT INTO prendas
                                    (sku, nombre, categoria, talla, color, composicion,
                                     foto_url, precio_alquiler, estado, nota_estado)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    sku.strip(),
                                    name.strip(),
                                    category,
                                    size.strip(),
                                    color.strip(),
                                    fabric.strip(),
                                    photo_url.strip(),
                                    rental_price,
                                    status,
                                    condition_note.strip(),
                                ),
                            )
                        st.success("Prenda guardada.")
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.error("Ese SKU ya existe. Cada prenda debe tener un SKU único.")

    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre COLLATE NOCASE")
    if not garments:
        return
    labels = {get_garment_label(row): row for row in garments}
    selected_label = st.selectbox("Selecciona una prenda para editar", list(labels))
    selected = labels[selected_label]
    with st.form("edit_garment_form"):
        left, right = st.columns(2)
        edit_sku = left.text_input("SKU", value=selected["sku"])
        edit_name = right.text_input("Nombre", value=selected["nombre"])
        edit_category = left.selectbox(
            "Categoría",
            CATEGORIES,
            index=CATEGORIES.index(selected["categoria"])
            if selected["categoria"] in CATEGORIES
            else CATEGORIES.index("Otro"),
        )
        edit_size = right.text_input("Talla", value=selected["talla"])
        edit_color = left.text_input("Color", value=selected["color"])
        edit_fabric = right.text_input("Composición / tela", value=selected["composicion"])
        edit_photo = st.text_input("URL de la foto", value=selected["foto_url"])
        edit_price = st.number_input(
            "Precio de alquiler (€)",
            min_value=0.0,
            value=float(selected["precio_alquiler"]),
            step=5.0,
            key=f"edit_price_{selected['id']}",
        )
        edit_status = st.selectbox(
            "Estado",
            STATUSES,
            index=STATUSES.index(selected["estado"]),
            key=f"edit_status_{selected['id']}",
        )
        edit_note = st.text_area(
            "Nota sobre el estado físico",
            value=selected["nota_estado"],
            key=f"edit_note_{selected['id']}",
        )
        save_edit = st.form_submit_button("Guardar cambios", type="primary")
        if save_edit:
            if not edit_sku.strip() or not edit_name.strip() or not edit_size.strip() or not edit_color.strip():
                st.error("SKU, nombre, talla y color son obligatorios.")
            else:
                try:
                    with connect_db() as connection:
                        connection.execute(
                            """
                            UPDATE prendas
                            SET sku = ?, nombre = ?, categoria = ?, talla = ?, color = ?,
                                composicion = ?, foto_url = ?, precio_alquiler = ?,
                                estado = ?, nota_estado = ?
                            WHERE id = ?
                            """,
                            (
                                edit_sku.strip(),
                                edit_name.strip(),
                                edit_category,
                                edit_size.strip(),
                                edit_color.strip(),
                                edit_fabric.strip(),
                                edit_photo.strip(),
                                edit_price,
                                edit_status,
                                edit_note.strip(),
                                selected["id"],
                            ),
                        )
                    st.success("Cambios guardados.")
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("Ese SKU ya pertenece a otra prenda.")


def render_rentals() -> None:
    st.subheader("Registrar alquiler o reserva")
    garments = fetch_all(
        "SELECT * FROM prendas WHERE estado NOT IN ('En Lavandería', 'En Arreglos') ORDER BY nombre"
    )
    if not garments:
        st.info("Añade una prenda disponible para poder registrar un alquiler.")
    else:
        garment_labels = {get_garment_label(row): row for row in garments}
        with st.form("new_rental_form", clear_on_submit=True):
            garment_label = st.selectbox("Prenda", list(garment_labels))
            customer = st.text_input("Cliente *")
            date_columns = st.columns(2)
            start_date = date_columns[0].date_input("Fecha de inicio", value=date.today())
            end_date = date_columns[1].date_input(
                "Fecha de fin / devolución", value=date.today() + timedelta(days=1)
            )
            selected_garment = garment_labels[garment_label]
            charged = st.number_input(
                "Precio cobrado (€)",
                min_value=0.0,
                value=float(selected_garment["precio_alquiler"]),
                step=5.0,
            )
            st.caption("La disponibilidad se comprueba para todo el intervalo de fechas.")
            save_rental = st.form_submit_button("Registrar alquiler", type="primary")
            if save_rental:
                if not customer.strip():
                    st.error("Indica el nombre del cliente.")
                elif end_date < start_date:
                    st.error("La fecha de fin no puede ser anterior a la fecha de inicio.")
                else:
                    try:
                        with connect_db() as connection:
                            overlap = connection.execute(
                                """
                                SELECT 1 FROM alquileres
                                WHERE prenda_id = ?
                                  AND fecha_inicio <= ? AND fecha_fin >= ?
                                LIMIT 1
                                """,
                                (
                                    selected_garment["id"],
                                    end_date.isoformat(),
                                    start_date.isoformat(),
                                ),
                            ).fetchone()
                            if overlap:
                                st.error("La prenda ya tiene una reserva que coincide con esas fechas.")
                            else:
                                connection.execute(
                                    """
                                    INSERT INTO alquileres
                                        (prenda_id, cliente, fecha_inicio, fecha_fin, precio_cobrado)
                                    VALUES (?, ?, ?, ?, ?)
                                    """,
                                    (
                                        selected_garment["id"],
                                        customer.strip(),
                                        start_date.isoformat(),
                                        end_date.isoformat(),
                                        charged,
                                    ),
                                )
                                if start_date <= date.today() <= end_date:
                                    connection.execute(
                                        "UPDATE prendas SET estado = 'Alquilado' WHERE id = ?",
                                        (selected_garment["id"],),
                                    )
                                st.success("Alquiler registrado.")
                                st.rerun()
                    except sqlite3.IntegrityError as error:
                        st.error(f"No se pudo guardar el alquiler: {error}")

    rentals = fetch_all(
        """
        SELECT a.id, p.sku, p.nombre AS prenda, a.cliente, a.fecha_inicio,
               a.fecha_fin, a.precio_cobrado
        FROM alquileres a
        JOIN prendas p ON p.id = a.prenda_id
        ORDER BY a.fecha_inicio DESC, a.id DESC
        """
    )
    st.markdown("#### Historial de alquileres")
    if rentals:
        st.dataframe(
            pd.DataFrame([dict(row) for row in rentals]).rename(
                columns={
                    "sku": "SKU",
                    "prenda": "Prenda",
                    "cliente": "Cliente",
                    "fecha_inicio": "Inicio",
                    "fecha_fin": "Fin / devolución",
                    "precio_cobrado": "Cobrado (€)",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Aún no hay alquileres registrados.")


def render_maintenance() -> None:
    st.subheader("Mantenimiento y gastos")
    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre")
    if not garments:
        st.info("Añade una prenda antes de registrar mantenimiento.")
        return
    garment_labels = {get_garment_label(row): row for row in garments}
    with st.form("maintenance_form", clear_on_submit=True):
        selected_label = st.selectbox("Prenda", list(garment_labels))
        maintenance_type = st.selectbox("Tipo de mantenimiento", MAINTENANCE_TYPES)
        maintenance_date = st.date_input("Fecha", value=date.today())
        cost = st.number_input("Costo (€)", min_value=0.0, step=5.0)
        description = st.text_area("Descripción del trabajo realizado")
        save_maintenance = st.form_submit_button("Guardar mantenimiento", type="primary")
        if save_maintenance:
            garment = garment_labels[selected_label]
            try:
                with connect_db() as connection:
                    connection.execute(
                        """
                        INSERT INTO mantenimientos (prenda_id, tipo, costo, fecha, descripcion)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            garment["id"],
                            maintenance_type,
                            cost,
                            maintenance_date.isoformat(),
                            description.strip(),
                        ),
                    )
                    new_status = (
                        "En Lavandería"
                        if maintenance_type == "Tintorería"
                        else "En Arreglos"
                    )
                    connection.execute(
                        "UPDATE prendas SET estado = ? WHERE id = ?",
                        (new_status, garment["id"]),
                    )
                st.success(
                    f"Mantenimiento guardado. El estado de la prenda cambió a «{new_status}»."
                )
                st.rerun()
            except sqlite3.IntegrityError as error:
                st.error(f"No se pudo guardar el mantenimiento: {error}")

    history = fetch_all(
        """
        SELECT m.fecha, p.sku, p.nombre AS prenda, m.tipo, m.costo, m.descripcion
        FROM mantenimientos m
        JOIN prendas p ON p.id = m.prenda_id
        ORDER BY m.fecha DESC, m.id DESC
        """
    )
    st.markdown("#### Historial de mantenimiento")
    if history:
        st.dataframe(
            pd.DataFrame([dict(row) for row in history]).rename(
                columns={
                    "fecha": "Fecha",
                    "sku": "SKU",
                    "prenda": "Prenda",
                    "tipo": "Tipo",
                    "costo": "Costo (€)",
                    "descripcion": "Descripción",
                }
            ),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.info("Aún no hay gastos de mantenimiento.")


def render_reports() -> None:
    st.subheader("Resumen financiero")
    report_rows = fetch_all(
        """
        SELECT p.id, p.sku, p.nombre, p.categoria, p.talla, p.estado,
               COALESCE((SELECT SUM(a.precio_cobrado) FROM alquileres a
                         WHERE a.prenda_id = p.id), 0) AS ingresos,
               COALESCE((SELECT SUM(m.costo) FROM mantenimientos m
                         WHERE m.prenda_id = p.id), 0) AS gastos,
               (SELECT COUNT(*) FROM alquileres a WHERE a.prenda_id = p.id) AS veces_alquilada
        FROM prendas p
        ORDER BY p.nombre COLLATE NOCASE
        """
    )
    total_income = sum(float(row["ingresos"]) for row in report_rows)
    total_expenses = sum(float(row["gastos"]) for row in report_rows)
    rental_count = sum(int(row["veces_alquilada"]) for row in report_rows)
    metrics = st.columns(4)
    metrics[0].metric("Ingresos por alquileres", money(total_income))
    metrics[1].metric("Gastos de mantenimiento", money(total_expenses))
    metrics[2].metric("Ganancia neta", money(total_income - total_expenses))
    metrics[3].metric("Alquileres registrados", rental_count)

    st.markdown("#### Rentabilidad por prenda")
    if not report_rows:
        st.info("Los reportes aparecerán aquí cuando añadas prendas.")
        return
    dataframe = pd.DataFrame(
        [
            {
                "SKU": row["sku"],
                "Prenda": row["nombre"],
                "Categoría": row["categoria"],
                "Talla": row["talla"],
                "Estado": row["estado"],
                "Ingresos (€)": float(row["ingresos"]),
                "Gastos (€)": float(row["gastos"]),
                "Ganancia neta (€)": float(row["ingresos"]) - float(row["gastos"]),
                "Veces alquilada": int(row["veces_alquilada"]),
            }
            for row in report_rows
        ]
    )
    st.dataframe(
        dataframe,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Ingresos (€)": st.column_config.NumberColumn(format="%.2f €"),
            "Gastos (€)": st.column_config.NumberColumn(format="%.2f €"),
            "Ganancia neta (€)": st.column_config.NumberColumn(format="%.2f €"),
        },
    )
    st.download_button(
        "Descargar reporte CSV",
        dataframe.to_csv(index=False).encode("utf-8-sig"),
        file_name="reporte_financiero_prendas.csv",
        mime="text/csv",
    )


def main() -> None:
    st.set_page_config(
        page_title="Atelier · Inventario y alquileres",
        layout="wide",
    )
    initialize_database()
    synchronize_current_rentals()

    st.title("Atelier")
    st.caption("Inventario, alquileres y mantenimiento de prendas")
    catalog_tab, garments_tab, rentals_tab, maintenance_tab, reports_tab = st.tabs(
        ["Catálogo", "Prendas", "Alquileres", "Mantenimiento", "Reportes"]
    )
    with catalog_tab:
        render_catalog()
    with garments_tab:
        render_garments()
    with rentals_tab:
        render_rentals()
    with maintenance_tab:
        render_maintenance()
    with reports_tab:
        render_reports()


if __name__ == "__main__":
    main()
