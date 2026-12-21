<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * The MAESTROS catalogs of Compras in maestros_sap (docs/contrato-robot.md,
 * sections 5 and 16.1): cuentas_contables (OACT), centros_costo (OPRC) and
 * unidades_medida (OUOM). Like the other master tables, every row carries
 * the company, its columns of section 5.2, activo, actualizado_en_sap
 * (always null here: these catalogs do not bring it), sincronizado_en and
 * the run, and is unique by company and code. Rows are never deleted: what
 * stops coming is marked inactive.
 *
 * Their stable views list empresa, the columns of section 5.2 in that order
 * (activo is one of them) and sincronizado_en, as section 16.1 says; never
 * the internal id, run or actualizado_en_sap.
 */
return new class extends Migration
{
    protected $connection = 'maestros';

    /** @var array<string, list<string>> The columns of section 5.2 of each table, in contract order. */
    private const VIEWS = [
        'cuentas_contables' => ['codigo', 'nombre', 'codigo_formato', 'imputable', 'nivel', 'cuenta_padre', 'activo'],
        'centros_costo' => ['codigo', 'nombre', 'dimension', 'valido_desde', 'valido_hasta', 'activo'],
        'unidades_medida' => ['codigo', 'nombre', 'numero_interno', 'activo'],
    ];

    public function up(): void
    {
        // See the MAESTROS tables migration: db:wipe leaves the connection
        // disconnected and date columns need the server version.
        DB::connection()->reconnectIfMissingConnection();

        $this->master('cuentas_contables', function (Blueprint $table) {
            $table->string('codigo', 50);
            $table->string('nombre');
            $table->string('codigo_formato')->nullable();
            // Postable = Y: a detail account, not a title.
            $table->boolean('imputable');
            $table->integer('nivel')->nullable();
            // The parent's AcctCode; null on level 1.
            $table->string('cuenta_padre', 50)->nullable();
        });

        $this->master('centros_costo', function (Blueprint $table) {
            $table->string('codigo', 50);
            $table->string('nombre');
            $table->integer('dimension')->nullable();
            $table->date('valido_desde')->nullable();
            $table->date('valido_hasta')->nullable();
        });

        $this->master('unidades_medida', function (Blueprint $table) {
            $table->string('codigo', 50);
            $table->string('nombre');
            // UomEntry: the number OITM and the document lines use.
            $table->integer('numero_interno');
        });

        foreach (self::VIEWS as $table => $columns) {
            $select = implode(', ', ['empresa', ...$columns, 'sincronizado_en']);

            DB::statement("CREATE VIEW v_{$table} AS SELECT {$select} FROM {$table}");
        }
    }

    public function down(): void
    {
        DB::connection()->reconnectIfMissingConnection();

        foreach (array_reverse(array_keys(self::VIEWS)) as $table) {
            DB::statement("DROP VIEW IF EXISTS v_{$table}");
            Schema::dropIfExists($table);
        }
    }

    /**
     * A master table keyed by company and code: the part columns plus what
     * every master row carries.
     */
    private function master(string $name, Closure $columns): void
    {
        Schema::create($name, function (Blueprint $table) use ($columns) {
            $table->id();
            // SGX or SDC.
            $table->string('empresa', 3);
            $columns($table);

            // SAP codes are case-sensitive; MySQL's default collation would
            // fold "Kg" and "KG" into one row.
            if (Schema::getConnection()->getDriverName() === 'mysql') {
                foreach ($table->getColumns() as $column) {
                    if ($column->get('name') === 'codigo') {
                        $column->collation('utf8mb4_bin');
                    }
                }
            }

            // False once SAP inactivates the row or a run with the part stops bringing it.
            $table->boolean('activo')->default(true);
            // Never brought by these catalogs; kept so every master table has the same flags.
            $table->dateTime('actualizado_en_sap')->nullable();
            // When a closed run last wrote or inactivated the row.
            $table->dateTime('sincronizado_en');
            // The run (bases_sap) that last wrote the row. Not shown in the views.
            $table->unsignedBigInteger('corrida_id')->nullable();

            $table->unique(['empresa', 'codigo']);
        });
    }
};
