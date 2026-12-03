<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * Adds tipo_documento (OCRD.U_HBT_TipDoc, the Colombian localization's type
 * of the document whose number is nit) to clientes and proveedores
 * (docs/contrato-robot.md, section 5.2), and recreates v_clientes and
 * v_proveedores with it at the end, after contacto_principal: a view only
 * grows at the end, so the apps that list their columns keep working. The
 * column is nullable: the batches that arrive before the robot sends it,
 * and the rows already stored, carry null.
 */
return new class extends Migration
{
    protected $connection = 'maestros';

    private const TABLES = ['clientes', 'proveedores'];

    private const COLUMNS = [
        'codigo', 'nombre', 'nombre_extranjero', 'nit', 'grupo_codigo', 'vendedor_codigo',
        'condicion_pago_codigo', 'lista_precios_codigo', 'telefono', 'telefono_2', 'celular', 'correo',
        'ciudad', 'limite_credito', 'socio_vinculado', 'creado_en_sap', 'activo', 'actualizado_en_sap',
        'sincronizado_en', 'contacto_principal',
    ];

    public function up(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        foreach (self::TABLES as $table) {
            Schema::table($table, function (Blueprint $blueprint) {
                $blueprint->string('tipo_documento', 50)->nullable();
            });

            $this->recreateView($table, [...self::COLUMNS, 'tipo_documento']);
        }
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        foreach (self::TABLES as $table) {
            $this->recreateView($table, self::COLUMNS);

            Schema::table($table, function (Blueprint $blueprint) {
                $blueprint->dropColumn('tipo_documento');
            });
        }
    }

    /**
     * @param  list<string>  $columns
     */
    private function recreateView(string $table, array $columns): void
    {
        $list = implode(', ', ['empresa', ...$columns]);

        DB::statement("DROP VIEW IF EXISTS v_{$table}");
        DB::statement("CREATE VIEW v_{$table} AS SELECT {$list} FROM {$table}");
    }
};
