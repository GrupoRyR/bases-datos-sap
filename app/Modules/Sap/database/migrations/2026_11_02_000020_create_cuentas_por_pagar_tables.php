<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * CUENTAS_POR_PAGAR in cartera_sap, next to CARTERA (docs/contrato-robot.md,
 * section 14):
 *
 * - cuentas_por_pagar: what each company owes its suppliers, one row per
 *   journal line, unique by company, entry (trans_id) and line (no_plazo).
 *   Each good close replaces the whole company. It carries fecha_corte, the
 *   day its overdue days are counted to, like CARTERA.
 * - saldos_favor: the supplier balances in the company's favour, the same
 *   columns and key, without fecha_corte.
 * - cuentas_por_pagar_fotos: one photo of cuentas_por_pagar per company and
 *   cut-off date, from the nightly full run. Photos are never deleted.
 *
 * And their stable views, v_cuentas_por_pagar (fecha_corte at the end, as
 * v_cartera), v_saldos_favor and v_cuentas_por_pagar_fotos (fecha_corte
 * after empresa, as v_cartera_fotos), which list their columns one by one.
 */
return new class extends Migration
{
    protected $connection = 'cartera';

    private const COLUMNS = [
        'codigo_sn', 'nombre_sn', 'nit', 'grupo', 'municipio', 'cuenta', 'tipo_doc', 'documento', 'documento_base',
        'referencia_1', 'no_referencia', 'comprador', 'total_plazos', 'no_plazo', 'condicion_pago',
        'fecha_contabilizacion', 'fecha_vencimiento', 'fecha_documento', 'dias', 'limite_credito', 'importe_original',
        'saldo_vencido', 'valor_abonado', 'sin_vencer', 'valor_cheques', 'd_0_30', 'd_31_60', 'd_61_90', 'd_91_120',
        'd_121_150', 'd_151_180', 'd_mas_180', 'saldo', 'rango', 'por_pagar', 'documento_original', 'trans_id',
    ];

    public function up(): void
    {
        // See the MAESTROS tables migration: db:wipe leaves the connection
        // disconnected and date columns need the server version.
        DB::connection()->reconnectIfMissingConnection();

        Schema::create('cuentas_por_pagar', function (Blueprint $table) {
            $this->payables($table);
            // The day the overdue days are counted to: the Bogota date of the run's extraida_en.
            $table->date('fecha_corte');
            // Also serves each close, which deletes the company's rows.
            $table->unique(['empresa', 'trans_id', 'no_plazo']);
            $table->index(['empresa', 'cuenta']);
            $table->index(['empresa', 'codigo_sn']);
        });

        Schema::create('saldos_favor', function (Blueprint $table) {
            $this->payables($table);
            $table->unique(['empresa', 'trans_id', 'no_plazo']);
            $table->index(['empresa', 'cuenta']);
            $table->index(['empresa', 'codigo_sn']);
        });

        Schema::create('cuentas_por_pagar_fotos', function (Blueprint $table) {
            $this->payables($table, photo: true);
            // Also serves replacing the photo of a company and day. Named, since
            // the default name passes MySQL's 64-character limit.
            $table->unique(['empresa', 'fecha_corte', 'trans_id', 'no_plazo'], 'cxp_fotos_empresa_fecha_corte_llave_unique');
        });

        $columns = implode(', ', self::COLUMNS);

        DB::statement("CREATE VIEW v_cuentas_por_pagar AS SELECT empresa, {$columns}, sincronizado_en, fecha_corte FROM cuentas_por_pagar");
        DB::statement("CREATE VIEW v_saldos_favor AS SELECT empresa, {$columns}, sincronizado_en FROM saldos_favor");
        DB::statement("CREATE VIEW v_cuentas_por_pagar_fotos AS SELECT empresa, fecha_corte, {$columns}, sincronizado_en FROM cuentas_por_pagar_fotos");
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        DB::statement('DROP VIEW IF EXISTS v_cuentas_por_pagar_fotos');
        DB::statement('DROP VIEW IF EXISTS v_saldos_favor');
        DB::statement('DROP VIEW IF EXISTS v_cuentas_por_pagar');
        Schema::dropIfExists('cuentas_por_pagar_fotos');
        Schema::dropIfExists('saldos_favor');
        Schema::dropIfExists('cuentas_por_pagar');
    }

    /**
     * The 37 columns of contract section 14.2 plus the company, the run and
     * the sync time; a photo also carries its cut-off date.
     */
    private function payables(Blueprint $table, bool $photo = false): void
    {
        $table->id();
        // SGX or SDC.
        $table->string('empresa', 3);

        if ($photo) {
            // The day the photo stands for: the day before the nightly run.
            $table->date('fecha_corte');
        }

        $table->string('codigo_sn', 50);
        $table->string('nombre_sn')->nullable();
        $table->string('nit', 50)->nullable();
        $table->string('grupo')->nullable();
        $table->string('municipio')->nullable();
        $table->string('cuenta', 50);
        $table->string('tipo_doc', 50)->nullable();
        $table->string('documento', 50)->nullable();
        $table->string('documento_base', 50)->nullable();
        $table->string('referencia_1')->nullable();
        $table->string('no_referencia')->nullable();
        $table->string('comprador')->nullable();
        $table->integer('total_plazos')->nullable();
        // JDT1.Line_ID.
        $table->integer('no_plazo');
        $table->string('condicion_pago')->nullable();
        $table->date('fecha_contabilizacion');
        $table->date('fecha_vencimiento')->nullable();
        $table->date('fecha_documento')->nullable();
        // Days since the due date: positive once due.
        $table->integer('dias')->nullable();

        // With the SAP sign: negative balance and ages in cuentas_por_pagar.
        foreach (['limite_credito', 'importe_original', 'saldo_vencido', 'valor_abonado', 'sin_vencer',
            'valor_cheques', 'd_0_30', 'd_31_60', 'd_61_90', 'd_91_120', 'd_121_150', 'd_151_180', 'd_mas_180'] as $amount) {
            $table->decimal($amount, 19, 2)->nullable();
        }

        $table->decimal('saldo', 19, 2);
        $table->string('rango', 50)->nullable();
        // The balance with the opposite sign, what the app shows.
        $table->decimal('por_pagar', 19, 2);
        $table->string('documento_original')->nullable();
        // JDT1.TransId.
        $table->integer('trans_id');

        // When the run that loaded the line was applied.
        $table->dateTime('sincronizado_en');
        // The run (bases_sap) that loaded the line. Not shown in the views.
        $table->unsignedBigInteger('corrida_id')->nullable();
    }
};
