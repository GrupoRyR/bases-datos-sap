<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Support\Facades\DB;

/**
 * v_empleados, the only object of empleados_sap (docs/guia-apps.md, 1.4):
 * the SGX employees, which SAP keeps as vendors whose code starts with EM,
 * with only what SGX Gastos needs to fill a payment request. cPanel grants
 * per database, so SGX Gastos' read-only user gets SELECT on empleados_sap
 * alone and never sees the rest of MAESTROS (correo, telefono, customers…).
 *
 * The view reads MAESTROS proveedores across databases with SQL SECURITY
 * DEFINER: it runs with the rights of its definer, the app user that runs
 * this migration and holds privileges on both databases. The MAESTROS
 * database name comes from config, never hard-coded.
 *
 * Only MySQL reads another database from a view. On SQLite (local tests,
 * one in-memory database per connection) there is nothing to read across,
 * so up() creates nothing, as other migrations skip MySQL-only steps; CI
 * checks the view on MySQL 8. CREATE OR REPLACE keeps up() safe to run
 * again: the tests re-migrate without wiping this database.
 *
 * Changing the view breaks SGX Gastos: add columns at the end, never rename
 * or drop one, and do it in a new migration.
 */
return new class extends Migration
{
    protected $connection = 'empleados';

    private const COLUMNS = ['empresa', 'codigo', 'nombre', 'nit', 'tipo_documento', 'activo'];

    public function up(): void
    {
        $connection = DB::connection($this->getConnection());

        if ($connection->getDriverName() !== 'mysql') {
            return;
        }

        $grammar = $connection->getQueryGrammar();
        $suppliers = $grammar->wrapTable(config('database.connections.maestros.database').'.proveedores');
        $columns = implode(', ', array_map(fn (string $column): string => $grammar->wrap($column), self::COLUMNS));

        // codigo is utf8mb4_bin in MAESTROS, so the EM prefix is case-sensitive like every SAP key.
        $connection->statement(
            "CREATE OR REPLACE SQL SECURITY DEFINER VIEW v_empleados AS SELECT {$columns} FROM {$suppliers}"
            ." WHERE empresa = 'SGX' AND codigo LIKE 'EM%'"
        );
    }

    public function down(): void
    {
        DB::connection($this->getConnection())->statement('DROP VIEW IF EXISTS v_empleados');
    }
};
