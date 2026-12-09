<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

/**
 * Keeps, with each received batch, the omittable columns its header left
 * out (a JSON list, null when it brought them all). A complemento close
 * (docs/contrato-robot.md, section 10.5) writes on a batch's lines only the
 * columns its header brought, and a left-out column reads as null in the
 * stored rows, the same as a null value.
 */
return new class extends Migration
{
    public function up(): void
    {
        Schema::table('robot_batches', function (Blueprint $table) {
            $table->text('omitted')->nullable();
        });
    }

    public function down(): void
    {
        Schema::table('robot_batches', function (Blueprint $table) {
            $table->dropColumn('omitted');
        });
    }
};
