import re

code = open("app.py", encoding="utf-8").read()

# 1. Quitar CSS de pantalla en blanco
code = re.sub(r"<style>\[data-stale='true'\][^<]*</style>", "", code, 1)

# 2. Caché y reconexión automática a Supabase
code = code.replace(
    "@st.cache_resource\ndef _get_shared_pg_connection():",
    "@st.cache_resource(show_spinner=False)\ndef _get_shared_pg_connection():",
    1,
)
code = code.replace(
    "@st.cache_data(ttl=20, show_spinner=False)",
    "@st.cache_data(ttl=180, show_spinner=False)",
    1,
)
old_ctx = (
    "    raw_conn = _get_shared_pg_connection()\n"
    "    if raw_conn.closed != 0:\n"
    "        _get_shared_pg_connection.clear()\n"
    "        raw_conn = _get_shared_pg_connection()"
)
new_ctx = (
    "    raw_conn = _get_shared_pg_connection()\n"
    "    try:\n"
    "        if raw_conn.closed != 0:\n"
    "            raise RuntimeError()\n"
    "        with raw_conn.cursor() as _p:\n"
    "            _p.execute('SELECT 1')\n"
    "    except Exception:\n"
    "        _get_shared_pg_connection.clear()\n"
    "        raw_conn = _get_shared_pg_connection()"
)
assert old_ctx in code, "ctx"
code = code.replace(old_ctx, new_ctx, 1)

# 3. active_rental_for_garment con columnas de Supabase
old_act = (
    "def active_rental_for_garment(garment_id: int) -> sqlite3.Row | None:\n"
    "    return fetch_one(\n"
    '        """\n'
    "        SELECT * FROM alquileres\n"
    "        WHERE prenda_id = ? AND estado = 'Activo'\n"
    "        ORDER BY fecha_inicio DESC, id DESC\n"
    "        LIMIT 1\n"
    '        """,\n'
    "        (garment_id,),\n"
    "    )"
)
new_act = (
    "def active_rental_for_garment(garment_id: int) -> dict | None:\n"
    "    return fetch_one(\n"
    '        """\n'
    "        SELECT a.*, c.nombre AS cliente, c.documento AS cedula,\n"
    "               c.telefono AS telefono, a.notas AS detalles_piezas\n"
    "        FROM alquileres a\n"
    "        LEFT JOIN clientes c ON c.id = a.cliente_id\n"
    "        WHERE a.prenda_id = ? AND a.estado_alquiler = 'Activo'\n"
    "        ORDER BY a.fecha_inicio DESC, a.id DESC LIMIT 1\n"
    '        """,\n'
    "        (garment_id,),\n"
    "    )"
)
assert old_act in code, "act"
code = code.replace(old_act, new_act, 1)

# 4. Columnas reales de Supabase
code = code.replace('"precio_base_cop"', '"precio_alquiler_cop"')
code = code.replace("'precio_base_cop'", "'precio_alquiler_cop'")
code = code.replace('"foto_path"', '"foto_url"')
code = code.replace("'foto_path'", "'foto_url'")
code = code.replace("estado = 'Activo'", "estado_alquiler = 'Activo'")
code = code.replace("estado = 'Devuelto'", "estado_alquiler = 'Devuelto'")
code = code.replace("{row['marca']}", "{row.get('marca', '')}")
code = re.sub(r"garment['marca']", "garment.get('marca')", code)
code = re.sub(r"garment['tela']", "garment.get('tela')", code)
code = code.replace('selected["marca"]', 'selected.get("marca") or ""')
code = code.replace('selected["tela"]', 'selected.get("tela") or ""')
code = code.replace('selected["nota_estado"]', 'selected.get("nota_estado") or ""')
code = code.replace('selected["costo_produccion_cop"]', 'selected.get("costo_produccion_cop") or 0')
code = code.replace('selected["precio_alquiler_cop"]', 'selected.get("precio_alquiler_cop") or 0')

# 5. INSERT INTO prendas
ins_pat = r"INSERT INTO prendas\s*\([\s\S]*?fecha_subida\s*\)\s*VALUES\s*\([\s\S]*?\)\s*\"\"\",\s*\([\s\S]*?fecha_hoy,\s*\),"
ins_rep = (
    'INSERT INTO prendas (\n'
    '    sku, nombre, categoria, ocasion, talla, color,\n'
    '    costo_produccion_cop, precio_alquiler_cop, estado,\n'
    '    nota_estado, foto_url, fecha_subida\n'
    ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)\n'
    '""",\n'
    '(\n'
    '    sku.strip(), name.strip(), category,\n'
    '    "" if occasion == "Sin indicar" else occasion,\n'
    '    size.strip(), color.strip(),\n'
    '    int(production_cost), int(base_price), status,\n'
    '    condition_note.strip(), photo_path, fecha_hoy,\n'
    '),'
)
code, n1 = re.subn(ins_pat, lambda m: ins_rep, code, count=1)
assert n1 == 1, "ins"

# 6. UPDATE prendas (edición)
upd_pat = r"UPDATE prendas\s+SET nombre = \?, categoria = \?, ocasion = \?, marca = \?[\s\S]*?WHERE id = \?\s*\"\"\",\s*\([\s\S]*?selected\[\"id\"\],\s*\),"
upd_rep = (
    'UPDATE prendas\n'
    'SET nombre = ?, categoria = ?, ocasion = ?, talla = ?, color = ?,\n'
    '    costo_produccion_cop = ?, precio_alquiler_cop = ?,\n'
    '    nota_estado = ?, foto_url = ?\n'
    'WHERE id = ?\n'
    '""",\n'
    '(\n'
    '    edit_name.strip(), edit_category,\n'
    '    "" if edit_occasion == "Sin indicar" else edit_occasion,\n'
    '    edit_size.strip(), edit_color.strip(),\n'
    '    int(edit_production_cost), int(edit_base_price),\n'
    '    edit_note.strip(), new_photo, selected["id"],\n'
    '),'
)
code, n2 = re.subn(upd_pat, lambda m: upd_rep, code, count=1)
assert n2 == 1, "upd"

# 7. Reserva en curso en catálogo (ocultar Importe a equipo)
rc_pat = r'rental = active_rental_for_garment\(garment\["id"\]\)\s+if rental:\s+st\.write\(\s+f"\*\*Cliente:\*\*[\s\S]*?f"\*\*Complementos:\*\*[^\n]+\n\s+\)'
rc_rep = (
    'rental = cat_active_map.get(int(garment["id"]))\n'
    '                                if rental:\n'
    '                                    imp_s = (\n'
    '                                        f"**Importe:** {money_cop(rental[\'monto_cobrado_cop\'])}  \\n"\n'
    '                                        if is_admin_cat else ""\n'
    '                                    )\n'
    '                                    st.write(\n'
    '                                        f"**Cliente:** {rental[\'cliente\']} ({rental[\'cedula\'] or \'S/D\'})  \\n"\n'
    '                                        f"**Teléfono:** {rental[\'telefono\'] or \'No indicado\'}  \\n"\n'
    '                                        f"**Salida:** {rental[\'fecha_inicio\']} → **Devolución:** {rental[\'fecha_fin\']}  \\n"\n'
    '                                        f"{imp_s}"\n'
    '                                        f"**Complementos:** {rental[\'detalles_piezas\'] or \'Ninguno\'}"\n'
    '                                    )'
)
code, n3 = re.subn(rc_pat, lambda m: rc_rep, code, count=1)
assert n3 == 1, "rc"

# 8. Precarga de stats de página y ocultar historial financiero a equipo
lines = code.splitlines()
idx_loop = next(i for i, l in enumerate(lines) if l == "        for start in range(0, len(page_items), 3):")
preload = [
    '        is_admin_cat = st.session_state.get("auth_user", {}).get("rol") == "admin"',
    '        page_ids = [int(g["id"]) for g in page_items]',
    '        cat_stats_map, cat_active_map = {}, {}',
    '        if page_ids:',
    '            ph = ",".join(["?"] * len(page_ids))',
    '            if is_admin_cat:',
    '                q_st = (',
    '                    f"SELECT p.id AS prenda_id, COALESCE(a.cnt,0) AS rental_count, "',
    '                    f"COALESCE(a.tot,0) AS total_recaudado, COALESCE(m.cnt,0) AS arreglos_count, "',
    '                    f"COALESCE(m.tot,0) AS gasto_mantenimiento FROM prendas p "',
    '                    f"LEFT JOIN (SELECT prenda_id, COUNT(*) cnt, COALESCE(SUM(monto_cobrado_cop),0) tot FROM alquileres WHERE prenda_id IN ({ph}) GROUP BY prenda_id) a ON a.prenda_id=p.id "',
    '                    f"LEFT JOIN (SELECT prenda_id, COUNT(*) cnt, COALESCE(SUM(costo_cop),0) tot FROM mantenimientos WHERE prenda_id IN ({ph}) GROUP BY prenda_id) m ON m.prenda_id=p.id "',
    '                    f"WHERE p.id IN ({ph})"',
    '                )',
    '                for r in fetch_all("".join(q_st), tuple(page_ids * 3)):',
    '                    cat_stats_map[int(r["prenda_id"])] = r',
    '            r_ids = [int(g["id"]) for g in page_items if g["estado"] == "Alquilado"]',
    '            if r_ids:',
    '                rph = ",".join(["?"] * len(r_ids))',
    '                q_ac = (',
    '                    f"SELECT DISTINCT ON (a.prenda_id) a.prenda_id, c.nombre AS cliente, "',
    '                    f"c.documento AS cedula, c.telefono AS telefono, a.fecha_inicio, "',
    '                    f"a.fecha_fin, a.monto_cobrado_cop, a.notas AS detalles_piezas "',
    '                    f"FROM alquileres a LEFT JOIN clientes c ON c.id=a.cliente_id "',
    '                    f"WHERE a.prenda_id IN ({rph}) AND a.estado_alquiler=\'Activo\' ORDER BY a.prenda_id, a.id DESC"',
    '                )',
    '                for r in fetch_all("".join(q_ac), tuple(r_ids)):',
    '                    cat_active_map[int(r["prenda_id"])] = r',
]
lines[idx_loop:idx_loop] = preload

idx_exp = next(i for i, l in enumerate(lines) if l == '                        with st.expander("Ficha técnica e historial"):')
idx_rc = next(i for i in range(idx_exp, idx_exp + 30) if 'rental_count = fetch_one(' in lines[i])
idx_end = next(i for i in range(idx_rc, idx_rc + 35) if 'if st.button(' in lines[i])
lines[idx_rc:idx_end] = [
    '                            sr = cat_stats_map.get(int(garment_id), {})',
    '                            rental_count = int(sr.get("rental_count", 0))',
    '                            total_recaudado = float(sr.get("total_recaudado", 0.0))',
    '                            arreglos_count = int(sr.get
cp "$HOME/Library/Application Support/Code/User/History/1c50132c/b2et.py" app.py && cat << 'EOF' > fix_all.py
import re

code = open("app.py", encoding="utf-8").read()

# 1. Quitar CSS de pantalla en blanco
code = re.sub(r"<style>\[data-stale='true'\][^<]*</style>", "", code, 1)

# 2. Caché y reconexión automática a Supabase
code = code.replace(
    "@st.cache_resource\ndef _get_shared_pg_connection():",
    "@st.cache_resource(show_spinner=False)\ndef _get_shared_pg_connection():",
    1,
)
code = code.replace(
    "@st.cache_data(ttl=20, show_spinner=False)",
    "@st.cache_data(ttl=180, show_spinner=False)",
    1,
)
old_ctx = (
    "    raw_conn = _get_shared_pg_connection()\n"
    "    if raw_conn.closed != 0:\n"
    "        _get_shared_pg_connection.clear()\n"
    "        raw_conn = _get_shared_pg_connection()"
)
new_ctx = (
    "    raw_conn = _get_shared_pg_connection()\n"
    "    try:\n"
    "        if raw_conn.closed != 0:\n"
    "            raise RuntimeError()\n"
    "        with raw_conn.cursor() as _p:\n"
    "            _p.execute('SELECT 1')\n"
    "    except Exception:\n"
    "        _get_shared_pg_connection.clear()\n"
    "        raw_conn = _get_shared_pg_connection()"
)
assert old_ctx in code, "ctx"
code = code.replace(old_ctx, new_ctx, 1)

# 3. active_rental_for_garment con columnas de Supabase
old_act = (
    "def active_rental_for_garment(garment_id: int) -> sqlite3.Row | None:\n"
    "    return fetch_one(\n"
    '        """\n'
    "        SELECT * FROM alquileres\n"
    "        WHERE prenda_id = ? AND estado = 'Activo'\n"
    "        ORDER BY fecha_inicio DESC, id DESC\n"
    "        LIMIT 1\n"
    '        """,\n'
    "        (garment_id,),\n"
    "    )"
)
new_act = (
    "def active_rental_for_garment(garment_id: int) -> dict | None:\n"
    "    return fetch_one(\n"
    '        """\n'
    "        SELECT a.*, c.nombre AS cliente, c.documento AS cedula,\n"
    "               c.telefono AS telefono, a.notas AS detalles_piezas\n"
    "        FROM alquileres a\n"
    "        LEFT JOIN clientes c ON c.id = a.cliente_id\n"
    "        WHERE a.prenda_id = ? AND a.estado_alquiler = 'Activo'\n"
    "        ORDER BY a.fecha_inicio DESC, a.id DESC LIMIT 1\n"
    '        """,\n'
    "        (garment_id,),\n"
    "    )"
)
assert old_act in code, "act"
code = code.replace(old_act, new_act, 1)

# 4. Columnas reales de Supabase
code = code.replace('"precio_base_cop"', '"precio_alquiler_cop"')
code = code.replace("'precio_base_cop'", "'precio_alquiler_cop'")
code = code.replace('"foto_path"', '"foto_url"')
code = code.replace("'foto_path'", "'foto_url'")
code = code.replace("estado = 'Activo'", "estado_alquiler = 'Activo'")
code = code.replace("estado = 'Devuelto'", "estado_alquiler = 'Devuelto'")
code = code.replace("{row['marca']}", "{row.get('marca', '')}")
code = re.sub(r"garment\['marca'\]", "garment.get('marca')", code)
code = re.sub(r"garment\['tela'\]", "garment.get('tela')", code)
code = code.replace('selected["marca"]', 'selected.get("marca") or ""')
code = code.replace('selected["tela"]', 'selected.get("tela") or ""')
code = code.replace('selected["nota_estado"]', 'selected.get("nota_estado") or ""')
code = code.replace('selected["costo_produccion_cop"]', 'selected.get("costo_produccion_cop") or 0')
code = code.replace('selected["precio_alquiler_cop"]', 'selected.get("precio_alquiler_cop") or 0')

# 5. INSERT INTO prendas
ins_pat = r"INSERT INTO prendas\s*\([\s\S]*?fecha_subida\s*\)\s*VALUES\s*\([\s\S]*?\)\s*\"\"\",\s*\([\s\S]*?fecha_hoy,\s*\),"
ins_rep = (
    'INSERT INTO prendas (\n'
    '    sku, nombre, categoria, ocasion, talla, color,\n'
    '    costo_produccion_cop, precio_alquiler_cop, estado,\n'
    '    nota_estado, foto_url, fecha_subida\n'
    ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)\n'
    '""",\n'
    '(\n'
    '    sku.strip(), name.strip(), category,\n'
    '    "" if occasion == "Sin indicar" else occasion,\n'
    '    size.strip(), color.strip(),\n'
    '    int(production_cost), int(base_price), status,\n'
    '    condition_note.strip(), photo_path, fecha_hoy,\n'
    '),'
)
code, n1 = re.subn(ins_pat, lambda m: ins_rep, code, count=1)
assert n1 == 1, "ins"

# 6. UPDATE prendas (edición)
upd_pat = r"UPDATE prendas\s+SET nombre = \?, categoria = \?, ocasion = \?, marca = \?[\s\S]*?WHERE id = \?\s*\"\"\",\s*\([\s\S]*?selected\[\"id\"\],\s*\),"
upd_rep = (
    'UPDATE prendas\n'
    'SET nombre = ?, categoria = ?, ocasion = ?, talla = ?, color = ?,\n'
    '    costo_produccion_cop = ?, precio_alquiler_cop = ?,\n'
    '    nota_estado = ?, foto_url = ?\n'
    'WHERE id = ?\n'
    '""",\n'
    '(\n'
    '    edit_name.strip(), edit_category,\n'
    '    "" if edit_occasion == "Sin indicar" else edit_occasion,\n'
    '    edit_size.strip(), edit_color.strip(),\n'
    '    int(edit_production_cost), int(edit_base_price),\n'
    '    edit_note.strip(), new_photo, selected["id"],\n'
    '),'
)
code, n2 = re.subn(upd_pat, lambda m: upd_rep, code, count=1)
assert n2 == 1, "upd"

# 7. Reserva en curso en catálogo (ocultar Importe a equipo)
rc_pat = r'rental = active_rental_for_garment\(garment\["id"\]\)\s+if rental:\s+st\.write\(\s+f"\*\*Cliente:\*\*[\s\S]*?f"\*\*Complementos:\*\*[^\n]+\n\s+\)'
rc_rep = (
    'rental = cat_active_map.get(int(garment["id"]))\n'
    '                                if rental:\n'
    '                                    imp_s = (\n'
    '                                        f"**Importe:** {money_cop(rental[\'monto_cobrado_cop\'])}  \\n"\n'
    '                                        if is_admin_cat else ""\n'
    '                                    )\n'
    '                                    st.write(\n'
    '                                        f"**Cliente:** {rental[\'cliente\']} ({rental[\'cedula\'] or \'S/D\'})  \\n"\n'
    '                                        f"**Teléfono:** {rental[\'telefono\'] or \'No indicado\'}  \\n"\n'
    '                                        f"**Salida:** {rental[\'fecha_inicio\']} → **Devolución:** {rental[\'fecha_fin\']}  \\n"\n'
    '                                        f"{imp_s}"\n'
    '                                        f"**Complementos:** {rental[\'detalles_piezas\'] or \'Ninguno\'}"\n'
    '                                    )'
)
code, n3 = re.subn(rc_pat, lambda m: rc_rep, code, count=1)
assert n3 == 1, "rc"

# 8. Precarga de stats de página y ocultar historial financiero a equipo
lines = code.splitlines()
idx_loop = next(i for i, l in enumerate(lines) if l == "        for start in range(0, len(page_items), 3):")
preload = [
    '        is_admin_cat = st.session_state.get("auth_user", {}).get("rol") == "admin"',
    '        page_ids = [int(g["id"]) for g in page_items]',
    '        cat_stats_map, cat_active_map = {}, {}',
    '        if page_ids:',
    '            ph = ",".join(["?"] * len(page_ids))',
    '            if is_admin_cat:',
    '                q_st = (',
    '                    f"SELECT p.id AS prenda_id, COALESCE(a.cnt,0) AS rental_count, "',
    '                    f"COALESCE(a.tot,0) AS total_recaudado, COALESCE(m.cnt,0) AS arreglos_count, "',
    '                    f"COALESCE(m.tot,0) AS gasto_mantenimiento FROM prendas p "',
    '                    f"LEFT JOIN (SELECT prenda_id, COUNT(*) cnt, COALESCE(SUM(monto_cobrado_cop),0) tot FROM alquileres WHERE prenda_id IN ({ph}) GROUP BY prenda_id) a ON a.prenda_id=p.id "',
    '                    f"LEFT JOIN (SELECT prenda_id, COUNT(*) cnt, COALESCE(SUM(costo_cop),0) tot FROM mantenimientos WHERE prenda_id IN ({ph}) GROUP BY prenda_id) m ON m.prenda_id=p.id "',
    '                    f"WHERE p.id IN ({ph})"',
    '                )',
    '                for r in fetch_all("".join(q_st), tuple(page_ids * 3)):',
    '                    cat_stats_map[int(r["prenda_id"])] = r',
    '            r_ids = [int(g["id"]) for g in page_items if g["estado"] == "Alquilado"]',
    '            if r_ids:',
    '                rph = ",".join(["?"] * len(r_ids))',
    '                q_ac = (',
    '                    f"SELECT DISTINCT ON (a.prenda_id) a.prenda_id, c.nombre AS cliente, "',
    '                    f"c.documento AS cedula, c.telefono AS telefono, a.fecha_inicio, "',
    '                    f"a.fecha_fin, a.monto_cobrado_cop, a.notas AS detalles_piezas "',
    '                    f"FROM alquileres a LEFT JOIN clientes c ON c.id=a.cliente_id "',
    '                    f"WHERE a.prenda_id IN ({rph}) AND a.estado_alquiler=\'Activo\' ORDER BY a.prenda_id, a.id DESC"',
    '                )',
    '                for r in fetch_all("".join(q_ac), tuple(r_ids)):',
    '                    cat_active_map[int(r["prenda_id"])] = r',
]
lines[idx_loop:idx_loop] = preload

idx_exp = next(i for i, l in enumerate(lines) if l == '                        with st.expander("Ficha técnica e historial"):')
idx_rc = next(i for i in range(idx_exp, idx_exp + 30) if 'rental_count = fetch_one(' in lines[i])
idx_end = next(i for i in range(idx_rc, idx_rc + 35) if 'if st.button(' in lines[i])
lines[idx_rc:idx_end] = [
    '                            sr = cat_stats_map.get(int(garment_id), {})',
    '                            rental_count = int(sr.get("rental_count", 0))',
    '                            total_recaudado = float(sr.get("total_recaudado", 0.0))',
    '                            arreglos_count = int(sr.get("arreglos_count", 0))',
    '                            gasto_mantenimiento = float(sr.get("gasto_mantenimiento", 0.0))',
    '',
]
lines[idx_exp] = '                        if is_admin_cat:\n                         with st.expander("Ficha técnica e historial"):'

open("app.py", "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("OK")
