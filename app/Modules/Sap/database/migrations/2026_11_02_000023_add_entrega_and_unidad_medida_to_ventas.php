<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * Adds entrega (INV1.BaseRef of a line that comes from a delivery) and
 * unidad_medida (INV1/RIN1.unitMsr) to VENTAS (docs/contrato-robot.md,
 * section 10) and recreates v_ventas with them at the end, after
 * familia_gsp: a view only grows at the end. Both are nullable: the batches
 * of a robot that does not send them yet carry null, and the months loaded
 * before are filled by a complemento run (section 10.5).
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
        'kilos', 'codigo_envio', 'familia_gsp',
    ];

    public function up(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        Schema::table('ventas', function (Blueprint $table) {
            $table->string('entrega', 50)->nullable();
            $table->string('unidad_medida', 100)->nullable();
        });

        $this->recreateView([...self::COLUMNS, 'entrega', 'unidad_medida']);
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        $this->recreateView(self::COLUMNS);

        Schema::table('ventas', function (Blueprint $table) {
            $table->dropColumn(['entrega', 'unidad_medida']);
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
