<?php

use Illuminate\Database\Query\Builder;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/*
| v_empleados, in its own database (empleados_sap), for SGX Gastos: only the
| SGX vendors whose code starts with EM, and only the columns that app needs.
| It reads MAESTROS proveedores across databases, which only MySQL does, so
| the view exists only on MySQL and these tests run in CI (MySQL 8).
*/

/** @return list<string> */
function employeeViewColumns(): array
{
    return ['empresa', 'codigo', 'nombre', 'nit', 'tipo_documento', 'activo'];
}

/**
 * The view read through the maestros connection, so it sees the rows the
 * test inserted inside its (uncommitted) maestros transaction.
 */
function employeeViewQuery(): Builder
{
    $database = config('database.connections.empleados.database');

    return DB::connection('maestros')->table("{$database}.v_empleados");
}

/**
 * Stores a MAESTROS proveedores row with invented values.
 *
 * @param  array<string, mixed>  $overrides
 */
function storeEmployeeViewSupplier(string $company, string $code, array $overrides = []): void
{
    DB::connection('maestros')->table('proveedores')->insert([
        'empresa' => $company,
        'codigo' => $code,
        'nombre' => "Proveedor {$code}",
        'nit' => '900000001',
        'tipo_documento' => '31',
        'correo' => 'compras@example.test',
        'telefono' => '6010000000',
        'celular' => '3000000000',
        'activo' => true,
        'sincronizado_en' => '2026-12-04 02:30:00',
        'corrida_id' => 42,
        ...$overrides,
    ]);
}

function employeeViewNeedsMysql(): bool
{
    return DB::connection('empleados')->getDriverName() !== 'mysql';
}

it('points the empleados and tesoreria connections at their own databases', function (string $name, string $variable) {
    expect(DB::connection($name)->getDatabaseName())->toBe(env($variable))
        ->and(config("database.connections.{$name}.driver"))->toBe(config('database.connections.maestros.driver'));
})->with([
    'empleados' => ['empleados', 'DB_EMPLEADOS_DATABASE'],
    'tesoreria' => ['tesoreria', 'DB_TESORERIA_DATABASE'],
]);

it('creates v_empleados in empleados_sap with exactly the columns SGX Gastos reads', function () {
    expect(Schema::connection('empleados')->getColumnListing('v_empleados'))->toBe(employeeViewColumns())
        ->and(Schema::connection('maestros')->hasView('v_empleados'))->toBeFalse();
})->skip(fn (): bool => employeeViewNeedsMysql(), 'Cross-database views exist only on MySQL; checked in CI.');

it('runs v_empleados with the rights of its definer, so its reader needs no grant on maestros_sap', function () {
    $view = (array) DB::connection('empleados')->selectOne(
        'select security_type as security from information_schema.views where table_schema = database() and table_name = ?',
        ['v_empleados'],
    );

    expect($view['security'])->toBe('DEFINER');
})->skip(fn (): bool => employeeViewNeedsMysql(), 'Cross-database views exist only on MySQL; checked in CI.');

it('lists only the SGX vendors whose code starts with EM', function () {
    storeEmployeeViewSupplier('SGX', 'EM9001');
    storeEmployeeViewSupplier('SGX', 'EM9002');
    storeEmployeeViewSupplier('SGX', 'PN9001');
    // The prefix is case-sensitive, like every SAP key.
    storeEmployeeViewSupplier('SGX', 'em9003');
    // An SDC employee is not an SGX employee.
    storeEmployeeViewSupplier('SDC', 'EM9001');

    expect(employeeViewQuery()->orderBy('codigo')->pluck('codigo')->all())->toBe(['EM9001', 'EM9002'])
        ->and(employeeViewQuery()->distinct()->pluck('empresa')->all())->toBe(['SGX']);
})->skip(fn (): bool => employeeViewNeedsMysql(), 'Cross-database views exist only on MySQL; checked in CI.');

it('reflects activo and tipo_documento and never exposes other columns', function () {
    storeEmployeeViewSupplier('SGX', 'EM9001', ['nombre' => 'Empleada Inventada', 'nit' => '1000009001', 'tipo_documento' => '13']);
    storeEmployeeViewSupplier('SGX', 'EM9002', ['activo' => false, 'tipo_documento' => null]);

    $rows = employeeViewQuery()->orderBy('codigo')->get()->map(fn (object $row): array => (array) $row)->all();

    expect(array_keys($rows[0]))->toBe(employeeViewColumns())
        ->and($rows[0])->toMatchArray([
            'empresa' => 'SGX', 'codigo' => 'EM9001', 'nombre' => 'Empleada Inventada',
            'nit' => '1000009001', 'tipo_documento' => '13',
        ])
        ->and((bool) $rows[0]['activo'])->toBeTrue()
        ->and((bool) $rows[1]['activo'])->toBeFalse()
        ->and($rows[1]['tipo_documento'])->toBeNull()
        ->and($rows[0])->not->toHaveKeys(['id', 'corrida_id', 'correo', 'telefono', 'celular', 'sincronizado_en']);
})->skip(fn (): bool => employeeViewNeedsMysql(), 'Cross-database views exist only on MySQL; checked in CI.');

it('creates no view where the engine cannot read another database', function () {
    expect(Schema::connection('empleados')->getViews())->toBe([]);
})->skip(fn (): bool => ! employeeViewNeedsMysql(), 'MySQL creates the view; see the tests above.');
