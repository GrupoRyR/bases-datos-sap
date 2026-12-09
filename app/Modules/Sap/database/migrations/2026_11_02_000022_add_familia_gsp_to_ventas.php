<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * Adds familia_gsp (OITM.U_GSP_FAMILIA, the product family of the item,
 * only in SGX) to VENTAS (docs/contrato-robot.md, section 10) and recreates
 * v_ventas with it at the end, after codigo_envio: a view only grows at the
 * end. The column is nullable: SDC has no such field, and the batches of a
 * robot that does not send it yet carry null.
 */
return new class extends Migration
{
    protected $connection = 'ventas';

    private const COLUMNS = [
        'tipo_objeto', 'doc_entry', 'numero_documento', 'linea', 'clase_documento', 'estado_documento',
        'fecha_documento', 'fecha_contabilizacion', 'slp_code', 'vendedor', 'canal', 'codigo_cliente', 'cliente',
        'nit', 'ciudad', 'pedido', 'id_pedido_app', 'oc_cliente', 'ciudad_envio', 'direccion_envio', 'marca',
        'familia', 'codigo_articulo', 'descripcion', 'cantidad', 'costo_unitario', 'costo_total', 'precio_lista',
        'precio_unitario', 'total', 'iva', 'ganancia_bruta', 'moneda', 'trm', 'comentarios', 'sincronizado_en',
        'kilos', 'codigo_envio',
    ];

    public function up(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        Schema::table('ventas', function (Blueprint $table) {
            $table->string('familia_gsp')->nullable();
        });

        $this->recreateView([...self::COLUMNS, 'familia_gsp']);
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        $this->recreateView(self::COLUMNS);

        Schema::table('ventas', function (Blueprint $table) {
            $table->dropColumn('familia_gsp');
        });
    }

    /**
     * @param  list<string>  $columns
     */
    private function recreateView(array $columns): void
    {
        $list = implode(', ', ['empresa', ...$columns]);

        DB::statement('DROP VIEW IF EXISTS v_ventas');
        DB::statement("CREATE VIEW v_ventas AS SELECT {$list} FROM ventas");
    }
};
