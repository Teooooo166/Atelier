from __future__ import annotations

import hashlib
import io
import json
import re
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Iterator

import pandas as pd
import psycopg2
from psycopg2 import pool
from psycopg2.extras import RealDictCursor
import requests
import streamlit as st
import streamlit.components.v1 as components

APP_DIR = Path(__file__).resolve().parent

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
MAINTENANCE_TYPES = [
    "Tintorería",
    "Lavandería",
    "Costura",
    "Reparación",
    "Reforma vestidos-trajes",
]

CURRENCY_RATES_COP = {"COP": 1, "USD": 3800, "EUR": 4000}
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_BACKUP_TABLES = ("prendas", "clientes", "alquileres", "mantenimientos")


class PostgresCursorAdapter:
    """Traduce placeholders '?' a '%s' de PostgreSQL y captura lastrowid."""

    def __init__(self, cursor):
        self._cursor = cursor
        self.lastrowid = None

    def execute(self, query: str, params: tuple = ()):
        q = query.strip()
        if q.upper().startswith("PRAGMA"):
            return self

        pg_query = query.replace("?", "%s")
        pg_query = re.sub(r"\s+COLLATE\s+NOCASE", "", pg_query, flags=re.IGNORECASE)

        is_insert = pg_query.lstrip().upper().startswith("INSERT INTO")
        has_returning = "RETURNING" in pg_query.upper()
        if is_insert and not has_returning:
            pg_query = pg_query.rstrip().rstrip(";") + " RETURNING id"

        self._cursor.execute(pg_query, params)

        if is_insert and not has_returning:
            row = self._cursor.fetchone()
            if row:
                self.lastrowid = row["id"] if isinstance(row, dict) else row[0]

    def fetchall(self):
        return self._cursor.fetchall()

    def fetchone(self):
        return self._cursor.fetchone()


class PostgresConnectionAdapter:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self):
        return PostgresCursorAdapter(self._conn.cursor(cursor_factory=RealDictCursor))

    def execute(self, query: str, params: tuple = ()):
        cur = PostgresCursorAdapter(self._conn.cursor(cursor_factory=RealDictCursor))
        cur.execute(query, params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        pass


@st.cache_resource(show_spinner=False)
def _get_pg_pool():
    db_url = st.secrets["SUPABASE_DB_URL"]
    return pool.ThreadedConnectionPool(minconn=1, maxconn=8, dsn=db_url, connect_timeout=10)


@contextmanager
def _borrow_pg_conn():
    pg_pool = _get_pg_pool()
    conn = pg_pool.getconn()
    try:
        if conn.closed != 0:
            raise RuntimeError("Conexión cerrada")
        conn.autocommit = True
        with conn.cursor() as _p:
            _p.execute("SELECT 1")
    except Exception:
        try:
            if conn.closed == 0:
                conn.rollback()
        except Exception:
            pass
        try:
            pg_pool.putconn(conn, close=True)
        except Exception:
            pass
        conn = pg_pool.getconn()
        if conn.closed == 0:
            conn.autocommit = True

    try:
        yield conn
    finally:
        try:
            if conn.closed == 0 and not conn.autocommit:
                conn.commit()
        except Exception:
            pass
        try:
            pg_pool.putconn(conn, close=(conn.closed != 0))
        except Exception:
            pass


@contextmanager
def db_connection() -> Iterator[PostgresConnectionAdapter]:
    with _borrow_pg_conn() as raw_conn:
        prev_autocommit = raw_conn.autocommit
        raw_conn.autocommit = False
        try:
            yield PostgresConnectionAdapter(raw_conn)
            raw_conn.commit()
            _cached_query.clear()
        except Exception:
            try:
                raw_conn.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                raw_conn.autocommit = prev_autocommit
            except Exception:
                pass


@st.cache_data(ttl=180, show_spinner=False)
def _cached_query(query: str, parameters: tuple = ()) -> list[dict]:
    with _borrow_pg_conn() as raw_conn:
        rows = PostgresConnectionAdapter(raw_conn).execute(query, parameters).fetchall()
        return [dict(row) for row in rows]


def initialize_database() -> None:
    with _borrow_pg_conn() as raw_conn:
        adapter = PostgresConnectionAdapter(raw_conn)
        for col_sql in (
            "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS cintura_cm REAL",
            "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS largo_pantalon_cm REAL",
            "ALTER TABLE clientes ADD COLUMN IF NOT EXISTS largo_manga_cm REAL",
            "ALTER TABLE alquileres ADD COLUMN IF NOT EXISTS medio_pago TEXT",
            "ALTER TABLE alquileres ADD COLUMN IF NOT EXISTS fecha_prueba DATE",
            "ALTER TABLE alquileres ADD COLUMN IF NOT EXISTS estado_deposito TEXT",
            "ALTER TABLE alquileres ADD COLUMN IF NOT EXISTS nota_deposito TEXT",
        ):
            try:
                raw_conn.autocommit = True
                adapter.execute(col_sql)
            except Exception:
                pass


def fetch_all(query: str, parameters: tuple = ()) -> list[dict]:
    return _cached_query(query, tuple(parameters))


def fetch_one(query: str, parameters: tuple = ()) -> dict | None:
    rows = _cached_query(query, tuple(parameters))
    return rows[0] if rows else None


def create_database_backup_bytes() -> bytes:
    """Exporta respaldo JSON de las tablas principales desde Supabase."""
    backup: dict[str, list[dict]] = {}
    for table in ALLOWED_BACKUP_TABLES:
        backup[table] = [dict(r) for r in fetch_all(f"SELECT * FROM {table} ORDER BY id")]
    return json.dumps(backup, ensure_ascii=False, indent=2, default=str).encode("utf-8")


def money_cop(amount: int | float | None) -> str:
    value = int(round(float(amount or 0)))
    return f"$ {value:,} COP".replace(",", ".")


def parse_money_amount(raw_value: str, currency: str = "COP") -> float:
    if not raw_value:
        return 0.0
    cleaned = str(raw_value).strip()
    if currency == "COP":
        digits_only = "".join(ch for ch in cleaned if ch.isdigit())
        return float(digits_only) if digits_only else 0.0
    cleaned = cleaned.replace(",", ".")
    parts = cleaned.split(".")
    if len(parts) > 2:
        cleaned = "".join(parts[:-1]) + "." + parts[-1]
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def format_miles_es(amount: int | float) -> str:
    return f"{int(round(amount or 0)):,}".replace(",", ".")


def money_input(
    label: str,
    key: str,
    currency: str = "COP",
    default_value: float = 0.0,
    container=None,
) -> float:
    target = container if container is not None else st
    placeholder = "Ej. 150.000" if currency == "COP" else "Ej. 50.00"

    if key not in st.session_state:
        if default_value > 0:
            st.session_state[key] = (
                format_miles_es(default_value) if currency == "COP" else f"{default_value:.2f}"
            )
        else:
            st.session_state[key] = ""

    raw = target.text_input(
        label,
        key=key,
        placeholder=placeholder,
    )
    return parse_money_amount(raw, currency=currency)


def enable_live_money_formatting() -> None:
    """Formatea en tiempo real con puntos de miles cualquier campo COP (placeholder 'Ej. 150.000')."""
    components.html(
        """
        <script>
        (function() {
            const doc = window.parent.document;

            function formatCOP(val) {
                let digits = val.replace(/\\D/g, '');
                if (!digits) return '';
                digits = digits.replace(/^0+(?=\\d)/, '');
                return digits.replace(/\\B(?=(\\d{3})+(?!\\d))/g, '.');
            }

            function bindInputs() {
                const inputs = doc.querySelectorAll('input[placeholder="Ej. 150.000"]');
                inputs.forEach(input => {
                    if (input.dataset.copBound) return;
                    input.dataset.copBound = 'true';
                    input.inputMode = 'numeric';

                    input.addEventListener('input', function(e) {
                        const raw = e.target.value;
                        const formatted = formatCOP(raw);
                        if (raw !== formatted) {
                            const setter = Object.getOwnPropertyDescriptor(
                                window.parent.HTMLInputElement.prototype, 'value'
                            ).set;
                            setter.call(e.target, formatted);
                            e.target.dispatchEvent(new Event('input', { bubbles: true }));
                        }
                    });
                });
            }

            bindInputs();
            const observer = new MutationObserver(bindInputs);
            observer.observe(doc.body, { childList: true, subtree: true });
        })();
        </script>
        """,
        height=0,
    )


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
        placeholder="Ej. 150.000",
        help=help_text or "Escribe el valor en pesos; se agrupa automáticamente por miles.",
    )
    amount = parse_cop_input(st.session_state.get(key, ""))
    if amount is None:
        st.error("Escribe solo cifras y separadores de miles.")
    else:
        st.caption(f"Valor: {money_cop(amount)}")
    return amount


def garment_label(row: dict) -> str:
    return f"{row['sku']} · {row['nombre']} · {row['talla']}"


def active_rental_for_garment(garment_id: int) -> dict | None:
    return fetch_one(
        """
        SELECT a.*, c.nombre AS cliente, c.documento AS cedula, c.telefono, a.notas AS detalles_piezas
        FROM alquileres a
        LEFT JOIN clientes c ON c.id = a.cliente_id
        WHERE a.prenda_id = ? AND a.estado_alquiler = 'Activo'
        ORDER BY a.fecha_inicio DESC, a.id DESC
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
                SET estado_alquiler = 'Devuelto', fecha_devolucion_real = ?
                WHERE prenda_id = ? AND estado_alquiler = 'Activo'
                """,
                (date.today().isoformat(), garment_id),
            )


def record_rental_return(
    rental_id: int, target_status: str, return_note: str = ""
) -> None:
    if target_status not in ("Disponible", "En Arreglos"):
        raise ValueError("La devolución debe dejar la prenda disponible o en arreglos.")

    today_str = date.today().isoformat()
    with db_connection() as connection:
        rental = connection.execute(
            "SELECT id, prenda_id, estado_alquiler, notas FROM alquileres WHERE id = ?",
            (rental_id,),
        ).fetchone()

        if not rental:
            raise ValueError("No se encontró el registro del alquiler.")
        if rental["estado_alquiler"] != "Activo":
            raise ValueError("Este alquiler ya no está activo.")

        updated_details = rental["notas"] or ""
        clean_note = return_note.strip()
        if clean_note:
            note_tag = f"[Devolución {today_str}]: {clean_note}"
            updated_details = (
                f"{updated_details} | {note_tag}" if updated_details else note_tag
            )

        connection.execute(
            """
            UPDATE alquileres
            SET estado_alquiler = 'Devuelto',
                fecha_devolucion = ?,
                fecha_devolucion_real = ?,
                notas = ?
            WHERE id = ? AND estado_alquiler = 'Activo'
            """,
            (today_str, today_str, updated_details, rental_id),
        )

        connection.execute(
            "UPDATE prendas SET estado = ? WHERE id = ?",
            (target_status, rental["prenda_id"]),
        )


def safe_sku_filename(sku: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "-", sku.strip()).strip(".-")
    if not clean:
        clean = "prenda"
    if clean != sku.strip():
        suffix = hashlib.sha1(sku.encode("utf-8")).hexdigest()[:8]
        clean = f"{clean}-{suffix}"
    return clean


def save_uploaded_photo(sku: str, uploaded_file) -> str:
    from PIL import Image, ImageOps

    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError("La foto debe ser JPG, PNG o WEBP.")

    img = Image.open(uploaded_file)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    img.thumbnail((1000, 1000), Image.Resampling.LANCZOS)

    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=82, optimize=True)
    image_bytes = buffer.getvalue()

    filename = f"{safe_sku_filename(sku)}_{int(datetime.now().timestamp())}.jpg"
    base_url = st.secrets["SUPABASE_URL"].rstrip("/")
    service_key = st.secrets["SUPABASE_SERVICE_KEY"]

    upload_url = f"{base_url}/storage/v1/object/prendas-fotos/{filename}"
    headers = {
        "Authorization": f"Bearer {service_key}",
        "apikey": service_key,
        "Content-Type": "image/jpeg",
        "x-upsert": "true",
    }
    resp = requests.post(upload_url, headers=headers, data=image_bytes, timeout=20)
    resp.raise_for_status()

    return f"{base_url}/storage/v1/object/public/prendas-fotos/{filename}"


def resolve_local_photo(photo_path: str) -> str | Path | None:
    if not photo_path:
        return None
    if photo_path.startswith("http://") or photo_path.startswith("https://"):
        return photo_path
    candidate = APP_DIR / photo_path
    return candidate if candidate.exists() else None


def delete_unused_photo(relative_path: str) -> None:
    photo = resolve_local_photo(relative_path)
    if isinstance(photo, Path):
        try:
            photo.unlink(missing_ok=True)
        except OSError:
            pass

@st.dialog("📄 Ficha Técnica y Rendimiento Completo", width="large")
def ver_ficha_completa_dialog(
    garment,
    garment_id,
    precio_base,
    total_recaudado,
    rental_count,
    arreglos_count,
    gasto_mantenimiento=0.0,
):
    nombre_prenda = (
        garment["nombre"]
        if "nombre" in garment.keys() and garment["nombre"]
        else f"Prenda {garment_id}"
    )
    st.title(f"👗 {nombre_prenda}")
    st.caption(f"ID único de registro: `{garment_id}`")

    st.markdown("---")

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

    st.subheader("🛠️ Operativa de Prenda")
    f2_col1, f2_col2 = st.columns(2)
    with f2_col1:
        st.metric("🔄 Alquileres Realizados", f"{rental_count} veces")
    with f2_col2:
        st.metric(
            "🛠️ Arreglos / Mantenimiento",
            f"{arreglos_count} veces",
            delta=(
                f"-{money_cop(gasto_mantenimiento)} en taller"
                if gasto_mantenimiento > 0
                else "Sin costes"
            ),
            delta_color="inverse",
        )

    st.markdown("---")

    col_d1, col_d2 = st.columns(2)
    with col_d1:
        with st.container(border=True):
            st.markdown("#### 📐 Ficha Técnica")
            st.write(
                f"**Talla:** {garment['talla'] if 'talla' in garment.keys() and garment['talla'] else 'N/A'}"
            )
            st.write(
                f"**Categoría:** {garment['categoria'] if 'categoria' in garment.keys() and garment['categoria'] else 'N/A'}"
            )
            if "color" in garment.keys():
                st.write(
                    f"**Color / Estilo:** {garment['color'] if garment['color'] else 'N/A'}"
                )

    with col_d2:
        with st.container(border=True):
            st.markdown("#### 📝 Estado Físico y Notas")
            st.write(
                f"**Observaciones:** {garment['nota_estado'] if 'nota_estado' in garment.keys() and garment['nota_estado'] else 'Sin observaciones registradas.'}"
            )
            if "fecha_registro" in garment.keys():
                st.write(f"**Fecha de Alta:** {garment['fecha_registro']}")


def _ensure_prendas_fecha_subida() -> None:
    if st.session_state.get("prendas_fecha_subida_checked"):
        return
    st.session_state["prendas_fecha_subida_checked"] = True


def render_catalog() -> None:
    st.subheader("Catálogo de Colección")
    _ensure_prendas_fecha_subida()

    st.markdown(
        """
        <style>
        div[data-testid="stImage"] {
            display: flex;
            justify-content: center;
            align-items: center;
            background-color: #f8f9fa;
            border-radius: 8px;
            overflow: hidden;
        }
        div[data-testid="stImage"] img {
            width: 100% !important;
            height: 260px;
            object-fit: contain;
            border-radius: 8px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    garments = fetch_all(
        """
        SELECT
            id,
            sku,
            nombre,
            categoria,
            ocasion,
            marca,
            talla,
            color,
            tela,
            precio_alquiler_cop,
            estado,
            nota_estado,
            foto_url
        FROM prendas
        ORDER BY id DESC
        """
    )

    flash = st.session_state.pop("catalog_status_flash", None)
    if flash:
        st.success(flash)

    total_prendas = len(garments)
    total_disp = sum(1 for g in garments if g["estado"] == "Disponible")
    total_alq = sum(1 for g in garments if g["estado"] == "Alquilado")
    total_arr = sum(1 for g in garments if g["estado"] == "En Arreglos")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Colección Total", total_prendas)
    m2.metric("Disponibles", total_disp)
    m3.metric("En Alquiler", total_alq)
    m4.metric("En Taller", total_arr)

    st.markdown("---")

    search_col, sort_col, view_col = st.columns([2, 1.3, 1.5])
    search_text = search_col.text_input(
        "Buscar pieza",
        placeholder="SKU, nombre, color, marca o tela...",
        key="catalog_search_text",
    ).strip().lower()

    sort_option = sort_col.selectbox(
        "Ordenar por",
        [
            "Ingreso: Más recientes",
            "Ingreso: Más antiguas",
            "Nombre (A - Z)",
            "SKU (Ascendente)",
            "Tarifa base (Mayor a menor)",
        ],
        key="catalog_sort_by",
    )

    view_mode = view_col.radio(
        "Visualización",
        ["Galería", "Listado Técnico", "Por Ocasión"],
        horizontal=True,
        key="catalog_view_mode",
    )

    occasion_col, category_col, status_col, size_col = st.columns(4)
    occasions = sorted({row["ocasion"] or "Sin indicar" for row in garments})
    categories = sorted({row["categoria"] for row in garments})
    sizes = sorted({row["talla"] for row in garments})

    selected_occasion = occasion_col.selectbox(
        "Ocasión", ["Todas"] + occasions, key="catalog_occasion"
    )
    selected_category = category_col.selectbox(
        "Categoría", ["Todas"] + categories, key="catalog_category"
    )
    selected_status = status_col.selectbox(
        "Disponibilidad", ["Todos"] + STATUSES, key="catalog_status"
    )
    selected_size = size_col.selectbox(
        "Talla", ["Todas"] + sizes, key="catalog_size"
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
        and (
            not search_text
            or search_text
            in (
                f"{row['sku']} {row['nombre']} {row['color']} "
                f"{row['marca'] if 'marca' in row.keys() and row['marca'] else ''} "
                f"{row['tela'] if 'tela' in row.keys() and row['tela'] else ''}"
            ).lower()
        )
    ]

    if sort_option == "Ingreso: Más recientes":
        filtered.sort(key=lambda r: r["id"], reverse=True)
    elif sort_option == "Ingreso: Más antiguas":
        filtered.sort(key=lambda r: r["id"], reverse=False)
    elif sort_option == "Nombre (A - Z)":
        filtered.sort(key=lambda r: (r["nombre"] or "").lower())
    elif sort_option == "SKU (Ascendente)":
        filtered.sort(key=lambda r: (r["sku"] or "").lower())
    elif sort_option == "Tarifa base (Mayor a menor)":
        filtered.sort(key=lambda r: r["precio_alquiler_cop"] or 0, reverse=True)

    if not filtered:
        st.info("No hay piezas que coincidan con los criterios seleccionados.")
        return

    if view_mode == "Por Ocasión":
        st.caption(f"Mostrando {len(filtered)} piezas agrupadas por ocasión.")
        grouped: dict[str, list] = {}
        for row in filtered:
            ev = row["ocasion"] or "Sin indicar"
            grouped.setdefault(ev, []).append(row)

        for event_name in sorted(grouped.keys()):
            items = grouped[event_name]
            disp_ev = sum(1 for i in items if i["estado"] == "Disponible")
            alq_ev = sum(1 for i in items if i["estado"] == "Alquilado")
            with st.expander(
                f"{event_name} — {len(items)} pieza(s) · {disp_ev} disponibles · {alq_ev} en alquiler",
                expanded=True,
            ):
                df_ev = pd.DataFrame(
                    [
                        {
                            "SKU": i["sku"],
                            "Pieza": i["nombre"],
                            "Categoría": i["categoria"],
                            "Talla": i["talla"],
                            "Color": i["color"] or "-",
                            "Estado": STATUS_BADGES.get(i["estado"], i["estado"]),
                            "Tarifa Base": money_cop(i["precio_alquiler_cop"]),
                            "Ingreso": (
                                i["fecha_subida"]
                                if "fecha_subida" in i.keys() and i["fecha_subida"]
                                else f"Reg. #{i['id']}"
                            ),
                        }
                        for i in items
                    ]
                )
                st.dataframe(df_ev, use_container_width=True, hide_index=True)
        return

    pag_col1, pag_col2, pag_col3 = st.columns([1.2, 1.5, 2])
    page_size = pag_col1.selectbox(
        "Piezas por página",
        [15, 20, 24, 30],
        index=1,
        key="catalog_page_size",
    )

    total_filtered = len(filtered)
    total_pages = max(1, (total_filtered + page_size - 1) // page_size)

    if "catalog_current_page" not in st.session_state:
        st.session_state["catalog_current_page"] = 1
    if st.session_state["catalog_current_page"] > total_pages:
        st.session_state["catalog_current_page"] = total_pages

    current_page = pag_col2.number_input(
        f"Página (de {total_pages})",
        min_value=1,
        max_value=total_pages,
        value=st.session_state["catalog_current_page"],
        step=1,
        key="catalog_page_input",
    )
    st.session_state["catalog_current_page"] = int(current_page)

    start_idx = (current_page - 1) * page_size
    end_idx = min(start_idx + page_size, total_filtered)
    page_items = filtered[start_idx:end_idx]

    pag_col3.markdown(
        f"<div style='padding-top: 28px;'>Mostrando <b>{start_idx + 1}–{end_idx}</b> de <b>{total_filtered}</b> piezas</div>",
        unsafe_allow_html=True,
    )

    if view_mode == "Listado Técnico":
        df_table = pd.DataFrame(
            [
                {
                    "SKU": g["sku"],
                    "Pieza": g["nombre"],
                    "Ocasión": g["ocasion"] or "Sin indicar",
                    "Categoría": g["categoria"],
                    "Talla": g["talla"],
                    "Color": g["color"] or "-",
                    "Estado": STATUS_BADGES.get(g["estado"], g["estado"]),
                    "Tarifa Base": money_cop(g["precio_alquiler_cop"]),
                    "Ingreso": (
                        g["fecha_subida"]
                        if "fecha_subida" in g.keys() and g["fecha_subida"]
                        else f"Reg. #{g['id']}"
                    ),
                }
                for g in page_items
            ]
        )
        st.dataframe(df_table, use_container_width=True, hide_index=True)

    else:
        is_admin_cat = st.session_state.get("auth_user", {}).get("rol") == "admin"
        page_ids = [int(g["id"]) for g in page_items]
        cat_stats_map, cat_active_map, cat_alq_map, cat_arr_map = {}, {}, {}, {}

        if page_ids:
            ph = ",".join(["?"] * len(page_ids))

            if is_admin_cat:
                for r in fetch_all(
                    f"""
                    SELECT
                        prenda_id,
                        COUNT(*) AS rental_count,
                        COALESCE(SUM(monto_cobrado_cop), 0) AS total_recaudado
                    FROM alquileres
                    WHERE prenda_id IN ({ph})
                    GROUP BY prenda_id
                    """,
                    tuple(page_ids),
                ):
                    cat_stats_map[int(r["prenda_id"])] = r

            r_ids = [int(g["id"]) for g in page_items if g["estado"] == "Alquilado"]
            if r_ids:
                rph = ",".join(["?"] * len(r_ids))
                for r in fetch_all(
                    f"""
                    SELECT DISTINCT ON (a.prenda_id)
                        a.prenda_id,
                        c.nombre AS cliente,
                        c.documento AS cedula,
                        c.telefono,
                        a.fecha_inicio,
                        a.fecha_fin,
                        a.monto_cobrado_cop,
                        a.notas AS detalles_piezas
                    FROM alquileres a
                    LEFT JOIN clientes c ON c.id = a.cliente_id
                    WHERE a.prenda_id IN ({rph}) AND a.estado_alquiler = 'Activo'
                    ORDER BY a.prenda_id, a.id DESC
                    """,
                    tuple(r_ids),
                ):
                    cat_active_map[int(r["prenda_id"])] = r

            if is_admin_cat:
                for r in fetch_all(
                    f"""
                    SELECT
                        a.prenda_id,
                        c.nombre AS cliente,
                        c.documento AS cedula,
                        a.fecha_inicio,
                        a.fecha_fin,
                        a.monto_cobrado_cop,
                        a.estado_alquiler AS estado
                    FROM alquileres a
                    LEFT JOIN clientes c ON c.id = a.cliente_id
                    WHERE a.prenda_id IN ({ph})
                    ORDER BY a.prenda_id, a.id DESC
                    """,
                    tuple(page_ids),
                ):
                    cat_alq_map.setdefault(int(r["prenda_id"]), []).append(r)

                for r in fetch_all(
                    f"""
                    SELECT *
                    FROM mantenimientos
                    WHERE prenda_id IN ({ph})
                    ORDER BY prenda_id, id DESC
                    """,
                    tuple(page_ids),
                ):
                    cat_arr_map.setdefault(int(r["prenda_id"]), []).append(r)

        for start in range(0, len(page_items), 3):
            columns = st.columns(3)
            for column, garment in zip(columns, page_items[start : start + 3]):
                with column:
                    with st.container(border=True):
                        photo = resolve_local_photo(garment["foto_url"])
                        if photo:
                            st.image(str(photo), use_container_width=True)
                        else:
                            st.markdown(
                                "<div style='height: 260px; background-color: #f8f9fa; border-radius: 8px; display: flex; align-items: center; justify-content: center; color: #888; font-size: 13px;'>Sin fotografía</div>",
                                unsafe_allow_html=True,
                            )

                        st.markdown(f"#### {garment['nombre']}")
                        st.caption(
                            f"**{garment['sku']}** · {garment['categoria']} · {garment['ocasion'] or 'General'}"
                        )
                        st.markdown(
                            f"{STATUS_BADGES.get(str(garment.get('estado') or '').strip(), 'No Disponible')} · "
                            f"**{money_cop(garment['precio_alquiler_cop'])}**"
                        )
                        st.write(
                            f"**Talla:** {garment['talla']} · **Color:** {garment['color'] or 'No indicado'}"
                        )

                        if garment["estado"] == "Alquilado":
                            with st.expander("Reserva en curso"):
                                rental = cat_active_map.get(int(garment["id"]))
                                if rental:
                                    st.write(
                                        f"**Cliente:** {rental['cliente']} ({rental['cedula'] or 'S/D'})  \n"
                                        f"**Teléfono:** {rental['telefono'] or 'No indicado'}  \n"
                                        f"**Salida:** {rental['fecha_inicio']} → **Devolución:** {rental['fecha_fin']}  \n"
                                        + (
                                            f"**Importe:** {money_cop(rental['monto_cobrado_cop'])}  \n"
                                            if is_admin_cat
                                            else ""
                                        )
                                        + f"**Complementos:** {rental['detalles_piezas'] or 'Ninguno'}"
                                    )
                                else:
                                    st.info("Sin reserva activa asociada.")

                        if is_admin_cat:
                            with st.expander("Ficha técnica e historial"):
                                fecha_tag = (
                                    garment["fecha_subida"]
                                    if "fecha_subida" in garment.keys() and garment["fecha_subida"]
                                    else f"#{garment['id']}"
                                )
                                marca_val = (
                                    garment["marca"]
                                    if "marca" in garment.keys() and garment["marca"]
                                    else "No indicada"
                                )
                                tela_val = (
                                    garment["tela"]
                                    if "tela" in garment.keys() and garment["tela"]
                                    else "No indicada"
                                )
                                st.write(
                                    f"**Marca:** {marca_val} · **Tela / composición:** {tela_val}  \n"
                                    f"**Ingreso:** {fecha_tag}  \n"
                                    f"**Observaciones:** {garment['nota_estado'] or 'Sin observaciones'}"
                                )

                                garment_id = garment["id"]
                                precio_base = garment["precio_alquiler_cop"] or 0.0
                                sr = cat_stats_map.get(int(garment_id), {})
                                rental_count = int(sr.get("rental_count", 0))
                                total_recaudado = float(sr.get("total_recaudado", 0.0))

                                arr_list = cat_arr_map.get(int(garment_id), [])
                                arreglos_count = len(arr_list)
                                gasto_mantenimiento = float(
                                    sum(int(m.get("costo_cop") or 0) for m in arr_list)
                                )

                                if st.button(
                                    "Ampliar ficha de pieza",
                                    key=f"btn_modal_{garment_id}",
                                    use_container_width=True,
                                ):
                                    ver_ficha_completa_dialog(
                                        garment,
                                        garment_id,
                                        precio_base,
                                        total_recaudado,
                                        rental_count,
                                        arreglos_count,
                                        gasto_mantenimiento,
                                    )

                                st.markdown("---")
                                hist_subtab_key = f"hist_subtab_{garment_id}"
                                alq_label = f"Alquileres ({rental_count})"
                                arr_label = f"Arreglos ({arreglos_count})"

                                prev_choice = st.session_state.get(hist_subtab_key)
                                if prev_choice:
                                    if prev_choice.startswith("Arreglos"):
                                        st.session_state[hist_subtab_key] = arr_label
                                    else:
                                        st.session_state[hist_subtab_key] = alq_label

                                selected_hist = st.radio(
                                    "Historial de la pieza",
                                    [alq_label, arr_label],
                                    key=hist_subtab_key,
                                    horizontal=True,
                                    label_visibility="collapsed",
                                )

                                if selected_hist == alq_label:
                                    alq_rows = cat_alq_map.get(int(garment_id), [])
                                    if not alq_rows:
                                        st.caption("Sin alquileres registrados para esta pieza.")
                                    else:
                                        busq_alq = st.text_input(
                                            "Buscar por cliente o documento",
                                            placeholder="Nombre o cédula...",
                                            key=f"search_hist_alq_{garment_id}",
                                        ).strip().lower()

                                        if busq_alq:
                                            alq_rows = [
                                                r
                                                for r in alq_rows
                                                if busq_alq
                                                in f"{r['cliente']} {r['cedula'] or ''}".lower()
                                            ]

                                        if not alq_rows:
                                            st.caption("Sin coincidencias para esa búsqueda.")
                                        else:
                                            per_page_hist = 5
                                            tot_p_alq = max(
                                                1, (len(alq_rows) + per_page_hist - 1) // per_page_hist
                                            )
                                            p_key_alq = f"page_hist_alq_{garment_id}"
                                            if p_key_alq not in st.session_state:
                                                st.session_state[p_key_alq] = 1
                                            if st.session_state[p_key_alq] > tot_p_alq:
                                                st.session_state[p_key_alq] = tot_p_alq

                                            cur_p_alq = st.session_state[p_key_alq]
                                            s_alq = (cur_p_alq - 1) * per_page_hist
                                            e_alq = min(s_alq + per_page_hist, len(alq_rows))

                                            df_alq = pd.DataFrame(
                                                [
                                                    {
                                                        "Cliente": r["cliente"],
                                                        "Salida": r["fecha_inicio"],
                                                        "Devolución": r["fecha_fin"],
                                                        "Importe": money_cop(r["monto_cobrado_cop"]),
                                                        "Estado": (
                                                            "🟢 Activo"
                                                            if r["estado"] == "Activo"
                                                            else "Devuelto"
                                                        ),
                                                    }
                                                    for r in alq_rows[s_alq:e_alq]
                                                ]
                                            )
                                            st.dataframe(
                                                df_alq, use_container_width=True, hide_index=True
                                            )

                                            if tot_p_alq > 1:
                                                pa1, pa2, pa3 = st.columns([1, 1.4, 1])
                                                if pa1.button(
                                                    "←",
                                                    disabled=(cur_p_alq <= 1),
                                                    key=f"prev_alq_{garment_id}",
                                                    use_container_width=True,
                                                ):
                                                    st.session_state[p_key_alq] = cur_p_alq - 1
                                                    st.rerun()
                                                pa2.caption(f"Pág. {cur_p_alq} de {tot_p_alq}")
                                                if pa3.button(
                                                    "→",
                                                    disabled=(cur_p_alq >= tot_p_alq),
                                                    key=f"next_alq_{garment_id}",
                                                    use_container_width=True,
                                                ):
                                                    st.session_state[p_key_alq] = cur_p_alq + 1
                                                    st.rerun()

                                elif selected_hist == arr_label:
                                    arr_rows = cat_arr_map.get(int(garment_id), [])
                                    if not arr_rows:
                                        st.caption("Sin arreglos ni intervenciones registradas.")
                                    else:
                                        per_page_arr = 5
                                        tot_p_arr = max(
                                            1, (len(arr_rows) + per_page_arr - 1) // per_page_arr
                                        )
                                        p_key_arr = f"page_hist_arr_{garment_id}"
                                        if p_key_arr not in st.session_state:
                                            st.session_state[p_key_arr] = 1
                                        if st.session_state[p_key_arr] > tot_p_arr:
                                            st.session_state[p_key_arr] = tot_p_arr

                                        cur_p_arr = st.session_state[p_key_arr]
                                        s_arr = (cur_p_arr - 1) * per_page_arr
                                        e_arr = min(s_arr + per_page_arr, len(arr_rows))

                                        cols_arr = set(arr_rows[0].keys())
                                        df_arr = pd.DataFrame(
                                            [
                                                {
                                                    "Fecha": (
                                                        r["fecha"]
                                                        if "fecha" in cols_arr and r["fecha"]
                                                        else "-"
                                                    ),
                                                    "Tipo": (
                                                        r["tipo"]
                                                        if "tipo" in cols_arr and r["tipo"]
                                                        else "Ajuste"
                                                    ),
                                                    "Detalle": (
                                                        r["descripcion"]
                                                        if "descripcion" in cols_arr and r["descripcion"]
                                                        else "-"
                                                    ),
                                                    "Costo": money_cop(
                                                        r["costo_cop"] if "costo_cop" in cols_arr else 0
                                                    ),
                                                }
                                                for r in arr_rows[s_arr:e_arr]
                                            ]
                                        )
                                        st.dataframe(
                                            df_arr, use_container_width=True, hide_index=True
                                        )

                                        if tot_p_arr > 1:
                                            pr1, pr2, pr3 = st.columns([1, 1.4, 1])
                                            if pr1.button(
                                                "←",
                                                disabled=(cur_p_arr <= 1),
                                                key=f"prev_arr_{garment_id}",
                                                use_container_width=True,
                                            ):
                                                st.session_state[p_key_arr] = cur_p_arr - 1
                                                st.rerun()
                                            pr2.caption(f"Pág. {cur_p_arr} de {tot_p_arr}")
                                            if pr3.button(
                                                "→",
                                                disabled=(cur_p_arr >= tot_p_arr),
                                                key=f"next_arr_{garment_id}",
                                                use_container_width=True,
                                            ):
                                                st.session_state[p_key_arr] = cur_p_arr + 1
                                                st.rerun()

                        with st.expander("Actualizar disponibilidad"):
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
                                "Nuevo estado",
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
                                    "Confirmo recepción de la pieza",
                                    key=confirm_key,
                                )
                            elif target_status == "Alquilado" and garment["estado"] != "Alquilado":
                                st.caption("Para alquilarla, regístrala en «Nuevo Alquiler».")

                            if st.button(
                                "Aplicar cambio",
                                key=f"apply_status_{garment['id']}",
                                disabled=target_status == "Alquilado" and garment["estado"] != "Alquilado",
                                use_container_width=True,
                            ):
                                if target_status == garment["estado"]:
                                    st.info("La pieza ya se encuentra en ese estado.")
                                elif leaving_rented_state and not confirmed_return:
                                    st.error("Confirma primero la recepción de la pieza.")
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

    if total_pages > 1:
        st.markdown("---")
        nav1, nav2, nav3 = st.columns([1, 2, 1])
        if nav1.button("Anterior", disabled=(current_page <= 1), key="prev_page_btn"):
            st.session_state["catalog_current_page"] = current_page - 1
            st.rerun()
        nav2.markdown(
            f"<div style='text-align: center; padding-top: 6px;'>Página <b>{current_page}</b> de <b>{total_pages}</b></div>",
            unsafe_allow_html=True,
        )
        if nav3.button("Siguiente", disabled=(current_page >= total_pages), key="next_page_btn"):
            st.session_state["catalog_current_page"] = current_page + 1
            st.rerun()


def render_garment_registration() -> None:
    st.subheader("Registrar prenda")
    _ensure_prendas_fecha_subida()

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

    eventos_atelier = list(
        dict.fromkeys(
            list(OCCASIONS)
            + ["Boda", "15 Años", "Gala", "Coctel", "Grado", "Etiqueta / Traje"]
        )
    )
    occasion = second.selectbox(
        "Tipo de evento / ocasión", eventos_atelier, key="new_garment_occasion"
    )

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
        duplicate = fetch_one(
            "SELECT id FROM prendas WHERE LOWER(sku) = LOWER(?)", (sku.strip(),)
        )
        if duplicate:
            st.error("Ese SKU ya existe. Usa la opción de edición para sustituir la foto.")
            return
        photo_path = ""
        try:
            if uploaded_photo is not None:
                photo_path = save_uploaded_photo(sku, uploaded_photo)
            fecha_hoy = date.today().isoformat()
            with db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO prendas (
                        sku, nombre, categoria, ocasion, marca, talla, color, tela,
                        costo_produccion_cop, precio_alquiler_cop, estado,
                        nota_estado, foto_url, fecha_subida
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        fecha_hoy,
                    ),
                )


            st.success("Prenda guardada.")
            st.session_state["reset_new_garment_form"] = True
            st.rerun()
        except psycopg2.IntegrityError:
            delete_unused_photo(photo_path)
            st.error("No se pudo guardar: el SKU ya está registrado.")
        except (OSError, ValueError) as error:
            delete_unused_photo(photo_path)
            st.error(f"No se pudo guardar la foto: {error}")

    garments = fetch_all("SELECT * FROM prendas ORDER BY nombre")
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
            int(selected.get("costo_produccion_cop") or 0),
        )
    with edit_price_col_2:
        edit_base_price = cop_input(
            "Precio base de alquiler (COP)",
            f"edit_base_price_{selected['id']}",
            int(selected.get("precio_alquiler_cop") or 0),
        )
    garment_id = selected["id"]
    left, right = st.columns(2)
    st.text_input("SKU", value=selected["sku"], disabled=True, key=f"edit_sku_{garment_id}")
    edit_name = left.text_input(
        "Nombre", value=selected["nombre"], key=f"edit_name_{garment_id}"
    )
    category_index = (
        CATEGORIES.index(selected["categoria"]) if selected["categoria"] in CATEGORIES else 0
    )
    edit_category = right.selectbox(
        "Categoría", CATEGORIES, index=category_index, key=f"edit_category_{garment_id}"
    )
    current_occasion = selected["ocasion"] or "Sin indicar"
    occasion_index = (
        eventos_atelier.index(current_occasion) if current_occasion in eventos_atelier else 0
    )
    edit_occasion = right.selectbox(
        "Tipo de evento / ocasión",
        eventos_atelier,
        index=occasion_index,
        key=f"edit_occasion_{garment_id}",
    )
    edit_brand = left.text_input(
        "Marca", value=selected.get("marca") or "", key=f"edit_brand_{garment_id}"
    )
    edit_size = right.text_input(
        "Talla", value=selected["talla"], key=f"edit_size_{garment_id}"
    )
    edit_color = left.text_input(
        "Color", value=selected["color"], key=f"edit_color_{garment_id}"
    )
    edit_fabric = right.text_input(
        "Tela / composición", value=selected.get("tela") or "", key=f"edit_fabric_{garment_id}"
    )
    edit_note = st.text_area(
        "Nota técnica / estado físico",
        value=selected.get("nota_estado") or "",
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
        previous_photo = selected["foto_url"]
        new_photo = previous_photo
        try:
            if replacement_photo is not None:
                new_photo = save_uploaded_photo(selected["sku"], replacement_photo)
            with db_connection() as connection:
                connection.execute(
                    """
                    UPDATE prendas
                    SET nombre=?, categoria=?, ocasion=?, marca=?, talla=?, color=?, tela=?,
                        costo_produccion_cop=?, precio_alquiler_cop=?, nota_estado=?, foto_url=?
                    WHERE id=?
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
                        selected["id"],
                    ),
                )


            if previous_photo and previous_photo != new_photo:
                delete_unused_photo(previous_photo)
            st.success("Cambios guardados.")
            st.rerun()
        except (psycopg2.IntegrityError, OSError, ValueError) as error:
            if replacement_photo is not None and new_photo != previous_photo:
                delete_unused_photo(new_photo)
            st.error(f"No se pudieron guardar los cambios: {error}")

    st.markdown("---")
    st.markdown("#### 🗑️ Eliminar prenda")
    st.caption(
        "Disponible para equipo y administrador. Si la prenda tiene un alquiler activo, ciérralo primero."
    )
    active_del = active_rental_for_garment(int(selected["id"]))
    if active_del:
        st.warning(
            f"No se puede eliminar «{selected['sku']} · {selected['nombre']}» porque tiene un alquiler activo."
        )
    else:
        confirm_del_g = st.checkbox(
            f"Confirmo que deseo eliminar permanentemente «{selected['sku']} · {selected['nombre']}»",
            key=f"confirm_del_garment_{selected['id']}",
        )
        if st.button(
            "Eliminar prenda",
            key=f"btn_del_garment_{selected['id']}",
            disabled=not confirm_del_g,
        ):
            try:
                with db_connection() as connection:
                    connection.execute("DELETE FROM alquileres WHERE prenda_id = ?", (int(selected["id"]),))
                    connection.execute("DELETE FROM mantenimientos WHERE prenda_id = ?", (int(selected["id"]),))
                    connection.execute("DELETE FROM prendas WHERE id = ?", (int(selected["id"]),))
                if previous_photo:
                    delete_unused_photo(previous_photo)
                st.success(f"Prenda «{selected['sku']} · {selected['nombre']}» eliminada.")
                st.rerun()
            except psycopg2.Error as error:
                st.error(f"No se pudo eliminar la prenda: {error}")


def _format_client_measurements(client_row: dict | None) -> str:
    if not client_row:
        return "Sin medidas registradas"
    items = []
    if client_row.get("cintura_cm") is not None and float(client_row["cintura_cm"]) > 0:
        items.append(f"Cintura: {float(client_row['cintura_cm']):g} cm")
    if (
        client_row.get("largo_pantalon_cm") is not None
        and float(client_row["largo_pantalon_cm"]) > 0
    ):
        items.append(f"Largo pant.: {float(client_row['largo_pantalon_cm']):g} cm")
    if (
        client_row.get("largo_manga_cm") is not None
        and float(client_row["largo_manga_cm"]) > 0
    ):
        items.append(f"Largo manga: {float(client_row['largo_manga_cm']):g} cm")
    return " · ".join(items) if items else "Sin medidas registradas"


def render_rental_registration() -> None:
    st.subheader("Nuevo alquiler")

    if st.session_state.pop("clear_rental_cedula", False):
        st.session_state["rental_customer_id"] = ""

    flash = st.session_state.pop("rental_flash", None)
    if flash:
        st.success(f"✅ {flash}")

    available = fetch_all(
        """
        SELECT * FROM prendas
        WHERE COALESCE(estado, '') NOT IN ('Baja', 'Inactivo', 'Mantenimiento')
        ORDER BY nombre
        """
    )
    if not available:
        st.info("No hay prendas disponibles para alquilar.")
        return

    st.caption("👤 **1. Identificación del Cliente**")
    customer_id = st.text_input(
        "Cédula / Documento *",
        key="rental_customer_id",
        placeholder="Escribe la cédula y presiona Enter para buscar...",
    )
    clean_cedula = customer_id.strip()

    existing_client = None
    default_name = ""
    default_phone = ""
    default_cintura = 0.0
    default_pantalon = 0.0
    default_manga = 0.0

    if clean_cedula:
        existing_client = fetch_one(
            """
            SELECT id, nombre, telefono, notas, cintura_cm, largo_pantalon_cm, largo_manga_cm
            FROM clientes
            WHERE documento = ?
            """,
            (clean_cedula,),
        )
        if existing_client:
            default_name = existing_client["nombre"]
            default_phone = existing_client["telefono"]
            default_cintura = (
                float(existing_client["cintura_cm"])
                if existing_client.get("cintura_cm") is not None
                else 0.0
            )
            default_pantalon = (
                float(existing_client["largo_pantalon_cm"])
                if existing_client.get("largo_pantalon_cm") is not None
                else 0.0
            )
            default_manga = (
                float(existing_client["largo_manga_cm"])
                if existing_client.get("largo_manga_cm") is not None
                else 0.0
            )
            medidas_txt = _format_client_measurements(existing_client)
            st.success(
                f"🟢 Cliente encontrado: **{existing_client['nombre']}** "
                f"({existing_client['notas'] or 'Sin notas'}) · 📏 {medidas_txt}"
            )
        else:
            st.info("ℹ️ Cédula nueva. Completa nombre, teléfono y medidas (si aplica) abajo.")

    st.markdown("---")
    st.caption("👗 **2. Detalles del Alquiler**")

    options = {garment_label(row): row for row in available}
    selected_label = st.selectbox(
        "Prenda *",
        list(options),
        key="rental_selected_garment_label",
    )
    selected_garment = options[selected_label]

    active_ranges = fetch_all(
        """
        SELECT fecha_inicio, fecha_fin, estado_alquiler
        FROM alquileres
        WHERE prenda_id = ?
          AND estado_alquiler = 'Activo'
        ORDER BY fecha_inicio ASC
        """,
        (selected_garment["id"],),
    )
    active_count = len(active_ranges)

    hist_row = fetch_one(
        """
        SELECT COUNT(*) AS total_hist
        FROM alquileres
        WHERE prenda_id = ?
          AND COALESCE(estado_alquiler, '') != 'Cancelado'
        """,
        (selected_garment["id"],),
    )
    total_hist = int((hist_row or {}).get("total_hist") or 0)

    st.caption(
        f"📊 Alquileres activos comprometidos: **{active_count} / 3** "
        f"· Histórico total: **{total_hist}**"
    )
    if active_count >= 3:
        st.warning(
            f"⚠️ Esta prenda ya tiene **{active_count} alquileres activos** comprometidos en distintas fechas. "
            "Ten precaución con los tiempos de devolución, tintorería y ajustes antes de confirmar otro."
        )

    if active_ranges:
        rangos_str = ", ".join(
            f"{r['fecha_inicio']} al {r['fecha_fin']}" for r in active_ranges
        )
        st.info(
            f"📅 Fechas ocupadas actualmente: **{rangos_str}**. "
            "Puedes alquilarla en fechas posteriores o anteriores sin cruce."
        )

    form_key = f"form_nuevo_alquiler_{clean_cedula or 'vacio'}_{selected_garment['id']}"
    with st.form(form_key, clear_on_submit=False):
        currency_col, amount_col = st.columns(2)
        currency = currency_col.selectbox(
            "Divisa de cobro",
            list(CURRENCY_RATES_COP),
            key="rental_currency_select",
        )
        origin_amount = money_input(
            f"Monto cobrado ({currency}) *",
            key=f"rental_origin_amount_{currency}",
            currency=currency,
            default_value=0.0,
            container=amount_col,
        )

        custom_rate = st.number_input(
            "Tasa de conversión a COP",
            min_value=1,
            value=int(CURRENCY_RATES_COP[currency]),
            step=50,
            disabled=(currency == "COP"),
            key=f"rental_rate_{currency}",
        )
        
        rate = 1 if currency == "COP" else int(custom_rate)
        preview_cop = int(round((origin_amount or 0) * rate))
        st.caption(
            f"💵 Reflejo automático en COP: **{money_cop(preview_cop)}** · "
            f"Tasas base: 1 USD = COP {format_miles_es(CURRENCY_RATES_COP['USD'])} · "
            f"1 EUR = COP {format_miles_es(CURRENCY_RATES_COP['EUR'])}."
        )

        customer = st.text_input("Nombre del Cliente *", value=default_name)
        customer_phone = st.text_input("Teléfono / WhatsApp *", value=default_phone)

        st.markdown("**📏 Medidas de referencia del cliente (cm)**")
        m1, m2, m3 = st.columns(3)
        cintura_input = m1.number_input(
            "Cintura (cm)", min_value=0.0, max_value=250.0, value=default_cintura, step=0.5
        )
        pantalon_input = m2.number_input(
            "Largo pantalón (cm)", min_value=0.0, max_value=200.0, value=default_pantalon, step=0.5
        )
        manga_input = m3.number_input(
            "Largo manga (cm)", min_value=0.0, max_value=150.0, value=default_manga, step=0.5
        )

        first, second = st.columns(2)
        start_date = first.date_input("Fecha de salida / entrega *", value=date.today())
        end_date = second.date_input("Fecha prevista de devolución *", value=date.today())

        has_fitting_date = st.checkbox(
        "Programar día de prueba",
        value=False,
        key="rental_has_fitting_date",
    )
    fitting_date = (
        st.date_input(
            "Fecha de prueba de prenda",
            value=date.today(),
            key="rental_fitting_date",
        )
        if has_fitting_date
        else None
    )

    with st.form("form_nuevo_alquiler", clear_on_submit=False):
        currency_col, amount_col = st.columns(2)
        currency = currency_col.selectbox("Divisa de cobro", list(CURRENCY_RATES_COP))

        if st.session_state.get("_last_rental_currency") != currency:
            st.session_state["_last_rental_currency"] = currency
            st.session_state["rental_origin_amount_input"] = ""
            st.session_state["rental_rate_input"] = int(CURRENCY_RATES_COP[currency])

        origin_amount = money_input(
            f"Monto cobrado ({currency}) *",
            key="rental_origin_amount_input",
            currency=currency,
            default_value=0.0,
            container=amount_col,
        )

        custom_rate = st.number_input(
            "Tasa de conversión a COP",
            min_value=1,
            value=int(CURRENCY_RATES_COP[currency]),
            step=50,
            disabled=(currency == "COP"),
            key="rental_rate_input",
        )

        rate = 1 if currency == "COP" else int(custom_rate)
        preview_cop = int(round((origin_amount or 0) * rate))
        st.caption(
            f"💵 Reflejo automático en COP: **{money_cop(preview_cop)}** · "
            f"Tasas base: 1 USD = COP {format_miles_es(CURRENCY_RATES_COP['USD'])} · "
            f"1 EUR = COP {format_miles_es(CURRENCY_RATES_COP['EUR'])}."
        )

        customer = st.text_input("Nombre del Cliente *", value=default_name)
        customer_phone = st.text_input("Teléfono / WhatsApp *", value=default_phone)

        st.markdown("**📏 Medidas de referencia del cliente (cm)**")
        m1, m2, m3 = st.columns(3)
        cintura_input = m1.number_input(
            "Cintura (cm)", min_value=0.0, max_value=250.0, value=default_cintura, step=0.5
        )
        pantalon_input = m2.number_input(
            "Largo pantalón (cm)", min_value=0.0, max_value=200.0, value=default_pantalon, step=0.5
        )
        manga_input = m3.number_input(
            "Largo manga (cm)", min_value=0.0, max_value=150.0, value=default_manga, step=0.5
        )

        first, second = st.columns(2)
        start_date = first.date_input("Fecha de salida / entrega *", value=date.today())
        end_date = second.date_input("Fecha prevista de devolución *", value=date.today())

        details = st.text_area("Piezas o accesorios incluidos")

        st.markdown("**💳 Pago y depósito del alquiler**")
        pay_col1, pay_col2 = st.columns(2)
        medio_pago_sel = pay_col1.selectbox(
            "Medio de pago",
            ["Efectivo", "Transferencia", "Nequi", "Daviplata", "Tarjeta", "Otro"],
            key="rental_medio_pago",
        )
        default_dep_val = (
            int(selected_garment.get("deposito_cop") or 0)
            if isinstance(selected_garment, dict)
            else 0
        )
        deposito_cobrado_input = pay_col2.number_input(
            "Depósito cobrado (COP)",
            min_value=0,
            step=10000,
            value=default_dep_val,
            key="rental_deposito_cobrado",
        )

        submitted = st.form_submit_button("Confirmar alquiler", type="primary")

    if submitted:
        amount_cop = int(round((origin_amount or 0) * rate))
        clean_name = customer.strip()
        clean_phone = customer_phone.strip()

        if not clean_cedula:
            st.error("⚠️ Debes escribir la cédula del cliente arriba antes de confirmar.")
        elif not clean_name or not clean_phone:
            st.error("⚠️ Completa el nombre y el teléfono del cliente.")
        elif amount_cop <= 0:
            st.error("⚠️ El monto cobrado debe ser mayor a 0.")
        elif end_date < start_date:
            st.error("⚠️ La fecha de devolución no puede ser anterior a la fecha de entrega.")
        else:
            garment = selected_garment
            overlap = fetch_one(
                """
                SELECT id, fecha_inicio, fecha_fin FROM alquileres
                WHERE prenda_id = ? AND estado_alquiler = 'Activo'
                  AND fecha_inicio <= ? AND fecha_fin >= ?
                LIMIT 1
                """,
                (garment["id"], end_date.isoformat(), start_date.isoformat()),
            )
            if overlap:
                st.error(
                    f"⚠️ La prenda ya tiene un alquiler activo del {overlap['fecha_inicio']} "
                    f"al {overlap['fecha_fin']} que cruza esas fechas."
                )
            else:
                try:
                    cintura_db = float(cintura_input) if cintura_input > 0 else None
                    pantalon_db = float(pantalon_input) if pantalon_input > 0 else None
                    manga_db = float(manga_input) if manga_input > 0 else None

                    estado_dep_inicial = (
                        "Retenido" if int(deposito_cobrado_input or 0) > 0 else "Sin depósito"
                    )

                    with db_connection() as connection:
                        if existing_client:
                            client_id_final = existing_client["id"]
                            connection.execute(
                                """
                                UPDATE clientes
                                SET nombre = ?,
                                    telefono = ?,
                                    cintura_cm = COALESCE(?, cintura_cm),
                                    largo_pantalon_cm = COALESCE(?, largo_pantalon_cm),
                                    largo_manga_cm = COALESCE(?, largo_manga_cm)
                                WHERE id = ?
                                """,
                                (
                                    clean_name,
                                    clean_phone,
                                    cintura_db,
                                    pantalon_db,
                                    manga_db,
                                    client_id_final,
                                ),
                            )
                        else:
                            cursor = connection.execute(
                                """
                                INSERT INTO clientes (
                                    nombre, documento, telefono, notas,
                                    cintura_cm, largo_pantalon_cm, largo_manga_cm
                                )
                                VALUES (?, ?, ?, '', ?, ?, ?)
                                """,
                                (
                                    clean_name,
                                    clean_cedula,
                                    clean_phone,
                                    cintura_db,
                                    pantalon_db,
                                    manga_db,
                                ),
                            )
                            client_id_final = cursor.lastrowid

                        user_actual = st.session_state.get("auth_user", {}).get("username", "admin")
                        nota_completa = details.strip()
                        if currency != "COP":
                            nota_completa = (
                                f"[{money_origin(float(origin_amount), currency)}] {nota_completa}".strip()
                            )
                        if medio_pago_sel:
                            tag_pago = f"[Pago: {medio_pago_sel}]"
                            if tag_pago not in nota_completa:
                                nota_completa = f"{tag_pago} {nota_completa}".strip()

                        connection.execute(
                            """
                            INSERT INTO alquileres (
                                prenda_id, cliente_id,
                                fecha_inicio, fecha_fin, fecha_prueba, monto_cobrado_cop,
                                deposito_cobrado_cop, estado_deposito, nota_deposito,
                                medio_pago, estado_alquiler, notas, registrado_por
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'Activo', ?, ?)
                            """,
                            (
                                garment["id"],
                                client_id_final,
                                start_date.isoformat(),
                                end_date.isoformat(),
                                fitting_date.isoformat() if fitting_date else None,
                                amount_cop,
                                int(deposito_cobrado_input or 0),
                                estado_dep_inicial,
                                medio_pago_sel,
                                nota_completa,
                                user_actual,
                            ),
                        )

                        hoy_iso = date.today().isoformat()
                        if start_date.isoformat() <= hoy_iso <= end_date.isoformat():
                            connection.execute(
                                "UPDATE prendas SET estado = 'Alquilado' WHERE id = ?",
                                (garment["id"],),
                            )

                    st.session_state["clear_rental_cedula"] = True
                    st.session_state["rental_flash"] = (
                        f"Alquiler registrado para {clean_name} ({garment['nombre']}) por {money_cop(amount_cop)}."
                    )
                    st.rerun()
                except Exception as error:
                    st.error(f"Error en la base de datos: {error}")


def _fmt_medidas_resumen(c: dict) -> str:
    partes = []
    if c.get("cintura_cm"):
        partes.append(f"Cint: {float(c['cintura_cm']):g} cm")
    if c.get("largo_pantalon_cm"):
        partes.append(f"Pant: {float(c['largo_pantalon_cm']):g} cm")
    if c.get("largo_manga_cm"):
        partes.append(f"Manga: {float(c['largo_manga_cm']):g} cm")
    if partes:
        return " · ".join(partes)
    return c.get("notas_legacy") or "—"


def render_clients() -> None:
    st.header("👥 Gestión de Clientes · Vista 360°")
    st.caption(
        "Administra tu base de clientes, medidas de referencia, valor generado e historial de alquileres."
    )

    flash = st.session_state.pop("clients_flash", None)
    if flash:
        st.success(flash)

    clientes_raw = fetch_all(
        """
        SELECT
            c.id,
            c.nombre,
            c.documento AS cedula,
            c.telefono,
            c.notas AS notas_legacy,
            c.cintura_cm,
            c.largo_pantalon_cm,
            c.largo_manga_cm,
            c.creado_en AS fecha_registro,
            COUNT(a.id) AS total_alquileres,
            COALESCE(SUM(a.monto_cobrado_cop), 0) AS total_gastado_cop,
            COALESCE(SUM(CASE WHEN a.estado_alquiler = 'Activo' THEN 1 ELSE 0 END), 0) AS alquileres_activos,
            MAX(a.fecha_inicio) AS ultima_visita
        FROM clientes c
        LEFT JOIN alquileres a ON a.cliente_id = c.id
        GROUP BY c.id
        ORDER BY total_gastado_cop DESC, c.id DESC
        """
    )

    total_clientes = len(clientes_raw)
    activos_list = [c for c in clientes_raw if (c["alquileres_activos"] or 0) > 0]
    recurrentes_list = [c for c in clientes_raw if (c["total_alquileres"] or 0) >= 2]
    ingreso_clientes = sum(int(c["total_gastado_cop"] or 0) for c in clientes_raw)

    m1, m2, m3 = st.columns(3)
    m1.metric("Total Clientes", total_clientes)
    m2.metric("🟢 Con Alquiler Activo", len(activos_list))
    m3.metric("🔁 Recurrentes (2+)", len(recurrentes_list))

    auth_user = st.session_state.get("auth_user") or {}
    is_admin = str(auth_user.get("rol", "")).strip().lower() == "admin"

    expander_label = (
        "🔍 Ampliar detalle: activos, recurrentes y facturación"
        if is_admin
        else "🔍 Ampliar detalle: activos y recurrentes"
    )
    with st.expander(expander_label, expanded=False):
        if is_admin:
            st.markdown(
                f"**Clientes registrados:** {total_clientes} &nbsp;·&nbsp; "
                f"**Facturación acumulada:** {money_cop(ingreso_clientes)}"
            )
        else:
            st.markdown(f"**Clientes registrados:** {total_clientes}")

        col_activos, col_recurrentes = st.columns(2)

        with col_activos:
            st.markdown(f"**🟢 Con alquiler activo ahora ({len(activos_list)})**")
            if not activos_list:
                st.caption("No hay clientes con prendas activas en este momento.")
            else:
                filas_activos = []
                for c in activos_list:
                    fila = {
                        "Cliente": c["nombre"],
                        "Teléfono": c["telefono"] or "—",
                        "Prendas activas": int(c["alquileres_activos"] or 0),
                    }
                    if is_admin:
                        fila["Total histórico"] = money_cop(int(c["total_gastado_cop"] or 0))
                    filas_activos.append(fila)
                st.dataframe(filas_activos, use_container_width=True, hide_index=True)

        with col_recurrentes:
            st.markdown(f"**🔁 Clientes recurrentes ({len(recurrentes_list)})**")
            if not recurrentes_list:
                st.caption("Aún no hay clientes con 2 o más alquileres.")
            else:
                filas_recurrentes = []
                for c in recurrentes_list:
                    fila = {
                        "Cliente": c["nombre"],
                        "Teléfono": c["telefono"] or "—",
                        "Medidas": _fmt_medidas_resumen(c),
                        "Alquileres": int(c["total_alquileres"] or 0),
                    }
                    if is_admin:
                        fila["Total invertido"] = money_cop(int(c["total_gastado_cop"] or 0))
                    filas_recurrentes.append(fila)
                st.dataframe(filas_recurrentes, use_container_width=True, hide_index=True)

    with st.expander("➕ Registrar Nuevo Cliente", expanded=False):
        with st.form("form_nuevo_cliente", clear_on_submit=True):
            c1, c2 = st.columns(2)
            nombre = c1.text_input("Nombre completo *")
            cedula = c2.text_input("Cédula / Documento *")
            telefono = c1.text_input("Teléfono / WhatsApp")
            notas_extra = c2.text_input("Notas / Referencia adicional (opcional)")

            st.markdown("**📏 Medidas de referencia (cm)**")
            mc1, mc2, mc3 = st.columns(3)
            cintura_cm = mc1.number_input(
                "Cintura (cm)", min_value=0.0, max_value=250.0, value=0.0, step=0.5
            )
            largo_pantalon_cm = mc2.number_input(
                "Largo de pantalón (cm)", min_value=0.0, max_value=200.0, value=0.0, step=0.5
            )
            largo_manga_cm = mc3.number_input(
                "Largo de manga (cm)", min_value=0.0, max_value=150.0, value=0.0, step=0.5
            )

            submitted = st.form_submit_button("💾 Guardar Cliente", type="primary")

            if submitted:
                if not nombre.strip() or not cedula.strip():
                    st.error("El nombre y la cédula son obligatorios.")
                else:
                    try:
                        cintura_db = float(cintura_cm) if cintura_cm > 0 else None
                        pantalon_db = (
                            float(largo_pantalon_cm) if largo_pantalon_cm > 0 else None
                        )
                        manga_db = float(largo_manga_cm) if largo_manga_cm > 0 else None

                        with db_connection() as conn:
                            conn.execute(
                                """
                                INSERT INTO clientes (
                                    nombre, documento, telefono, notas,
                                    cintura_cm, largo_pantalon_cm, largo_manga_cm
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    nombre.strip(),
                                    cedula.strip(),
                                    telefono.strip(),
                                    notas_extra.strip(),
                                    cintura_db,
                                    pantalon_db,
                                    manga_db,
                                ),
                            )
                        st.session_state["clients_flash"] = (
                            f"Cliente «{nombre.strip()}» registrado con éxito."
                        )
                        st.rerun()
                    except psycopg2.IntegrityError:
                        st.warning(
                            "⚠️ Ya existe un cliente registrado con esa Cédula / Documento."
                        )
                    except Exception as error:
                        st.error(f"Error al guardar: {error}")

    st.subheader("📋 Directorio de Clientes")

    f_col1, f_col2 = st.columns([2.5, 1.2])
    busqueda = f_col1.text_input(
        "🔍 Buscar cliente",
        placeholder="Escribe nombre, cédula o teléfono...",
        key="search_cliente",
    ).strip().lower()

    filtro_tipo = f_col2.selectbox(
        "Filtrar listado",
        [
            "Todos",
            "🟢 Con alquiler activo",
            "🔁 Recurrentes (2+ alquileres)",
            "🆕 Sin alquileres aún",
        ],
        key="filter_cliente_tipo",
    )

    filtrados = []
    for c in clientes_raw:
        activos = c["alquileres_activos"] or 0
        tot_alq = c["total_alquileres"] or 0

        if filtro_tipo == "🟢 Con alquiler activo" and activos == 0:
            continue
        if filtro_tipo == "🔁 Recurrentes (2+ alquileres)" and tot_alq < 2:
            continue
        if filtro_tipo == "🆕 Sin alquileres aún" and tot_alq > 0:
            continue

        if busqueda:
            searchable = f"{c['nombre']} {c['cedula']} {c['telefono']}".lower()
            if busqueda not in searchable:
                continue

        filtrados.append(c)

    if not filtrados:
        st.info("No hay clientes que coincidan con los filtros aplicados.")
        return

    page_size = 20
    total_pages = max(1, (len(filtrados) + page_size - 1) // page_size)
    if "clients_current_page" not in st.session_state:
        st.session_state["clients_current_page"] = 1
    if st.session_state["clients_current_page"] > total_pages:
        st.session_state["clients_current_page"] = total_pages

    p_col1, p_col2 = st.columns([1, 3])
    current_page = p_col1.number_input(
        f"Página (de {total_pages})",
        min_value=1,
        max_value=total_pages,
        value=st.session_state["clients_current_page"],
        step=1,
        key="clients_page_input",
    )
    st.session_state["clients_current_page"] = int(current_page)
    start_idx = (current_page - 1) * page_size
    end_idx = min(start_idx + page_size, len(filtrados))
    p_col2.markdown(
        f"<div style='padding-top: 30px;'>Mostrando <b>{start_idx + 1}–{end_idx}</b> de <b>{len(filtrados)}</b> cliente(s)</div>",
        unsafe_allow_html=True,
    )
    page_clients = filtrados[start_idx:end_idx]
    client_ids = [int(c["id"]) for c in page_clients if c.get("id") is not None]
    historial_por_cliente: dict[int, list[dict]] = {}

    if client_ids:
        placeholders = ",".join(["?"] * len(client_ids))
        rentals_page = fetch_all(
            f"""
            SELECT
                a.cliente_id,
                p.sku AS "SKU",
                p.nombre AS "Prenda",
                p.ocasion AS "Evento",
                a.fecha_inicio AS "Salida",
                a.fecha_fin AS "Devolucion",
                a.monto_cobrado_cop AS "Monto_COP",
                a.estado_alquiler AS "Estado"
            FROM alquileres a
            JOIN prendas p ON a.prenda_id = p.id
            WHERE a.cliente_id IN ({placeholders})
            ORDER BY a.id DESC
            """,
            tuple(client_ids),
        )
        for item in rentals_page:
            historial_por_cliente.setdefault(int(item["cliente_id"]), []).append(item)

    for c in page_clients:
        c_id = c["id"]
        c_nombre = c["nombre"]
        c_cedula = c["cedula"]
        c_telefono = c["telefono"]
        c_notas = c["notas_legacy"] or ""
        c_cintura = float(c["cintura_cm"]) if c.get("cintura_cm") is not None else 0.0
        c_pantalon = (
            float(c["largo_pantalon_cm"]) if c.get("largo_pantalon_cm") is not None else 0.0
        )
        c_manga = (
            float(c["largo_manga_cm"]) if c.get("largo_manga_cm") is not None else 0.0
        )
        c_fecha = c["fecha_registro"]
        tot_alq = c["total_alquileres"] or 0
        tot_gastado = int(c["total_gastado_cop"] or 0)
        activos = c["alquileres_activos"] or 0
        ultima = c["ultima_visita"] or "Sin visitas"
        ticket_promedio = int(round(tot_gastado / tot_alq)) if tot_alq > 0 else 0

        estado_tag = "🟢 Activo" if activos > 0 else "⚪ Sin activos"
        medidas_tag = _fmt_medidas_resumen(c)
        header_label = (
            f"👤 {c_nombre}  ·  CC: {c_cedula}  ·  "
            f"Tel: {c_telefono or 'N/A'}  ·  📏 {medidas_tag}  ·  {tot_alq} alq.  ·  {estado_tag}"
        )

        with st.expander(header_label, expanded=False):
            if is_admin:
                with st.popover(
                    "💰 Ver total invertido y métricas financieras", use_container_width=True
                ):
                    st.markdown(f"#### Resumen financiero · {c_nombre}")
                    m_col1, m_col2 = st.columns(2)
                    m_col1.metric("💰 Total Invertido en el Atelier", money_cop(tot_gastado))
                    m_col2.metric("📊 Ticket Promedio por Alquiler", money_cop(ticket_promedio))

                    m_col3, m_col4 = st.columns(2)
                    m_col3.metric("🔄 Total Alquileres", f"{tot_alq} ({activos} activo/s)")
                    m_col4.metric("📅 Última Visita", str(ultima) if ultima else "Sin visitas")
            else:
                st.caption(
                    f"🔄 Total alquileres: **{tot_alq}** ({activos} activo/s) · 📅 Última visita: **{ultima}**"
                )

            st.markdown("---")

            d1, d2, d3 = st.columns([1.1, 1.3, 1.4])
            d1.text_input("Cédula", value=c_cedula, disabled=True, key=f"view_cc_{c_id}")
            new_phone = d2.text_input(
                "Teléfono / WhatsApp",
                value=c_telefono or "",
                key=f"edit_client_phone_{c_id}",
            )
            new_notas = d3.text_input(
                "Notas / Referencia",
                value=c_notas,
                key=f"edit_client_notes_{c_id}",
            )

            st.markdown("**📏 Medidas de referencia (cm)**")
            em1, em2, em3, em4 = st.columns([1, 1, 1, 0.9])
            new_cintura = em1.number_input(
                "Cintura (cm)",
                min_value=0.0,
                max_value=250.0,
                value=c_cintura,
                step=0.5,
                key=f"edit_cintura_{c_id}",
            )
            new_pantalon = em2.number_input(
                "Largo pantalón (cm)",
                min_value=0.0,
                max_value=200.0,
                value=c_pantalon,
                step=0.5,
                key=f"edit_pantalon_{c_id}",
            )
            new_manga = em3.number_input(
                "Largo manga (cm)",
                min_value=0.0,
                max_value=150.0,
                value=c_manga,
                step=0.5,
                key=f"edit_manga_{c_id}",
            )
            em4.markdown("<div style='padding-top: 28px;'></div>", unsafe_allow_html=True)
            if em4.button(
                "💾 Guardar",
                key=f"save_client_edit_{c_id}",
                use_container_width=True,
            ):
                try:
                    cintura_db = float(new_cintura) if new_cintura > 0 else None
                    pantalon_db = float(new_pantalon) if new_pantalon > 0 else None
                    manga_db = float(new_manga) if new_manga > 0 else None

                    with db_connection() as conn:
                        conn.execute(
                            """
                            UPDATE clientes
                            SET telefono = ?,
                                notas = ?,
                                cintura_cm = ?,
                                largo_pantalon_cm = ?,
                                largo_manga_cm = ?
                            WHERE id = ?
                            """,
                            (
                                new_phone.strip(),
                                new_notas.strip(),
                                cintura_db,
                                pantalon_db,
                                manga_db,
                                c_id,
                            ),
                        )
                    st.session_state["clients_flash"] = (
                        f"Datos y medidas de «{c_nombre}» actualizados."
                    )
                    st.rerun()
                except psycopg2.Error as error:
                    st.error(f"No se pudo actualizar: {error}")

            st.caption(f"Cliente registrado desde: **{c_fecha}**")

            historial = historial_por_cliente.get(int(c_id), [])

            if historial:
                st.markdown("**👗 Prendas alquiladas**")
                df_hist = pd.DataFrame(
                    [
                        {
                            "SKU": h["SKU"],
                            "Prenda": h["Prenda"],
                            "Evento": h["Evento"] or "Sin indicar",
                            "Salida": h["Salida"],
                            "Devolución": h["Devolucion"],
                            "Cobrado": money_cop(h["Monto_COP"]),
                            "Estado": (
                                "🟢 Activo" if h["Estado"] == "Activo" else "⚪ Devuelto"
                            ),
                        }
                        for h in historial
                    ]
                )
                st.dataframe(df_hist, use_container_width=True, hide_index=True)
            else:
                st.info("Este cliente todavía no tiene alquileres registrados.")

            st.markdown("---")
            if (c["alquileres_activos"] or 0) > 0:
                st.warning(
                    "No se puede eliminar este cliente mientras tenga alquileres activos."
                )
            else:
                confirm_del_c = st.checkbox(
                    f"Confirmo eliminar al cliente «{c_nombre}»",
                    key=f"confirm_del_client_{c_id}",
                )
                if st.button(
                    "Eliminar cliente",
                    key=f"btn_del_client_{c_id}",
                    disabled=not confirm_del_c,
                ):
                    try:
                        with db_connection() as connection:
                            connection.execute("DELETE FROM alquileres WHERE cliente_id = ?", (int(c_id),))
                            connection.execute("DELETE FROM clientes WHERE id = ?", (int(c_id),))
                        st.session_state["clients_flash"] = f"Cliente «{c_nombre}» eliminado."
                        st.rerun()
                    except psycopg2.Error as error:
                        st.error(f"No se pudo eliminar el cliente: {error}")

def render_maintenance() -> None:
    st.subheader("Arreglos y estado")
    flash = st.session_state.pop("maintenance_flash", None)
    if flash:
        st.success(flash)
    garments = fetch_all(
        "SELECT * FROM prendas WHERE estado != 'Alquilado' ORDER BY nombre"
    )
    if not garments:
        st.info("No hay prendas disponibles para registrar arreglos.")
        return

    options = {garment_label(row): row for row in garments}
    selected_label = st.selectbox("Prenda", list(options), key="maintenance_garment")
    garment = options[selected_label]
    garment_id = garment["id"]

    nota_actual = (
        garment["nota_estado"].strip()
        if garment["nota_estado"]
        else "Sin observaciones previas."
    )
    st.caption(f"**Estado actual:** {garment['estado']} · **Nota física:** {nota_actual}")

    cost_key = f"maintenance_cost_{garment_id}"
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

    col_cost, col_type, col_date = st.columns([2, 2, 1])
    with col_cost:
        cost = cop_input("Costo del mantenimiento (COP)", cost_key)
    with col_type:
        maintenance_type = st.selectbox(
            "Tipo de gasto",
            MAINTENANCE_TYPES,
            key=f"maintenance_type_{garment_id}",
        )
    with col_date:
        maintenance_date = st.date_input(
            "Fecha",
            value=date.today(),
            key=f"maintenance_date_{garment_id}",
        )

    col_desc, col_note = st.columns(2)
    with col_desc:
        description = st.text_area(
            "Descripción del arreglo o servicio",
            placeholder="Ej.: Ajuste de bastilla y limpieza en seco",
            key=f"maintenance_description_{garment_id}",
        )
    with col_note:
        note = st.text_area(
            "Actualizar nota física (opcional)",
            placeholder="Déjalo vacío para conservar la nota actual",
            key=f"maintenance_note_{garment_id}",
        )

    default_status_idx = (
        NON_RENTAL_STATUSES.index(garment["estado"])
        if garment["estado"] in NON_RENTAL_STATUSES
        else 0
    )
    target_status = st.selectbox(
        "Estado después del trabajo",
        NON_RENTAL_STATUSES,
        index=default_status_idx,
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
        if (
            int(cost) == 0
            and not description.strip()
            and target_status == garment["estado"]
        ):
            st.warning(
                "Indica un costo, una descripción o cambia el estado antes de guardar."
            )
            return
        try:
            with db_connection() as connection:
                connection.execute(
                    """
                    INSERT INTO mantenimientos (prenda_id, tipo, costo_cop, fecha, descripcion)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        garment_id,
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
                    (target_status, note.strip(), note.strip(), garment_id),
                )
            st.session_state[f"reset_maintenance_{garment_id}"] = True
            st.session_state["maintenance_flash"] = (
                "Gasto registrado y estado actualizado."
            )
            st.rerun()
        except psycopg2.IntegrityError as error:
            st.error(f"No se pudo guardar el mantenimiento: {error}")

    st.divider()
    history = fetch_all(
        """
        SELECT m.fecha, p.sku, p.nombre AS prenda, m.tipo, m.costo_cop, m.descripcion
        FROM mantenimientos m
        JOIN prendas p ON p.id = m.prenda_id
        ORDER BY m.fecha DESC, m.id DESC
        """
    )

    total_mantenimiento = sum(int(row["costo_cop"] or 0) for row in history)
    head_left, head_right = st.columns([3, 1])
    head_left.markdown("#### Historial de arreglos")
    head_right.caption(f"Total acumulado: **{money_cop(total_mantenimiento)}**")

    if history:
        page_size = 10
        total_pages = max(1, (len(history) + page_size - 1) // page_size)
        page_key = "maintenance_history_page"
        current_page = min(max(1, st.session_state.get(page_key, 1)), total_pages)
        start = (current_page - 1) * page_size
        page_rows = history[start : start + page_size]

        data = [
            {
                "Fecha": row["fecha"],
                "SKU": row["sku"],
                "Prenda": row["prenda"],
                "Tipo": row["tipo"],
                "Costo (COP)": money_cop(row["costo_cop"]),
                "Descripción": row["descripcion"] or "—",
            }
            for row in page_rows
        ]
        st.dataframe(pd.DataFrame(data), use_container_width=True, hide_index=True)

        if total_pages > 1:
            nav_prev, nav_info, nav_next = st.columns([1, 2, 1])
            if nav_prev.button(
                "← Anterior", disabled=current_page <= 1, key="maint_prev"
            ):
                st.session_state[page_key] = current_page - 1
                st.rerun()
            nav_info.markdown(
                f"<div style='text-align:center; padding-top:6px;'>Página {current_page} de {total_pages}</div>",
                unsafe_allow_html=True,
            )
            if nav_next.button(
                "Siguiente →", disabled=current_page >= total_pages, key="maint_next"
            ):
                st.session_state[page_key] = current_page + 1
                st.rerun()
    else:
        st.info("Aún no hay gastos de mantenimiento.")


def _parse_date_value(raw_val) -> date:
    if isinstance(raw_val, datetime):
        return raw_val.date()
    if isinstance(raw_val, date):
        return raw_val
    if isinstance(raw_val, str) and raw_val.strip():
        return date.fromisoformat(raw_val.strip()[:10])
    return date.today()


def render_active_rentals() -> None:
    st.subheader("Alquileres activos")
    flash = st.session_state.pop("return_flash", None)
    if flash:
        st.success(flash)

    active_rentals = fetch_all(
        """
        SELECT
            a.id AS rental_id,
            c.nombre AS cliente,
            c.documento AS cedula,
            c.telefono AS telefono,
            a.fecha_inicio,
            a.fecha_fin,
            a.fecha_prueba,
            a.monto_cobrado_cop,
            a.deposito_cobrado_cop,
            a.estado_deposito,
            a.nota_deposito,
            a.notas AS detalles_piezas,
            p.id AS garment_id,
            p.sku,
            p.nombre AS prenda,
            p.talla,
            p.color
        FROM alquileres a
        JOIN prendas p ON p.id = a.prenda_id
        LEFT JOIN clientes c ON c.id = a.cliente_id
        WHERE a.estado_alquiler = 'Activo'
        ORDER BY a.fecha_fin ASC, a.id ASC
        """
    )

    if not active_rentals:
        st.info("No hay alquileres activos.")
        return

    today = date.today()
    entregas_hoy = []
    pruebas_proximas = []

    for r in active_rentals:
        due_d = _parse_date_value(r.get("fecha_fin"))
        if (due_d - today).days == 0:
            entregas_hoy.append(r)

        if r.get("fecha_prueba"):
            fit_d = _parse_date_value(r.get("fecha_prueba"))
            diff_fit = (fit_d - today).days
            if 0 <= diff_fit <= 2:
                pruebas_proximas.append((r, diff_fit))

    if entregas_hoy:
        nombres_hoy = ", ".join(
            f"{r['sku']} · {r['prenda']} ({r['cliente'] or 'Cliente'})" for r in entregas_hoy
        )
        st.warning(
            f"📦 **Entregas / devoluciones programadas para HOY ({len(entregas_hoy)}):** {nombres_hoy}"
        )

    if pruebas_proximas:
        pruebas_txt = ", ".join(
            f"{r['sku']} · {r['prenda']} ({'hoy' if d == 0 else f'en {d} día(s)'})"
            for r, d in pruebas_proximas
        )
        st.info(f"👗 **Días de prueba próximos:** {pruebas_txt}")

    search_col, filter_col = st.columns([2, 1])
    search_query = search_col.text_input(
        "Buscar alquiler activo",
        placeholder="Filtrar por cliente, cédula, SKU o prenda...",
        key="active_rentals_search",
    ).strip().lower()

    urgency_filter = filter_col.selectbox(
        "Filtrar por estado",
        ["Todos", "🔴 Retrasados", "🟡 Devuelven hoy", "🟢 A tiempo"],
        key="active_rentals_urgency",
    )

    filtered_rentals = []
    for rental in active_rentals:
        due_date = _parse_date_value(rental.get("fecha_fin"))
        days_remaining = (due_date - today).days

        if urgency_filter == "🔴 Retrasados" and days_remaining >= 0:
            continue
        if urgency_filter == "🟡 Devuelven hoy" and days_remaining != 0:
            continue
        if urgency_filter == "🟢 A tiempo" and days_remaining <= 0:
            continue

        if search_query:
            searchable = (
                f"{rental['cliente']} {rental['cedula']} "
                f"{rental['sku']} {rental['prenda']}"
            ).lower()
            if search_query not in searchable:
                continue

        filtered_rentals.append((rental, days_remaining))

    st.caption(
        f"Mostrando **{len(filtered_rentals)}** de **{len(active_rentals)}** alquiler(es) activo(s)."
    )

    if not filtered_rentals:
        st.warning("Ningún alquiler activo coincide con los filtros aplicados.")
        return

    deposit_states = [
        "Retenido",
        "Devuelto al cliente",
        "Aplicado al alquiler",
        "Sin depósito",
    ]

    for rental, days_remaining in filtered_rentals:
        with st.container(border=True):
            st.markdown(f"### {rental['sku']} · {rental['prenda']}")
            st.caption(
                f"Talla {rental['talla']} · {rental['color'] or 'Color no indicado'}"
            )

            if days_remaining > 0:
                st.success(f"🟢 A tiempo · Devuelve en {days_remaining} día(s)")
            elif days_remaining == 0:
                st.warning("🟡 Devuelve hoy")
            else:
                st.error(f"🔴 Retrasado · {abs(days_remaining)} día(s) de mora")

            if rental.get("fecha_prueba"):
                fit_d = _parse_date_value(rental["fecha_prueba"])
                diff_fit = (fit_d - today).days
                if 0 <= diff_fit <= 2:
                    st.info(
                        f"👗 **Prueba programada:** {rental['fecha_prueba']} "
                        f"({'¡Es hoy!' if diff_fit == 0 else f'Faltan {diff_fit} día(s)'})"
                    )
                else:
                    st.caption(f"👗 Fecha de prueba: {rental['fecha_prueba']}")

            dep_actual = rental.get("estado_deposito") or (
                "Retenido" if int(rental.get("deposito_cobrado_cop") or 0) > 0 else "Sin depósito"
            )
            nota_dep_actual = rental.get("nota_deposito") or ""

            st.write(
                f"**Cliente:** {rental['cliente'] or 'Sin cliente'}  \n"
                f"**Cédula:** {rental['cedula'] or 'No indicada'}  \n"
                f"**Teléfono:** {rental['telefono'] or 'No indicado'}  \n"
                f"**Salida:** {rental['fecha_inicio']} · "
                f"**Devolución prevista:** {rental['fecha_fin']}  \n"
                f"**Precio cobrado:** {money_cop(rental['monto_cobrado_cop'])} · "
                f"**Depósito:** {money_cop(rental['deposito_cobrado_cop'] or 0)} ({dep_actual})  \n"
                f"**Comentario depósito:** {nota_dep_actual or 'Sin comentario'}  \n"
                f"**Piezas / notas:** {rental['detalles_piezas'] or 'Ninguna indicada'}"
            )

            with st.expander("💰 Gestionar depósito y comentario libre"):
                d_col1, d_col2, d_col3 = st.columns([1.2, 2, 0.8])
                dep_idx = deposit_states.index(dep_actual) if dep_actual in deposit_states else 0
                new_dep_state = d_col1.selectbox(
                    "Estado del depósito",
                    deposit_states,
                    index=dep_idx,
                    key=f"dep_state_{rental['rental_id']}",
                )
                new_dep_note = d_col2.text_input(
                    "Comentario libre sobre el depósito",
                    value=nota_dep_actual,
                    placeholder="Ej: Se retiene por mancha leve / Abono acordado...",
                    key=f"dep_note_{rental['rental_id']}",
                )
                d_col3.markdown("<div style='padding-top: 28px;'></div>", unsafe_allow_html=True)
                if d_col3.button("Guardar", key=f"save_dep_{rental['rental_id']}", use_container_width=True):
                    try:
                        with db_connection() as connection:
                            connection.execute(
                                """
                                UPDATE alquileres
                                SET estado_deposito = ?, nota_deposito = ?
                                WHERE id = ?
                                """,
                                (new_dep_state, new_dep_note.strip(), rental["rental_id"]),
                            )
                        st.session_state["return_flash"] = (
                            f"Depósito actualizado para {rental['sku']} ({new_dep_state})."
                        )
                        st.rerun()
                    except Exception as error:
                        st.error(f"No se pudo guardar el depósito: {error}")

            col_status, col_dep, col_note = st.columns([1, 1, 2])
            target_status = col_status.selectbox(
                "Estado al recibir",
                ["Disponible", "En Arreglos"],
                key=f"return_status_{rental['rental_id']}",
            )
            deposit_action = col_dep.selectbox(
                "Depósito",
                ["Devuelto al cliente", "Retenido por novedad/daño", "Sin depósito"],
                key=f"return_deposit_{rental['rental_id']}",
            )
            return_note = col_note.text_input(
                "Nota de recepción (opcional)",
                value=nota_dep_actual,
                placeholder="Ej: Sin novedad / Requiere tintorería...",
                key=f"return_note_{rental['rental_id']}",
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
                    final_dep_estado = (
                        "Devuelto al cliente"
                        if deposit_action == "Devuelto al cliente"
                        else ("Retenido" if deposit_action == "Retenido por novedad/daño" else "Sin depósito")
                    )
                    nota_recepcion = f"[Depósito: {deposit_action}] {return_note}".strip()
                    with db_connection() as connection:
                        connection.execute(
                            """
                            UPDATE alquileres
                            SET estado_deposito = ?, nota_deposito = ?
                            WHERE id = ?
                            """,
                            (final_dep_estado, return_note.strip(), rental["rental_id"]),
                        )
                    record_rental_return(
                        rental["rental_id"], target_status, nota_recepcion
                    )
                    st.session_state["return_flash"] = (
                        f"Devolución registrada ({rental['sku']} · {rental['prenda']}); "
                        f"estado cambiado a «{target_status}»."
                    )
                    st.rerun()
                except (ValueError, psycopg2.Error, Exception) as error:
                    st.error(str(error))


def _build_financial_excel_bytes(
    df_periodos: pd.DataFrame,
    df_prendas: pd.DataFrame,
    df_ocasiones: pd.DataFrame,
    df_mantenimiento: pd.DataFrame,
) -> tuple[bytes, str, str]:
    """Genera un archivo Excel (.xlsx) con 4 hojas para análisis externo."""
    try:
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            df_periodos.to_excel(writer, sheet_name="Resumen_Periodos", index=False)
            df_prendas.to_excel(writer, sheet_name="Rentabilidad_Prendas", index=False)
            df_ocasiones.to_excel(writer, sheet_name="Ocasiones_Categorias", index=False)
            df_mantenimiento.to_excel(writer, sheet_name="Mantenimiento", index=False)
        return (
            buffer.getvalue(),
            f"finanzas_atelier_{date.today().isoformat()}.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
    except ImportError:
        return (
            df_prendas.to_csv(index=False).encode("utf-8-sig"),
            f"finanzas_atelier_{date.today().isoformat()}.csv",
            "text/csv",
        )


def render_financial_report() -> None:
    st.subheader("Rentabilidad y finanzas")

    rows = fetch_all(
        """
        SELECT
            p.id,
            p.sku,
            p.nombre,
            p.categoria,
            p.ocasion,
            p.estado,
            p.costo_produccion_cop,
            COALESCE(a_stats.ingresos_cop, 0) AS ingresos_cop,
            COALESCE(m_stats.gastos_cop, 0) AS gastos_cop,
            COALESCE(a_stats.alquileres, 0) AS alquileres
        FROM prendas p
        LEFT JOIN (
            SELECT
                prenda_id,
                COALESCE(SUM(monto_cobrado_cop), 0) AS ingresos_cop,
                COUNT(*) AS alquileres
            FROM alquileres
            GROUP BY prenda_id
        ) a_stats ON a_stats.prenda_id = p.id
        LEFT JOIN (
            SELECT
                prenda_id,
                COALESCE(SUM(costo_cop), 0) AS gastos_cop
            FROM mantenimientos
            GROUP BY prenda_id
        ) m_stats ON m_stats.prenda_id = p.id
        ORDER BY p.nombre
        """
    )

    if not rows:
        st.info("Los resultados aparecerán cuando registres prendas y movimientos.")
        return

    investment = sum(int(row["costo_produccion_cop"] or 0) for row in rows)
    income = sum(int(row["ingresos_cop"] or 0) for row in rows)
    expenses = sum(int(row["gastos_cop"] or 0) for row in rows)
    flujo_operativo = income - expenses
    net_profit = income - investment - expenses
    prendas_amortizadas = sum(
        1
        for row in rows
        if (int(row["ingresos_cop"] or 0) - int(row["gastos_cop"] or 0))
        >= int(row["costo_produccion_cop"] or 0)
        and int(row["costo_produccion_cop"] or 0) > 0
    )

    with st.expander(
        "🔍 Resumen financiero completo (ingresos, inversión y ganancia neta)",
        expanded=True,
    ):
        d1, d2, d3 = st.columns(3)
        with d1:
            st.caption("Ingresos brutos por alquiler")
            st.markdown(f"**{money_cop(income)}**")
            st.caption("Inversión en compra / producción")
            st.markdown(f"**{money_cop(investment)}**")
        with d2:
            st.caption("Gastos totales de mantenimiento")
            st.markdown(f"**{money_cop(expenses)}**")
            st.caption("Flujo operativo (Ingresos - Arreglos)")
            st.markdown(f"**{money_cop(flujo_operativo)}**")
        with d3:
            st.caption("Ganancia neta tras recuperar inversión")
            st.markdown(f"**{money_cop(net_profit)}**")
            st.caption("Prendas que ya pagaron su costo")
            st.markdown(f"**{prendas_amortizadas} de {len(rows)} prendas**")

    st.markdown("---")

    st.markdown("#### 📅 Contabilidad por periodo")
    rentals_dates = fetch_all(
        "SELECT fecha_inicio AS fecha, monto_cobrado_cop AS monto FROM alquileres WHERE fecha_inicio IS NOT NULL"
    )
    maint_dates = fetch_all(
        "SELECT fecha, costo_cop AS monto FROM mantenimientos WHERE fecha IS NOT NULL"
    )

    granularidad = st.radio(
        "Agrupar movimientos por:",
        ["Mensual", "Trimestral", "Anual"],
        horizontal=True,
        key="finance_period_granularity",
    )

    def _period_key(fecha_str: str, mode: str) -> str:
        clean = str(fecha_str)[:10]
        year = clean[:4]
        month = int(clean[5:7]) if len(clean) >= 7 and clean[5:7].isdigit() else 1
        if mode == "Mensual":
            return f"{year}-{month:02d}"
        if mode == "Trimestral":
            quarter = (month - 1) // 3 + 1
            return f"{year}-T{quarter}"
        return year

    period_buckets: dict[str, dict[str, int]] = {}
    for r in rentals_dates:
        pk = _period_key(r["fecha"], granularidad)
        bucket = period_buckets.setdefault(pk, {"alquileres": 0, "ingresos": 0, "gastos": 0})
        bucket["alquileres"] += 1
        bucket["ingresos"] += int(r["monto"] or 0)

    for m in maint_dates:
        pk = _period_key(m["fecha"], granularidad)
        bucket = period_buckets.setdefault(pk, {"alquileres": 0, "ingresos": 0, "gastos": 0})
        bucket["gastos"] += int(m["monto"] or 0)

    period_rows_raw = []
    for pk in sorted(period_buckets.keys(), reverse=True):
        b = period_buckets[pk]
        neto_periodo = b["ingresos"] - b["gastos"]
        period_rows_raw.append(
            {
                "Periodo": pk,
                "Alquileres": b["alquileres"],
                "Ingresos_COP": b["ingresos"],
                "Mantenimiento_COP": b["gastos"],
                "Resultado_Neto_COP": neto_periodo,
            }
        )

    if period_rows_raw:
        df_periodos_display = pd.DataFrame(
            [
                {
                    "Periodo": r["Periodo"],
                    "Alquileres": r["Alquileres"],
                    "Ingresos": money_cop(r["Ingresos_COP"]),
                    "Mantenimiento": money_cop(r["Mantenimiento_COP"]),
                    "Resultado neto": money_cop(r["Resultado_Neto_COP"]),
                }
                for r in period_rows_raw
            ]
        )
        st.dataframe(df_periodos_display, use_container_width=True, hide_index=True)
    else:
        st.caption("Aún no hay movimientos con fecha registrada para agrupar por periodo.")

    df_periodos_excel = pd.DataFrame(period_rows_raw)

    st.markdown("---")

    col_ocasion, col_mant = st.columns(2)

    with col_ocasion:
        st.markdown("#### 🎯 Ocasiones que más salen")
        occasion_stats: dict[str, dict[str, int]] = {}
        for r in rows:
            occ = (r["ocasion"] or "").strip() or "Sin especificar"
            entry = occasion_stats.setdefault(
                occ, {"alquileres": 0, "ingresos": 0, "prendas": 0}
            )
            entry["alquileres"] += int(r["alquileres"] or 0)
            entry["ingresos"] += int(r["ingresos_cop"] or 0)
            entry["prendas"] += 1

        occ_sorted = sorted(
            occasion_stats.items(),
            key=lambda x: (x[1]["alquileres"], x[1]["ingresos"]),
            reverse=True,
        )
        df_ocasiones_excel = pd.DataFrame(
            [
                {
                    "Ocasion": occ,
                    "Prendas_Catalogo": data["prendas"],
                    "Veces_Alquilada": data["alquileres"],
                    "Ingresos_COP": data["ingresos"],
                }
                for occ, data in occ_sorted
            ]
        )
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Ocasión": occ,
                        "Alquileres": data["alquileres"],
                        "Ingresos": money_cop(data["ingresos"]),
                    }
                    for occ, data in occ_sorted
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )

    with col_mant:
        st.markdown("#### 🛠️ Mantenimientos: más costosos y frecuentes")
        maint_by_type = fetch_all(
            """
            SELECT tipo, COUNT(*) AS veces, COALESCE(SUM(costo_cop), 0) AS total_cop
            FROM mantenimientos
            GROUP BY tipo
            ORDER BY total_cop DESC, veces DESC
            """
        )
        if maint_by_type:
            df_mant_excel = pd.DataFrame(
                [
                    {
                        "Tipo_Mantenimiento": m["tipo"],
                        "Veces_Repetido": int(m["veces"]),
                        "Costo_Total_COP": int(m["total_cop"]),
                        "Promedio_Por_Arreglo_COP": int(
                            round(int(m["total_cop"]) / int(m["veces"]))
                        ),
                    }
                    for m in maint_by_type
                ]
            )
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Tipo": m["tipo"],
                            "Veces": int(m["veces"]),
                            "Total gastado": money_cop(int(m["total_cop"])),
                        }
                        for m in maint_by_type
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )
        else:
            df_mant_excel = pd.DataFrame(
                columns=["Tipo_Mantenimiento", "Veces_Repetido", "Costo_Total_COP"]
            )
            st.caption("Sin gastos de mantenimiento registrados.")

    st.markdown("---")

    st.markdown("#### 👗 Rentabilidad por prenda")

    report_excel = pd.DataFrame(
        [
            {
                "SKU": row["sku"],
                "Prenda": row["nombre"],
                "Categoria": row["categoria"],
                "Ocasion": (row["ocasion"] or "").strip() or "Sin especificar",
                "Estado": row["estado"],
                "Inversion_COP": int(row["costo_produccion_cop"] or 0),
                "Ingresos_COP": int(row["ingresos_cop"] or 0),
                "Mantenimiento_COP": int(row["gastos_cop"] or 0),
                "Ganancia_Neta_COP": (
                    int(row["ingresos_cop"] or 0)
                    - int(row["costo_produccion_cop"] or 0)
                    - int(row["gastos_cop"] or 0)
                ),
                "Veces_Alquilada": int(row["alquileres"] or 0),
            }
            for row in rows
        ]
    )

    report_display = pd.DataFrame(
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
                    int(row["ingresos_cop"] or 0)
                    - int(row["costo_produccion_cop"] or 0)
                    - int(row["gastos_cop"] or 0)
                ),
                "Veces alquilada": int(row["alquileres"] or 0),
            }
            for row in rows
        ]
    )
    st.dataframe(report_display, use_container_width=True, hide_index=True)

    excel_bytes, excel_filename, excel_mime = _build_financial_excel_bytes(
        df_periodos=df_periodos_excel,
        df_prendas=report_excel,
        df_ocasiones=df_ocasiones_excel,
        df_mantenimiento=df_mant_excel,
    )
    st.download_button(
        label="📊 Descargar estudio completo en Excel (.xlsx)",
        data=excel_bytes,
        file_name=excel_filename,
        mime=excel_mime,
        type="primary",
    )


def render_login_screen() -> None:
    placeholder = st.empty()
    with placeholder.container():
        st.markdown(
            "<div style='max-width: 420px; margin: 40px auto;'>", unsafe_allow_html=True
        )
        st.title("Atelier")
        st.caption("Inicia sesión con tu usuario asignado")
        with st.form("login_form"):
            username = st.text_input("Usuario").strip().lower()
            password = st.text_input("Contraseña", type="password")
            submitted = st.form_submit_button(
                "Entrar", use_container_width=True, type="primary"
            )
            if submitted:
                with st.spinner("Verificando credenciales..."):
                    pw_hash = hashlib.sha256(password.encode()).hexdigest()
                    user = fetch_one(
                        "SELECT id, username, nombre_completo, rol FROM usuarios WHERE username = ? AND password_hash = ? AND activo = TRUE",
                        (username, pw_hash),
                    )
                if user:
                    st.session_state["auth_user"] = dict(user)
                    placeholder.empty()
                    st.rerun()
                else:
                    st.error("Usuario o contraseña incorrectos.")
        st.markdown("</div>", unsafe_allow_html=True)


def render_users_admin() -> None:
    st.subheader("🔐 Gestión de Accesos (Equipo)")
    with st.form("create_user_form", clear_on_submit=False):
        new_user = st.text_input("Usuario").strip().lower()
        new_name = st.text_input("Nombre completo").strip()
        new_pass = st.text_input("Contraseña", type="password")
        new_role = st.selectbox("Rol", ["user", "admin"])

        if st.form_submit_button("Crear usuario", type="primary"):
            if not new_user or not new_name or len(new_pass) < 4:
                st.warning("Completa todos los campos (contraseña mínimo 4 caracteres).")
            else:
                pw_hash = hashlib.sha256(new_pass.encode()).hexdigest()
                try:
                    with db_connection() as conn:
                        conn.execute(
                            "INSERT INTO usuarios (username, nombre_completo, password_hash, rol) VALUES (?, ?, ?, ?)",
                            (new_user, new_name, pw_hash, new_role),
                        )
                    st.success(f"Usuario '{new_user}' creado.")
                    st.rerun()
                except psycopg2.IntegrityError:
                    st.warning(f"⚠️ Ya existe un usuario con el nombre «{new_user}».")

    users = fetch_all(
        "SELECT id, username, nombre_completo, rol, activo FROM usuarios ORDER BY id"
    )
    for u in users:
        col1, col2, col3 = st.columns([3, 2, 1])
        col1.write(f"**{u['nombre_completo']}** (`{u['username']}`)")
        col2.write("👑 Administrador" if u["rol"] == "admin" else "👗 Equipo")
        if u["username"] != "admin":
            if col3.button("Eliminar", key=f"del_u_{u['id']}"):
                with db_connection() as conn:
                    conn.execute("DELETE FROM usuarios WHERE id = ?", (u["id"],))
                st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Atelier · Inventario y alquileres",
        layout="wide",
    )
    enable_live_money_formatting()
    if not st.session_state.get("_db_initialized"):
        initialize_database()
        st.session_state["_db_initialized"] = True

    st.markdown(
        "",
        unsafe_allow_html=True,
    )

    user = st.session_state.get("auth_user")
    if not user:
        render_login_screen()
        st.stop()
    is_admin = user["rol"] == "admin"

    header_col, user_col = st.columns([4, 1.5])
    with header_col:
        st.title("Atelier")
        st.caption(
            f"Conectado como **{user['nombre_completo']}** ({'Administrador' if is_admin else 'Equipo'}) · Valores en COP"
        )
    with user_col:
        st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)
        b1, b2 = st.columns(2)
        if is_admin:
            if b1.button("💾 Respaldo", use_container_width=True):
                with st.spinner("Generando respaldo..."):
                    st.session_state["backup_json_bytes"] = create_database_backup_bytes()
            if st.session_state.get("backup_json_bytes"):
                st.download_button(
                    label="⬇️ Descargar JSON",
                    data=st.session_state["backup_json_bytes"],
                    file_name=f"atelier_backup_{date.today().isoformat()}.json",
                    mime="application/json",
                    use_container_width=True,
                )
        if b2.button("Salir", use_container_width=True):
            del st.session_state["auth_user"]
            st.rerun()

    if is_admin:
        (
            catalog_tab,
            garment_tab,
            clients_tab,
            rental_tab,
            active_rentals_tab,
            maintenance_tab,
            finance_tab,
            users_tab,
        ) = st.tabs(
            [
                "🖼️ Catálogo Visual",
                "➕ Registrar Prenda",
                "👥 Clientes",
                "📝 Nuevo Alquiler",
                "⏰ Alquileres Activos",
                "🛠️ Arreglos & Estado",
                "📊 Rentabilidad & Finanzas",
                "🔐 Usuarios",
            ]
        )
        with catalog_tab:
            render_catalog()
        with garment_tab:
            render_garment_registration()
        with clients_tab:
            render_clients()
        with rental_tab:
            render_rental_registration()
        with active_rentals_tab:
            render_active_rentals()
        with maintenance_tab:
            render_maintenance()
        with finance_tab:
            render_financial_report()
        with users_tab:
            render_users_admin()
    else:
        (
            catalog_tab,
            clients_tab,
            rental_tab,
            active_rentals_tab,
            maintenance_tab,
        ) = st.tabs(
            [
                "🖼️ Catálogo Visual",
                "👥 Clientes",
                "📝 Nuevo Alquiler",
                "⏰ Alquileres Activos",
                "🛠️ Arreglos & Estado",
            ]
        )
        with catalog_tab:
            render_catalog()
        with clients_tab:
            render_clients()
        with rental_tab:
            render_rental_registration()
        with active_rentals_tab:
            render_active_rentals()
        with maintenance_tab:
            render_maintenance()

if __name__ == "__main__":
    main()

