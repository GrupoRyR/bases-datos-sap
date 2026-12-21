<?php

// Labels of the Sap values, read through App\Modules\Panel\Support\Labels.
// Keys are the contract values; a value missing here shows as is.
return [

    'empresas' => [
        'SGX' => 'Segurex',
        'SDC' => 'Derivados',
    ],

    'conjuntos' => [
        'MAESTROS' => 'Maestros',
        'CARTERA' => 'Cartera',
        'VENTAS' => 'Ventas',
        'PEDIDOS' => 'Pedidos',
        'PRODUCCION' => 'Producción',
        'CUENTAS_POR_PAGAR' => 'Cuentas por pagar',
        'COMPRAS' => 'Compras',
    ],

    'partes' => [
        'clientes' => 'Clientes',
        'proveedores' => 'Proveedores',
        'direcciones' => 'Direcciones',
        'contactos' => 'Contactos',
        'articulos' => 'Artículos',
        'grupos_articulos' => 'Grupos de artículos',
        'marcas' => 'Marcas',
        'precios' => 'Precios',
        'vendedores' => 'Vendedores',
        'grupos_clientes' => 'Grupos de clientes',
        'condiciones_pago' => 'Condiciones de pago',
        'municipios' => 'Municipios',
        'cuentas_contables' => 'Cuentas contables',
        'centros_costo' => 'Centros de costo',
        'unidades_medida' => 'Unidades de medida',
        'cartera' => 'Cartera',
        'cuentas_por_pagar' => 'Cuentas por pagar',
        'saldos_favor' => 'Saldos a favor',
        'ventas' => 'Ventas',
        'pedidos' => 'Pedidos',
        'produccion_terminado' => 'Producto terminado',
        'produccion_carga_planta' => 'Carga de planta',
        'produccion_costos' => 'Costos de producción',
        'produccion_despiece' => 'Despiece',
        'produccion_rutas' => 'Rutas',
        'produccion_costeo_teorico' => 'Costeo teórico',
        'ordenes_compra' => 'Órdenes de compra',
    ],

    // What a request asks for (RequestScope); the parts it brings go in parentheses.
    'partes_solicitud' => [
        'clientes' => 'Clientes (con direcciones y contactos)',
        'proveedores' => 'Proveedores (con direcciones y contactos)',
        'articulos' => 'Artículos (con grupos y marcas)',
        'precios' => 'Precios',
        'vendedores' => 'Vendedores',
        'catalogos' => 'Catálogos (grupos de clientes, condiciones de pago, municipios, cuentas contables, centros de costo y unidades de medida)',
    ],

    'estados_solicitud' => [
        'pendiente' => 'Pendiente',
        'en_cola' => 'En cola',
        'tomada' => 'En curso',
        'terminada' => 'Terminada',
        'fallida' => 'Falló',
        'vencida' => 'Venció',
    ],

    'tipos_corrida' => [
        'completa' => 'Nocturna',
        'solicitud' => 'Por solicitud',
        'historico' => 'Carga histórica',
        'complemento' => 'Complemento',
    ],

    'estados_corrida' => [
        'abierta' => 'En curso',
        'cerrada' => 'Terminó bien',
        'fallida' => 'Falló',
        'vencida' => 'Venció',
    ],

];
