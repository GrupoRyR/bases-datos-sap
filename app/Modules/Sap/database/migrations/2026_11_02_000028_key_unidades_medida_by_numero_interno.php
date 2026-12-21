<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * unidades_medida is unique by company and numero_interno (UomEntry, SAP's
 * own key; docs/contrato-robot.md, section 5.1), no longer by company and
 * code: a company may have two UomCode that differ only in case (KG and Kg)
 * and the robot upserts and inactivates by UomEntry. The columns and
 * v_unidades_medida do not change.
 *
 * down() brings the code key back; it fails if a company then holds two
 * rows with the same code.
 */
return new class extends Migration
{
    protected $connection = 'maestros';

    public function up(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        Schema::table('unidades_medida', function (Blueprint $table) {
            $table->dropUnique(['empresa', 'codigo']);
            $table->unique(['empresa', 'numero_interno']);
        });
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        Schema::table('unidades_medida', function (Blueprint $table) {
            $table->dropUnique(['empresa', 'numero_interno']);
            $table->unique(['empresa', 'codigo']);
        });
    }
};
