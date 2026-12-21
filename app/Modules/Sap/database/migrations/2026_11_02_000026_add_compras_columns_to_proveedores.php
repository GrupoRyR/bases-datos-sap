<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * What Compras needs of the suppliers (docs/contrato-robot.md, section 16.2):
 *
 * - bloqueado (frozenFor = Y) and correo_contacto (the e-mail of the default
 *   contact, as SAP has it) on proveedores, nullable: the batches that
 *   arrive before the robot sends them, and the rows already stored, carry
 *   null. v_proveedores is recreated with both at the end, after
 *   tipo_documento: a view only grows at the end, so the apps that list its
 *   columns keep working. clientes does not get them.
 * - v_proveedores_compras, the only supplier view Compras reads: no phones,
 *   addresses nor contacts, one e-mail (the supplier's own when it has one,
 *   else the contact's, as they come) and no employees (codes starting with
 *   EM; the code is utf8mb4_bin on MySQL, so the match is case-sensitive).
 */
return new class extends Migration
{
    protected $connection = 'maestros';

    /** The columns of v_proveedores as migration 000021 left them. */
    private const COLUMNS = [
        'codigo', 'nombre', 'nombre_extranjero', 'nit', 'grupo_codigo', 'vendedor_codigo',
        'condicion_pago_codigo', 'lista_precios_codigo', 'telefono', 'telefono_2', 'celular', 'correo',
        'ciudad', 'limite_credito', 'socio_vinculado', 'creado_en_sap', 'activo', 'actualizado_en_sap',
        'sincronizado_en', 'contacto_principal', 'tipo_documento',
    ];

    public function up(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        Schema::table('proveedores', function (Blueprint $table) {
            $table->boolean('bloqueado')->nullable();
            $table->string('correo_contacto')->nullable();
        });

        $this->recreateView([...self::COLUMNS, 'bloqueado', 'correo_contacto']);

        DB::statement(<<<'SQL'
            CREATE VIEW v_proveedores_compras AS
            SELECT empresa, codigo, nombre, nit, tipo_documento, activo, bloqueado,
                CASE WHEN TRIM(correo) <> '' THEN correo ELSE correo_contacto END AS correo,
                actualizado_en_sap, sincronizado_en
            FROM proveedores
            WHERE codigo NOT LIKE 'EM%'
            SQL);
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        DB::statement('DROP VIEW IF EXISTS v_proveedores_compras');
        $this->recreateView(self::COLUMNS);

        Schema::table('proveedores', function (Blueprint $table) {
            $table->dropColumn(['bloqueado', 'correo_contacto']);
        });
    }

    /**
     * @param  list<string>  $columns
     */
    private function recreateView(array $columns): void
    {
        $list = implode(', ', ['empresa', ...$columns]);

        DB::statement('DROP VIEW IF EXISTS v_proveedores');
        DB::statement("CREATE VIEW v_proveedores AS SELECT {$list} FROM proveedores");
    }
};
