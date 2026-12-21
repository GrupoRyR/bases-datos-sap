<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * COMPRAS in maestros_sap, next to MAESTROS (docs/contrato-robot.md,
 * section 16.3): ordenes_compra, one row per purchase order header (OPOR),
 * unique by company and doc_entry. Each close inserts or updates by key and
 * never deletes nor inactivates, so it has no activo column.
 *
 * And its stable view v_ordenes_compra: empresa, the columns of section
 * 16.3 in that order and sincronizado_en; never the internal id or run.
 */
return new class extends Migration
{
    protected $connection = 'maestros';

    private const COLUMNS = [
        'doc_entry', 'numero_documento', 'fecha', 'codigo_proveedor', 'estado', 'cancelada', 'referencia_app',
        'actualizado_en_sap',
    ];

    public function up(): void
    {
        // See the MAESTROS tables migration: db:wipe leaves the connection
        // disconnected and date columns need the server version.
        DB::connection()->reconnectIfMissingConnection();

        Schema::create('ordenes_compra', function (Blueprint $table) {
            $table->id();
            // SGX or SDC.
            $table->string('empresa', 3);
            // OPOR.DocEntry and DocNum.
            $table->integer('doc_entry');
            $table->integer('numero_documento');
            // DocDate.
            $table->date('fecha');
            // CardCode of the supplier.
            $table->string('codigo_proveedor', 50);
            // DocStatus: abierto (O) or cerrado (C).
            $table->string('estado', 10);
            // CANCELED <> N.
            $table->boolean('cancelada');
            // The UDF with the Compras app's number; null until it exists in SAP.
            $table->string('referencia_app', 50)->nullable();
            // UpdateDate and UpdateTS, in Bogota time.
            $table->dateTime('actualizado_en_sap');
            // When the run that last wrote the order was applied.
            $table->dateTime('sincronizado_en');
            // The run (bases_sap) that last wrote the order. Not shown in the view.
            $table->unsignedBigInteger('corrida_id')->nullable();

            $table->unique(['empresa', 'doc_entry']);
            $table->index(['empresa', 'codigo_proveedor']);
        });

        $columns = implode(', ', ['empresa', ...self::COLUMNS, 'sincronizado_en']);

        DB::statement("CREATE VIEW v_ordenes_compra AS SELECT {$columns} FROM ordenes_compra");
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        DB::statement('DROP VIEW IF EXISTS v_ordenes_compra');
        Schema::dropIfExists('ordenes_compra');
    }
};
