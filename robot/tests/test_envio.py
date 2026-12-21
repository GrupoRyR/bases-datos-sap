from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

import envio
import esquema
import extraccion
from extraccion import Resultado
from fake_hana import datos_empresa, fila, revisar_fases
from trabajos import Trabajo, trabajos_completos, trabajos_de_solicitudes

HOY = date(2026, 10, 26)


def _resultados(e, trabajos):
    return extraccion.extraer(e.cfg, trabajos, robot_vpn=e.vpn, conectar=e.hana.conectar, ahora=e.ahora)


def _enviar(e, resultados):
    return envio.enviar(e.cliente, e.carpeta, resultados, momento=e.ahora(), ahora=e.ahora)


def _leer_csv(ruta: Path) -> list[list[str]]:
    return [linea.split(";") for linea in ruta.read_text(encoding="utf-8-sig").splitlines()]


def test_completa_cierra_las_once_corridas(escenario):
    e = escenario
    resultados = _resultados(e, trabajos_completos(["SGX", "SDC"], HOY, []))
    assert _enviar(e, resultados) == []
    revisar_fases(e.linea)

    corridas = list(e.servidor.corridas.values())
    assert [(c.conjunto, c.empresa, c.tipo, c.estado) for c in corridas] == [
        ("MAESTROS", "SGX", "completa", "cerrada"), ("CARTERA", "SGX", "completa", "cerrada"),
        ("VENTAS", "SGX", "completa", "cerrada"), ("PEDIDOS", "SGX", "completa", "cerrada"),
        ("PRODUCCION", "SGX", "completa", "cerrada"), ("COMPRAS", "SGX", "completa", "cerrada"),
        ("MAESTROS", "SDC", "completa", "cerrada"), ("CARTERA", "SDC", "completa", "cerrada"),
        ("VENTAS", "SDC", "completa", "cerrada"), ("PEDIDOS", "SDC", "completa", "cerrada"),
        ("COMPRAS", "SDC", "completa", "cerrada"),
    ]
    maestros = corridas[0]
    assert list(maestros.partes) == list(esquema.PARTES_POR_CONJUNTO["MAESTROS"])
    assert set(maestros.partes.values()) == {"todo"}
    assert maestros.fecha_corte is None
    assert maestros.extraida_en == "2026-10-26T02:00:05-05:00"
    # Precios: solo la lista 1 (2 de las 3 filas de prueba).
    assert maestros.conteo_sap == {
        p: 2 if p == "precios" else len(e.hana.datos["SGX"][p]) for p in maestros.partes
    }
    assert maestros.total_filas() == maestros.conteo_sap
    cartera = corridas[1]
    assert cartera.fecha_corte == "2026-10-25"
    assert cartera.conteo_sap == {"cartera": 3}
    # Lotes numerados desde 1 por corrida, una parte cada uno, en el orden de las partes.
    assert sorted(maestros.lotes) == list(range(1, len(maestros.partes) + 1))
    assert [maestros.lotes[n].parte for n in sorted(maestros.lotes)] == list(maestros.partes)
    assert sorted(cartera.lotes) == [1]
    ventas = corridas[2]
    assert (ventas.partes, ventas.fecha_corte, ventas.ventana_desde) == ({"ventas": "todo"}, None, "2026-09-24")
    assert ventas.conteo_sap == {"ventas": 2} == ventas.total_filas()
    # ventana_desde va solo en VENTAS, PRODUCCION y COMPRAS: los demás conjuntos ni siquiera mandan
    # la llave.
    iniciar = [p.datos for p in e.servidor.peticiones_a("iniciar")]
    assert [d["ventana_desde"] for d in iniciar if "ventana_desde" in d] == ["2026-09-24"] * 5
    assert [d["conjunto"] for d in iniciar if "ventana_desde" in d] == [
        "VENTAS", "PRODUCCION", "COMPRAS", "VENTAS", "COMPRAS",
    ]
    # PEDIDOS: una parte en modo todo, sin fecha de corte ni ventana, con su conteo (§11.3).
    pedidos = corridas[3]
    assert (pedidos.partes, pedidos.fecha_corte, pedidos.ventana_desde) == ({"pedidos": "todo"}, None, None)
    assert pedidos.conteo_sap == {"pedidos": 2} == pedidos.total_filas()


def test_completa_de_produccion_va_solo_en_segurex_con_ventana_y_conteo(escenario):
    e = escenario
    assert _enviar(e, _resultados(e, trabajos_completos(["SGX", "SDC"], HOY, []))) == []
    [corrida] = [c for c in e.servidor.corridas.values() if c.conjunto == "PRODUCCION"]
    assert (corrida.empresa, corrida.estado, corrida.fecha_corte) == ("SGX", "cerrada", None)
    # La ventana sale de HANA, como en VENTAS (contrato §12).
    assert corrida.ventana_desde == "2026-09-24"
    partes = esquema.PARTES_POR_CONJUNTO["PRODUCCION"]
    assert corrida.partes == {p: "todo" for p in partes}
    assert corrida.conteo_sap == {p: 2 for p in partes} == corrida.total_filas()
    pasos = [x.tipo for x in e.hana.de("SGX") if x.parte == "ventana"]
    assert pasos == ["ventana"] * 6  # VENTAS, PRODUCCION y COMPRAS, antes y después
    for parte in partes:
        ruta = e.csv_dir / "PRODUCCION" / "SGX" / parte / "2026-10-26_0200.csv"
        assert _leer_csv(ruta)[0] == esquema.PARTES[parte].nombres
    assert not (e.csv_dir / "PRODUCCION" / "SDC").exists()
    assert not e.hana.de("SDC", parte="produccion_costos")


def test_produccion_con_una_fila_anterior_a_la_ventana_no_se_envia(escenario):
    e = escenario
    e.hana.datos["SGX"]["produccion_costos"].append(fila("produccion_costos", 3, fecha=date(2026, 9, 1)))
    fallos = _enviar(e, _resultados(e, [trabajos_completos(["SGX"], HOY, [])[4]]))
    assert fallos == [("VALIDACION", "PRODUCCION SGX: Parte produccion_costos: 1 filas con fecha anterior "
                                     "a ventana_desde 2026-09-24; la API las rechazaría.")]
    [corrida] = e.servidor.corridas.values()
    assert (corrida.estado, corrida.lotes, corrida.ventana_desde) == ("fallida", {}, "2026-09-24")


def test_completa_escribe_los_csv_y_la_foto_de_cartera(escenario):
    e = escenario
    _enviar(e, _resultados(e, trabajos_completos(["SGX"], HOY, [])))
    raiz = e.csv_dir
    clientes = raiz / "MAESTROS" / "SGX" / "clientes" / "2026-10-26_0200.csv"
    filas = _leer_csv(clientes)
    assert filas[0] == esquema.PARTES["clientes"].nombres
    assert filas[0][-2:] == ["contacto_principal", "tipo_documento"]
    proveedores = _leer_csv(raiz / "MAESTROS" / "SGX" / "proveedores" / "2026-10-26_0200.csv")
    # Contrato §16.2: proveedores lleva al final bloqueado y correo_contacto; clientes no.
    assert proveedores[0][-3:] == ["tipo_documento", "bloqueado", "correo_contacto"]
    for parte in ("cuentas_contables", "centros_costo", "unidades_medida"):
        catalogo = _leer_csv(raiz / "MAESTROS" / "SGX" / parte / "2026-10-26_0200.csv")
        assert catalogo[0] == esquema.PARTES[parte].nombres and len(catalogo) == 3
    contactos = _leer_csv(raiz / "MAESTROS" / "SGX" / "contactos" / "2026-10-26_0200.csv")
    assert contactos[0][-1] == "telefono_2"
    assert len(filas) == 4
    primera = dict(zip(filas[0], filas[1]))
    assert primera["codigo"] == "CSGX001"
    assert primera["activo"] == "true"
    assert primera["limite_credito"] == "1500000.51"
    assert primera["actualizado_en_sap"] == "2026-10-11T09:00:00-05:00"
    for parte in esquema.PARTES_POR_CONJUNTO["MAESTROS"]:
        assert (raiz / "MAESTROS" / "SGX" / parte / "2026-10-26_0200.csv").is_file()
    corrida = raiz / "CARTERA" / "SGX" / "cartera" / "2026-10-26_0200.csv"
    historico = raiz / "CARTERA" / "SGX" / "historico" / "2026-10-25.csv"
    actual, foto = _leer_csv(corrida), _leer_csv(historico)
    assert actual[0][0] == "codigo_sn"
    assert foto[0] == actual[0] and len(foto) == len(actual)
    # Plan §4: en la foto los días de mora se cuentan contra la fecha de corte
    # (ayer), no contra la fecha de la corrida; lo demás queda igual.
    i_dias, i_vence = actual[0].index("dias"), actual[0].index("fecha_vencimiento")
    for fila_actual, fila_foto in zip(actual[1:], foto[1:]):
        vence = date.fromisoformat(fila_actual[i_vence])
        assert int(fila_foto[i_dias]) == (date(2026, 10, 25) - vence).days
        assert [v for i, v in enumerate(fila_foto) if i != i_dias] == [
            v for i, v in enumerate(fila_actual) if i != i_dias
        ]


def test_ventas_escribe_un_csv_por_corrida_sin_carpeta_de_parte(escenario):
    e = escenario
    _enviar(e, _resultados(e, [trabajos_completos(["SDC"], HOY, [])[2]]))
    raiz = e.csv_dir / "VENTAS" / "SDC"
    assert sorted(p.name for p in raiz.iterdir()) == ["2026-10-26_0200.csv"]
    filas = _leer_csv(raiz / "2026-10-26_0200.csv")
    assert filas[0] == esquema.PARTES["ventas"].nombres
    assert len(filas) == 3
    primera = dict(zip(filas[0], filas[1]))
    assert (primera["cantidad"], primera["total"], primera["trm"]) == ("1.500000", "1000.50", "1.500000")
    assert primera["fecha_contabilizacion"] == "2026-10-01"


def test_pedidos_escribe_un_csv_por_corrida_sin_carpeta_de_parte(escenario):
    e = escenario
    _enviar(e, _resultados(e, [trabajos_completos(["SGX"], HOY, [])[3]]))
    raiz = e.csv_dir / "PEDIDOS" / "SGX"
    assert sorted(p.name for p in raiz.iterdir()) == ["2026-10-26_0200.csv"]
    filas = _leer_csv(raiz / "2026-10-26_0200.csv")
    assert filas[0] == esquema.PARTES["pedidos"].nombres
    assert len(filas) == 3
    primera = dict(zip(filas[0], filas[1]))
    assert (primera["cantidad_pendiente"], primera["total_pendiente"], primera["trm"]) == (
        "1.500000", "1000.50", "1.500000")


def test_pedidos_de_derivados_pide_la_consulta_sin_los_campos_de_segurex(escenario):
    e = escenario
    _enviar(e, _resultados(e, [t for t in trabajos_completos(["SGX", "SDC"], HOY, []) if t.conjunto == "PEDIDOS"]))
    for empresa, con_campos in (("SGX", True), ("SDC", False)):
        [consulta] = e.hana.de(empresa, "todo", "pedidos")
        assert ('"U_SGX_IdPedidoApp"' in consulta.sql) == con_campos
        assert ('"U_GSP_FAMILIA"' in consulta.sql) == con_campos


def test_pedidos_con_cero_filas_no_se_envia_y_falla_la_corrida(escenario):
    # Contrato §11.3: nunca vacía. Los pedidos anteriores se quedan en MySQL.
    e = escenario
    e.hana.datos["SDC"]["pedidos"] = []
    fallos = _enviar(e, _resultados(e, [trabajos_completos(["SDC"], HOY, [])[3]]))
    assert fallos == [("VALIDACION", "PEDIDOS SDC: La parte pedidos llegó con 0 filas de SAP; "
                                     "no se envía para no vaciar la tabla.")]
    [corrida] = e.servidor.corridas.values()
    assert (corrida.conjunto, corrida.estado, corrida.lotes) == ("PEDIDOS", "fallida", {})


def test_solicitud_de_pedidos_va_sin_conteo(escenario):
    e = escenario
    e.servidor.encolar_solicitud({"id": 18, "empresa": "SDC", "conjunto": "PEDIDOS", "parte": None, "desde": {}})
    tomadas = e.cliente.tomar_solicitudes(20)
    assert _enviar(e, _resultados(e, trabajos_de_solicitudes(tomadas, HOY))) == []
    [corrida] = e.servidor.corridas.values()
    assert (corrida.conjunto, corrida.tipo, corrida.partes, corrida.conteo_sap) == (
        "PEDIDOS", "solicitud", {"pedidos": "todo"}, None)
    assert (corrida.fecha_corte, corrida.ventana_desde) == (None, None)
    assert e.servidor.estado_solicitudes[18] == "terminada"


def test_solicitud_de_ventas_manda_la_ventana_sin_conteo(escenario):
    e = escenario
    e.servidor.encolar_solicitud({"id": 8, "empresa": "SGX", "conjunto": "VENTAS", "parte": None, "desde": {}})
    tomadas = e.cliente.tomar_solicitudes(20)
    assert _enviar(e, _resultados(e, trabajos_de_solicitudes(tomadas, HOY))) == []
    [corrida] = e.servidor.corridas.values()
    assert (corrida.conjunto, corrida.tipo, corrida.ventana_desde, corrida.conteo_sap) == (
        "VENTAS", "solicitud", "2026-09-24", None)
    assert corrida.fecha_corte is None
    assert e.servidor.estado_solicitudes[8] == "terminada"


def test_ventas_que_fallo_antes_de_tener_la_ventana_no_abre_la_corrida(escenario):
    e = escenario
    e.servidor.encolar_solicitud({"id": 9, "empresa": "SGX", "conjunto": "VENTAS", "parte": None, "desde": {}})
    [trabajo] = trabajos_de_solicitudes(e.cliente.tomar_solicitudes(20), HOY)
    resultado = Resultado(trabajo)
    resultado.fallar("VPN", "No se pudo conectar la VPN tras 3 intentos.")
    assert _enviar(e, [resultado]) == [("VPN", "VENTAS SGX: No se pudo conectar la VPN tras 3 intentos.")]
    # Sin ventana de HANA no hay ventana_desde que mandar: la API la vence.
    assert e.servidor.peticiones_a("iniciar") == []
    assert e.servidor.estado_solicitudes[9] == "tomada"


def test_ventas_que_fallo_con_la_ventana_leida_abre_y_falla_la_corrida(escenario):
    e = escenario
    e.servidor.encolar_solicitud({"id": 10, "empresa": "SDC", "conjunto": "VENTAS", "parte": None, "desde": {}})
    [trabajo] = trabajos_de_solicitudes(e.cliente.tomar_solicitudes(20), HOY)
    e.hana.partes_que_fallan.add(("SDC", "ventas"))
    [resultado] = _resultados(e, [trabajo])
    assert resultado.etapa == "HANA" and resultado.ventana_desde == "2026-09-24"
    [(etapa, _)] = _enviar(e, [resultado])
    assert etapa == "HANA"
    [corrida] = e.servidor.corridas.values()
    assert (corrida.conjunto, corrida.estado, corrida.ventana_desde) == ("VENTAS", "fallida", "2026-09-24")
    assert e.servidor.estado_solicitudes[10] == "fallida"


def test_solicitud_no_escribe_foto_ni_conteo(escenario):
    e = escenario
    e.servidor.encolar_solicitud({"id": 5, "empresa": "SDC", "conjunto": "CARTERA", "parte": None, "desde": {}})
    tomadas = e.cliente.tomar_solicitudes(20)
    assert _enviar(e, _resultados(e, trabajos_de_solicitudes(tomadas, HOY))) == []
    [corrida] = e.servidor.corridas.values()
    assert (corrida.tipo, corrida.fecha_corte, corrida.conteo_sap) == ("solicitud", "2026-10-26", None)
    assert e.servidor.estado_solicitudes[5] == "terminada"
    assert not (e.csv_dir / "CARTERA" / "SDC" / "historico").exists()
    assert "conteo_sap" not in e.servidor.peticiones_a("cerrar")[0].datos


def test_mas_de_mil_filas_van_en_varios_lotes(escenario):
    e = escenario
    e.hana.datos["SGX"] = datos_empresa("SGX", clientes=2300, proveedores=1)
    trabajo = Trabajo("SGX", "MAESTROS", "solicitud", {
        "clientes": "cambios", "direcciones": "cambios", "contactos": "cambios",
    }, desde={"clientes": None})
    assert _enviar(e, _resultados(e, [trabajo])) == []
    [corrida] = e.servidor.corridas.values()
    tamanos = [(corrida.lotes[n].parte, len(corrida.lotes[n].rows)) for n in sorted(corrida.lotes)]
    assert tamanos == [
        ("clientes", 1000), ("clientes", 1000), ("clientes", 300),
        ("direcciones", 1000), ("direcciones", 1000), ("direcciones", 1000),
        ("direcciones", 1000), ("direcciones", 600),
        ("contactos", 1000), ("contactos", 1000), ("contactos", 300),
    ]
    assert corrida.estado == "cerrada"
    assert e.servidor.peticiones_a("cerrar")[0].datos["batches"] == 11


def test_cambios_sin_filas_cierra_con_cero(escenario):
    e = escenario
    trabajo = Trabajo("SGX", "MAESTROS", "solicitud", {
        "clientes": "cambios", "direcciones": "cambios", "contactos": "cambios",
    }, desde={"clientes": "2027-01-01T00:00:00-05:00"})
    assert _enviar(e, _resultados(e, [trabajo])) == []
    cierre = e.servidor.peticiones_a("cerrar")[0].datos
    assert cierre == {"batches": 0, "filas": {"clientes": 0, "direcciones": 0, "contactos": 0}}
    assert e.servidor.peticiones_a("lote") == []


def test_lotes_faltantes_se_reenvian_y_se_cierra(escenario):
    e = escenario
    e.servidor.programar_fallas("cerrar", status=409, datos={"message": "Faltan lotes.", "faltan": [2, 3]})
    [r] = _resultados(e, [trabajos_completos(["SGX"], HOY, [])[0]])
    assert _enviar(e, [r]) == []
    lotes = e.servidor.peticiones_a("lote")
    assert len(lotes) == 15 + 2  # one batch per MAESTROS part and the two resent
    reenviados = lotes[-2:]
    assert [p.datos["batch"] for p in reenviados] == [2, 3]
    assert [p.status for p in reenviados] == [200, 200]  # mismo cuerpo: duplicado
    assert reenviados[0].cuerpo == lotes[1].cuerpo
    assert len(e.servidor.peticiones_a("cerrar")) == 2
    assert e.servidor.corridas[1].estado == "cerrada"


def test_filas_que_no_cuadran_fallan_la_corrida(escenario):
    e = escenario
    e.servidor.programar_fallas("cerrar", status=409, datos={"message": "No cuadra.", "faltan": []})
    [r] = _resultados(e, [trabajos_completos(["SGX"], HOY, [])[1]])
    fallos = _enviar(e, [r])
    assert len(fallos) == 1
    etapa, mensaje = fallos[0]
    assert etapa == "API"
    assert mensaje.startswith("CARTERA SGX: ")
    corrida = e.servidor.corridas[1]
    assert corrida.estado == "fallida"
    assert "no cuadran" in corrida.error


def test_corrida_abierta_vieja_se_falla_y_se_empieza_de_nuevo(escenario):
    e = escenario
    vieja = e.cliente.iniciar_corrida(
        conjunto="MAESTROS", empresa="SGX", tipo="solicitud", partes={"vendedores": "todo"},
        solicitudes=[], fecha_corte=None, extraida_en="2026-10-26T01:00:00-05:00",
    )["run_id"]
    [r] = _resultados(e, [trabajos_completos(["SGX"], HOY, [])[0]])
    assert _enviar(e, [r]) == []
    assert e.servidor.corridas[vieja].estado == "fallida"
    assert e.servidor.corridas[vieja].error == "Corrida anterior sin terminar; la reemplaza una nueva."
    nueva = e.servidor.corridas[vieja + 1]
    assert (nueva.tipo, nueva.estado) == ("completa", "cerrada")


def test_iniciar_recuperado_cuenta_como_exito(escenario):
    e = escenario
    e.servidor.programar_fallas("iniciar", red=True, despues=True)
    [r] = _resultados(e, [trabajos_completos(["SGX"], HOY, [])[1]])
    assert _enviar(e, [r]) == []
    assert len(e.servidor.corridas) == 1
    assert e.servidor.corridas[1].estado == "cerrada"


def test_error_de_extraccion_abre_y_falla_la_corrida(escenario):
    e = escenario
    for sid, parte in ((118, "clientes"), (121, "proveedores")):
        e.servidor.encolar_solicitud({"id": sid, "empresa": "SGX", "conjunto": "MAESTROS",
                                      "parte": parte, "desde": {parte: None}})
    trabajo = trabajos_de_solicitudes(e.cliente.tomar_solicitudes(20), HOY)[0]
    resultado = Resultado(trabajo)
    resultado.fallar("VPN", "No se pudo conectar la VPN tras 3 intentos.")

    fallos = _enviar(e, [resultado])

    assert fallos == [("VPN", "MAESTROS SGX: No se pudo conectar la VPN tras 3 intentos.")]
    [corrida] = e.servidor.corridas.values()
    assert corrida.estado == "fallida"
    assert corrida.error == "No se pudo conectar la VPN tras 3 intentos."
    assert corrida.solicitudes == [118, 121]
    assert corrida.extraida_en == "2026-10-26T02:00:05-05:00"
    assert e.servidor.estado_solicitudes == {118: "fallida", 121: "fallida"}
    assert e.servidor.peticiones_a("lote") == []
    assert not e.csv_dir.exists()


def test_error_de_extraccion_en_completa_sin_solicitudes_tambien_se_reporta(escenario):
    e = escenario
    resultado = Resultado(trabajos_completos(["SDC"], HOY, [])[1])
    resultado.fallar("HANA", "No se pudo conectar a HANA (SDC).")
    assert _enviar(e, [resultado]) == [("HANA", "CARTERA SDC: No se pudo conectar a HANA (SDC).")]
    [corrida] = e.servidor.corridas.values()
    assert (corrida.tipo, corrida.estado, corrida.fecha_corte) == ("completa", "fallida", "2026-10-25")


def test_un_lote_rechazado_falla_esa_corrida_y_sigue_con_las_demas(escenario):
    e = escenario
    e.servidor.programar_fallas("lote", status=422, datos={
        "message": "El valor CSGX001 no sirve.", "errors": {"rows.0.codigo": ["El valor CSGX001 no sirve."]},
    })
    resultados = _resultados(e, trabajos_completos(["SGX"], HOY, []))
    fallos = _enviar(e, resultados)
    assert len(fallos) == 1
    etapa, mensaje = fallos[0]
    assert etapa == "API" and mensaje.startswith("MAESTROS SGX: ")
    assert "rows.0.codigo" in mensaje
    assert "CSGX001" not in mensaje
    assert e.servidor.corridas[1].estado == "fallida"
    assert "CSGX001" not in e.servidor.corridas[1].error
    assert e.servidor.corridas[2].estado == "cerrada"


def test_el_texto_de_un_rechazo_de_la_api_no_llega_al_log(escenario, caplog):
    e = escenario
    e.servidor.programar_fallas("lote", status=422, datos={
        "message": "El valor CSGX-DISTINTIVO no sirve.",
        "errors": {"rows.0.codigo": ["El valor CSGX-DISTINTIVO no sirve."]},
    })
    resultados = _resultados(e, trabajos_completos(["SGX"], HOY, []))
    with caplog.at_level(logging.DEBUG, logger="bases_sap"):
        fallos = _enviar(e, resultados)
    assert [etapa for etapa, _ in fallos] == ["API"]
    registro = caplog.text
    assert "MAESTROS SGX: falló el envío" in registro
    assert "La API rechazó la petición (422) en rows.0.codigo." in registro
    assert "CSGX-DISTINTIVO" not in registro


def test_si_falla_la_carpeta_igual_se_envia(escenario, monkeypatch):
    e = escenario

    def sin_disco(*args, **kwargs):
        raise OSError("disco lleno")

    monkeypatch.setattr(e.carpeta, "guardar_corrida", sin_disco)
    [r] = _resultados(e, [trabajos_completos(["SGX"], HOY, [])[1]])
    fallos = _enviar(e, [r])
    assert fallos == [("CARPETA", "CARTERA SGX: No se pudo guardar el CSV: disco lleno")]
    assert e.servidor.corridas[1].estado == "cerrada"


def test_si_fallar_tambien_falla_no_revienta(escenario):
    e = escenario
    e.servidor.programar_fallas("lote", status=422)
    e.servidor.programar_fallas("fallar", status=500, veces=4)
    [r] = _resultados(e, [trabajos_completos(["SGX"], HOY, [])[1]])
    fallos = _enviar(e, [r])
    assert [f[0] for f in fallos] == ["API"]
    assert e.servidor.corridas[1].estado == "abierta"  # vencerá sola en la API
