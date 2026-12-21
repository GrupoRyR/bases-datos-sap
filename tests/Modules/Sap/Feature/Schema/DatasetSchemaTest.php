<?php

use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use Illuminate\Database\QueryException;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/*
| The tables and v_* views of MAESTROS (maestros_sap), CARTERA and
| CUENTAS_POR_PAGAR (cartera_sap), VENTAS, PEDIDOS and PRODUCCION (all in
| ventas_sap): docs/plan-bases-sap.md, section 4, docs/arquitectura.md,
| section 4, and docs/contrato-robot.md, sections 11, 12, 14 and 16.1.
*/

/** The MAESTROS catalogs of Compras, whose views leave out actualizado_en_sap (contract section 16.1). */
const COMPRAS_CATALOGS = [Part::LedgerAccounts, Part::CostCenters, Part::UnitsOfMeasure];

/** @return list<string> */
function sortedColumns(string $connection, string $table): array
{
    $columns = Schema::connection($connection)->getColumnListing($table);
    sort($columns);

    return $columns;
}

/**
 * What a view exposes: the company, the columns of the contract, the flags
 * every master row carries and the sync time. Never the internal id or run.
 *
 * @return list<string>
 */
function expectedViewColumns(Part $part): array
{
    $columns = ['empresa', ...array_keys($part->columns()), 'sincronizado_en'];

    if ($part->dataset() === Dataset::Maestros) {
        $columns = [...$columns, 'activo', ...(in_array($part, COMPRAS_CATALOGS, true) ? [] : ['actualizado_en_sap'])];
    }

    if (in_array($part, [Part::Receivables, Part::AccountsPayable], true)) {
        // The day the overdue days are counted to (contract sections 6 and 14.3).
        $columns[] = 'fecha_corte';
    }

    $columns = array_values(array_unique($columns));
    sort($columns);

    return $columns;
}

/**
 * A valid row for the part, with invented values for the required columns.
 *
 * @return array<string, mixed>
 */
function inventedRow(Part $part, string $company, int|string $key = 'K1'): array
{
    $row = ['empresa' => $company, 'sincronizado_en' => '2026-10-26 02:30:00'];

    foreach ($part->columns() as $name => $column) {
        if (! $column->required) {
            continue;
        }

        $row[$name] = match ($column->type->value) {
            'integer' => is_int($key) ? $key : 1,
            'decimal' => '10.50',
            'quantity' => '2.500000',
            'boolean' => true,
            'date' => '2026-10-25',
            'datetime' => '2026-10-25 09:15:02',
            // MySQL rejects a value longer than the column (direcciones.tipo is 1).
            default => mb_substr(is_string($key) ? $key : 'K1', 0, $column->length ?? 255),
        };
    }

    return $row;
}

it('creates the table of every part on the connection of its dataset', function (Part $part) {
    $connection = $part->dataset()->connection();
    $columns = sortedColumns($connection, $part->table());

    foreach (['id', 'empresa', 'sincronizado_en', 'corrida_id', ...array_keys($part->columns())] as $column) {
        expect($columns)->toContain($column);
    }

    if ($part->dataset() === Dataset::Maestros) {
        expect($columns)->toContain('activo')->toContain('actualizado_en_sap');
    }
})->with(Part::cases());

it('exposes every part through a stable view without internal columns', function (Part $part) {
    expect(sortedColumns($part->dataset()->connection(), $part->view()))->toBe(expectedViewColumns($part));
})->with(Part::cases());

it('keeps one row per company and key in every master table', function (Part $part) {
    $table = DB::connection('maestros')->table($part->table());
    $key = $part->columns()[$part->key()[0]]->type->value === 'integer' ? 7 : 'K7';

    $table->insert(inventedRow($part, 'SGX', $key));
    // The same key in the other company is another row.
    $table->insert(inventedRow($part, 'SDC', $key));

    expect(fn () => $table->insert(inventedRow($part, 'SGX', $key)))->toThrow(QueryException::class);
})->with(Part::forDataset(Dataset::Maestros));

it('treats SAP keys that differ only in case as different rows', function () {
    $addresses = DB::connection('maestros')->table('direcciones');
    $address = fn (string $partner, string $name): array => [
        ...inventedRow(Part::Addresses, 'SGX'),
        'codigo_socio' => $partner,
        'tipo' => 'S',
        'nombre' => $name,
    ];

    $addresses->insert([$address('C001', 'Bodega'), $address('C001', 'BODEGA'), $address('c001', 'Bodega')]);

    expect($addresses->count())->toBe(3);
})->skip(fn () => DB::connection('maestros')->getDriverName() !== 'mysql', 'SQLite compares text with BINARY already; MySQL is checked in CI.');

it('reads a master row through its view', function () {
    DB::connection('maestros')->table('clientes')->insert([
        ...inventedRow(Part::Customers, 'SGX', 'C800123456'),
        'nombre' => 'Ferretería La Llave SAS',
        'corrida_id' => 42,
    ]);

    $row = (array) DB::connection('maestros')->table('v_clientes')->sole();

    expect($row['codigo'])->toBe('C800123456')
        ->and($row['nombre'])->toBe('Ferretería La Llave SAS')
        ->and($row['empresa'])->toBe('SGX')
        ->and((bool) $row['activo'])->toBeTrue()
        ->and($row)->not->toHaveKeys(['id', 'corrida_id']);
});

it('lists the columns of the Compras catalog views in contract order, sincronizado_en last', function (Part $part) {
    expect(Schema::connection('maestros')->getColumnListing($part->view()))
        ->toBe(['empresa', ...array_keys($part->columns()), 'sincronizado_en']);
})->with(COMPRAS_CATALOGS);

it('reads the Compras catalogs through their views without internal columns', function () {
    $maestros = DB::connection('maestros');
    $maestros->table('cuentas_contables')->insert([
        ...inventedRow(Part::LedgerAccounts, 'SGX', '11050501'),
        'nombre' => 'Caja general', 'codigo_formato' => '1-1-05-05-01', 'imputable' => true, 'nivel' => 5,
        'cuenta_padre' => '110505', 'corrida_id' => 42,
    ]);
    $maestros->table('centros_costo')->insert([
        ...inventedRow(Part::CostCenters, 'SDC', 'ADM01'),
        'dimension' => 1, 'valido_desde' => '2026-01-01', 'valido_hasta' => null, 'activo' => false,
    ]);
    $maestros->table('unidades_medida')->insert([...inventedRow(Part::UnitsOfMeasure, 'SGX', 'KG'), 'numero_interno' => 3]);

    $account = (array) $maestros->table('v_cuentas_contables')->sole();
    $center = (array) $maestros->table('v_centros_costo')->sole();
    $unit = (array) $maestros->table('v_unidades_medida')->sole();

    expect($account['codigo'])->toBe('11050501')
        ->and($account['codigo_formato'])->toBe('1-1-05-05-01')
        ->and((bool) $account['imputable'])->toBeTrue()
        ->and((int) $account['nivel'])->toBe(5)
        ->and($account['cuenta_padre'])->toBe('110505')
        ->and($account)->not->toHaveKeys(['id', 'corrida_id', 'actualizado_en_sap'])
        ->and($center['empresa'])->toBe('SDC')
        ->and((int) $center['dimension'])->toBe(1)
        ->and($center['valido_desde'])->toStartWith('2026-01-01')
        ->and($center['valido_hasta'])->toBeNull()
        ->and((bool) $center['activo'])->toBeFalse()
        ->and((int) $unit['numero_interno'])->toBe(3)
        ->and($unit['codigo'])->toBe('KG');
});

it('keeps one unit of measure per company and numero_interno, whatever its code', function () {
    $units = DB::connection('maestros')->table('unidades_medida');
    $unit = fn (string $company, string $code, int $entry): array => [...inventedRow(Part::UnitsOfMeasure, $company, $code), 'numero_interno' => $entry];

    $units->insert([$unit('SDC', 'KG', 111), $unit('SDC', 'Kg', 261), $unit('SDC', 'KG', 262), $unit('SGX', 'KG', 111)]);

    $unique = collect(Schema::connection('maestros')->getIndexes('unidades_medida'))
        ->filter(fn (array $index): bool => $index['unique'] && ! $index['primary'])
        ->map(fn (array $index): array => $index['columns'])
        ->values()->all();

    expect($units->count())->toBe(4)
        ->and($unique)->toBe([['empresa', 'numero_interno']])
        ->and(fn () => $units->insert($unit('SDC', 'UN', 111)))->toThrow(QueryException::class);
});

it('rolls the unidades_medida key back to the code and brings numero_interno again', function () {
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000028_key_unidades_medida_by_numero_interno.php');
    $schema = Schema::connection('maestros');
    $unique = fn (): array => collect($schema->getIndexes('unidades_medida'))
        ->filter(fn (array $index): bool => $index['unique'] && ! $index['primary'])
        ->map(fn (array $index): array => $index['columns'])
        ->values()->all();

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $before = $unique();
    $view = $schema->getColumnListing('v_unidades_medida');

    DB::usingConnection('maestros', fn () => $migration->down());

    expect($unique())->toBe([['empresa', 'codigo']]);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('maestros', fn () => $migration->up());

    expect($unique())->toBe($before)
        ->and($before)->toBe([['empresa', 'numero_interno']])
        ->and($schema->getColumnListing('v_unidades_medida'))->toBe($view);
});

it('rolls the Compras catalog tables and views back and brings them up again', function () {
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000025_create_compras_catalog_tables.php');
    // The newer key of unidades_medida (000028) goes first and comes back last.
    $unitsKey = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000028_key_unidades_medida_by_numero_interno.php');
    $schema = Schema::connection('maestros');
    $names = ['cuentas_contables', 'centros_costo', 'unidades_medida', 'v_cuentas_contables', 'v_centros_costo', 'v_unidades_medida'];

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $before = array_map(fn (string $name): array => $schema->getColumnListing($name), $names);

    DB::usingConnection('maestros', function () use ($migration, $unitsKey) {
        $unitsKey->down();
        $migration->down();
    });

    expect(array_map(fn (string $name): array => $schema->getColumnListing($name), $names))->each->toBe([])
        ->and($schema->getColumnListing('municipios'))->not->toBe([]);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('maestros', function () use ($migration, $unitsKey) {
        $migration->up();
        $unitsKey->up();
    });

    expect(array_map(fn (string $name): array => $schema->getColumnListing($name), $names))->toBe($before);
});

it('keeps one purchase order per company and doc_entry and lists v_ordenes_compra in contract order', function () {
    $orders = DB::connection('maestros')->table('ordenes_compra');
    $order = fn (string $company, int $entry): array => [...inventedRow(Part::PurchaseOrders, $company), 'doc_entry' => $entry];

    $orders->insert([$order('SGX', 7001), $order('SGX', 7002), $order('SDC', 7001)]);

    $row = (array) DB::connection('maestros')->table('v_ordenes_compra')->where('empresa', 'SDC')->sole();

    expect(Schema::connection('maestros')->getColumnListing('v_ordenes_compra'))->toBe([
        'empresa', 'doc_entry', 'numero_documento', 'fecha', 'codigo_proveedor', 'estado', 'cancelada', 'referencia_app',
        'actualizado_en_sap', 'sincronizado_en',
    ])
        ->and($row)->not->toHaveKeys(['id', 'corrida_id', 'activo'])
        ->and($orders->count())->toBe(3)
        ->and(fn () => $orders->insert($order('SGX', 7002)))->toThrow(QueryException::class);
});

it('rolls the ordenes_compra table and view back and brings them up again', function () {
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000027_create_ordenes_compra_table.php');
    $schema = Schema::connection('maestros');
    $names = ['ordenes_compra', 'v_ordenes_compra'];

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $before = array_map(fn (string $name): array => $schema->getColumnListing($name), $names);

    DB::usingConnection('maestros', fn () => $migration->down());

    expect(array_map(fn (string $name): array => $schema->getColumnListing($name), $names))->each->toBe([])
        ->and($schema->getColumnListing('proveedores'))->not->toBe([]);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('maestros', fn () => $migration->up());

    expect(array_map(fn (string $name): array => $schema->getColumnListing($name), $names))->toBe($before);
});

it('keeps many receivable lines of the same document, since CARTERA has no natural key', function () {
    $line = inventedRow(Part::Receivables, 'SGX', 'FV-1001');

    DB::connection('cartera')->table('cartera')->insert([$line, $line]);

    expect(DB::connection('cartera')->table('v_cartera')->count())->toBe(2);
});

it('stores the daily photo of CARTERA by cut-off date and exposes it in a view', function () {
    DB::connection('cartera')->table('cartera_fotos')->insert([
        ...inventedRow(Part::Receivables, 'SDC', 'FV-2002'),
        'fecha_corte' => '2026-10-25',
    ]);

    $columns = sortedColumns('cartera', 'v_cartera_fotos');
    $row = (array) DB::connection('cartera')->table('v_cartera_fotos')->sole();

    expect($columns)->toBe(expectedViewColumns(Part::Receivables))
        ->and($row['fecha_corte'])->toStartWith('2026-10-25')
        ->and($row['empresa'])->toBe('SDC');
});

it('keeps one VENTAS line per company, document type, document and line', function () {
    $sales = DB::connection('ventas')->table('ventas');
    $line = fn (string $company, int $type, int $entry, int $line): array => [
        ...inventedRow(Part::Sales, $company), 'tipo_objeto' => $type, 'doc_entry' => $entry, 'linea' => $line,
    ];

    // An invoice and a credit note may share DocEntry; the other company too.
    $sales->insert([$line('SGX', 13, 500, 0), $line('SGX', 13, 500, 1), $line('SGX', 14, 500, 0), $line('SDC', 13, 500, 0)]);

    expect($sales->count())->toBe(4)
        ->and(fn () => $sales->insert($line('SGX', 13, 500, 1)))->toThrow(QueryException::class);
});

it('stores VENTAS quantities and rates with 6 decimals and reads them through v_ventas', function () {
    DB::connection('ventas')->table('ventas')->insert([
        ...inventedRow(Part::Sales, 'SGX'),
        'cantidad' => '-2.123456',
        'trm' => '4123.456789',
        'total' => '-2380.55',
        'corrida_id' => 42,
    ]);

    $row = (array) DB::connection('ventas')->table('v_ventas')->sole();

    expect((float) $row['cantidad'])->toBe(-2.123456)
        ->and((string) $row['trm'])->toStartWith('4123.456789')
        ->and((float) $row['total'])->toBe(-2380.55)
        ->and($row['empresa'])->toBe('SGX')
        ->and($row)->not->toHaveKeys(['id', 'corrida_id']);
});

it('exposes the gross profit through v_ventas, nullable and with its sign', function () {
    $sales = DB::connection('ventas')->table('ventas');
    $line = fn (int $entry, array $overrides): array => [
        ...inventedRow(Part::Sales, 'SGX'), 'doc_entry' => $entry, ...$overrides,
    ];

    $sales->insert([
        $line(1, ['ganancia_bruta' => '1234567.89']),
        $line(2, ['tipo_objeto' => 14, 'ganancia_bruta' => '-100.50']),
        $line(3, ['ganancia_bruta' => null]),
    ]);

    $profit = DB::connection('ventas')->table('v_ventas')->orderBy('doc_entry')->pluck('ganancia_bruta', 'doc_entry')
        ->map(fn (mixed $value): ?float => $value === null ? null : (float) $value)->all();

    expect($profit)->toBe([1 => 1234567.89, 2 => -100.5, 3 => null])
        ->and(Schema::connection('ventas')->getColumnListing('v_ventas'))->toContain('ganancia_bruta');
});

it('keeps one PEDIDOS line per company, order and line', function () {
    $orders = DB::connection('ventas')->table('pedidos');
    $line = fn (string $company, int $entry, int $line): array => [
        ...inventedRow(Part::Orders, $company), 'doc_entry' => $entry, 'linea' => $line,
    ];

    $orders->insert([$line('SGX', 3859, 0), $line('SGX', 3859, 1), $line('SDC', 3859, 0)]);

    expect($orders->count())->toBe(3)
        ->and(fn () => $orders->insert($line('SGX', 3859, 1)))->toThrow(QueryException::class);
});

it('stores PEDIDOS quantities and rates with 6 decimals and reads them through v_pedidos', function () {
    DB::connection('ventas')->table('pedidos')->insert([
        ...inventedRow(Part::Orders, 'SDC'),
        'dias_atraso' => -12,
        'cantidad_pendiente' => '400.000000',
        'descuento_documento' => '12.345678',
        'trm' => '4123.456789',
        'total_pendiente' => '1234567.89',
        'ganancia_bruta_pendiente' => '-100.50',
        'corrida_id' => 42,
    ]);

    $row = (array) DB::connection('ventas')->table('v_pedidos')->sole();

    expect((float) $row['cantidad_pendiente'])->toBe(400.0)
        ->and((string) $row['descuento_documento'])->toStartWith('12.345678')
        ->and((string) $row['trm'])->toStartWith('4123.456789')
        ->and((float) $row['total_pendiente'])->toBe(1234567.89)
        ->and((float) $row['ganancia_bruta_pendiente'])->toBe(-100.5)
        ->and((int) $row['dias_atraso'])->toBe(-12)
        ->and($row['empresa'])->toBe('SDC')
        ->and($row)->not->toHaveKeys(['id', 'corrida_id']);
});

it('keeps one PRODUCCION row per company and key in the keyed parts', function (Part $part, array $key) {
    $table = DB::connection('ventas')->table($part->table());
    $row = fn (string $company): array => [...inventedRow($part, $company), ...$key];

    $table->insert([$row('SGX'), $row('SDC')]);

    expect(fn () => $table->insert($row('SGX')))->toThrow(QueryException::class);
})->with([
    'produccion_terminado' => [Part::ProductionFinished, ['doc_entry' => 81, 'linea' => 2]],
    'produccion_costeo_teorico' => [Part::StandardCosts, ['codigo_articulo' => 'PT-100']],
]);

it('keeps repeated rows in the PRODUCCION parts without a key', function (Part $part) {
    $table = DB::connection('ventas')->table($part->table());

    $table->insert([inventedRow($part, 'SGX'), inventedRow($part, 'SGX')]);

    expect($table->count())->toBe(2);
})->with([Part::PlantLoad, Part::ProductionCosts, Part::BillOfMaterials, Part::Routings]);

it('stores PRODUCCION quantities with 6 decimals and amounts with 2, and reads them through the views', function () {
    DB::connection('ventas')->table('produccion_carga_planta')->insert([
        ...inventedRow(Part::PlantLoad, 'SGX'),
        'unidades' => '1250.000000',
        'horas' => '3.416667',
        'corrida_id' => 42,
    ]);
    DB::connection('ventas')->table('produccion_costos')->insert([
        ...inventedRow(Part::ProductionCosts, 'SGX'),
        'costo' => '-1525367102.33',
    ]);

    $load = (array) DB::connection('ventas')->table('v_produccion_carga_planta')->sole();
    $cost = (array) DB::connection('ventas')->table('v_produccion_costos')->sole();

    expect((float) $load['unidades'])->toBe(1250.0)
        ->and((string) $load['horas'])->toStartWith('3.416667')
        ->and($load['empresa'])->toBe('SGX')
        ->and($load)->not->toHaveKeys(['id', 'corrida_id'])
        ->and((float) $cost['costo'])->toBe(-1525367102.33);
});

it('adds the new columns at the end of their views, after every older column', function (string $view, array $last) {
    $columns = Schema::connection('maestros')->getColumnListing($view);

    expect(array_slice($columns, -count($last)))->toBe($last);
})->with([
    'v_clientes' => ['v_clientes', ['sincronizado_en', 'contacto_principal', 'tipo_documento']],
    'v_proveedores' => ['v_proveedores', ['sincronizado_en', 'contacto_principal', 'tipo_documento', 'bloqueado', 'correo_contacto']],
    'v_contactos' => ['v_contactos', ['sincronizado_en', 'telefono_2']],
]);

it('rolls contacto_principal and telefono_2 back, leaving the tables and views as they were', function () {
    $latest = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000026_add_compras_columns_to_proveedores.php');
    $later = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000021_add_tipo_documento_to_maestros.php');
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000014_add_contacto_principal_and_telefono_2_to_maestros.php');
    $listing = fn (string $name): array => Schema::connection('maestros')->getColumnListing($name);

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $full = ['v_clientes' => $listing('v_clientes'), 'v_proveedores' => $listing('v_proveedores')];

    // Roll back in order: the Compras columns and tipo_documento go first, as migrate:rollback would.
    // The migrator runs a migration with its connection as the default one.
    DB::usingConnection('maestros', fn () => $latest->down());
    DB::usingConnection('maestros', fn () => $later->down());
    $before = ['v_clientes' => $listing('v_clientes'), 'v_contactos' => $listing('v_contactos')];

    DB::usingConnection('maestros', fn () => $migration->down());

    expect($listing('clientes'))->not->toContain('contacto_principal')
        ->and($listing('proveedores'))->not->toContain('contacto_principal')
        ->and($listing('contactos'))->not->toContain('telefono_2')
        ->and($listing('v_clientes'))->toBe(array_slice($before['v_clientes'], 0, -1))
        ->and($listing('v_contactos'))->toBe(array_slice($before['v_contactos'], 0, -1));

    DB::usingConnection('maestros', fn () => $migration->up());

    expect($listing('v_clientes'))->toBe($before['v_clientes'])
        ->and($listing('v_contactos'))->toBe($before['v_contactos']);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('maestros', fn () => $later->up());
    DB::usingConnection('maestros', fn () => $latest->up());

    expect($listing('v_clientes'))->toBe($full['v_clientes'])
        ->and($listing('v_proveedores'))->toBe($full['v_proveedores']);
});

it('rolls tipo_documento back, leaving clientes, proveedores and their views as they were', function () {
    $later = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000026_add_compras_columns_to_proveedores.php');
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000021_add_tipo_documento_to_maestros.php');
    $listing = fn (string $name): array => Schema::connection('maestros')->getColumnListing($name);

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $full = $listing('v_proveedores');

    // The Compras columns of the suppliers go first, as migrate:rollback would.
    DB::usingConnection('maestros', fn () => $later->down());
    $before = ['v_clientes' => $listing('v_clientes'), 'v_proveedores' => $listing('v_proveedores')];

    DB::usingConnection('maestros', fn () => $migration->down());

    expect($listing('clientes'))->not->toContain('tipo_documento')
        ->and($listing('proveedores'))->not->toContain('tipo_documento')
        ->and($listing('v_clientes'))->toBe(array_slice($before['v_clientes'], 0, -1))
        ->and($listing('v_proveedores'))->toBe(array_slice($before['v_proveedores'], 0, -1));

    DB::usingConnection('maestros', fn () => $migration->up());

    expect($listing('v_clientes'))->toBe($before['v_clientes'])
        ->and($listing('v_proveedores'))->toBe($before['v_proveedores']);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('maestros', fn () => $later->up());

    expect($listing('v_proveedores'))->toBe($full);
});

it('lists the columns of v_proveedores_compras as contract section 16.2 says', function () {
    expect(Schema::connection('maestros')->getColumnListing('v_proveedores_compras'))->toBe([
        'empresa', 'codigo', 'nombre', 'nit', 'tipo_documento', 'activo', 'bloqueado', 'correo', 'actualizado_en_sap', 'sincronizado_en',
    ]);
});

it('shows Compras its suppliers without the employees, with the contact e-mail when the supplier has none', function () {
    $supplier = fn (string $code, array $overrides): array => [...inventedRow(Part::Suppliers, 'SGX', $code), 'corrida_id' => 42, ...$overrides];

    // One insert per row: the rows set different columns.
    $rows = [
        $supplier('P1', ['correo' => 'ventas@uno.test', 'correo_contacto' => 'contacto@uno.test', 'bloqueado' => false, 'nit' => '900111222', 'tipo_documento' => '31']),
        $supplier('P2', ['correo' => null, 'correo_contacto' => 'a@dos.test;b@dos.test', 'bloqueado' => true, 'activo' => false]),
        $supplier('P3', ['correo' => '', 'correo_contacto' => 'contacto@tres.test']),
        $supplier('P4', ['correo' => '   ', 'correo_contacto' => null]),
        $supplier('P5', ['correo' => null, 'correo_contacto' => null, 'bloqueado' => null]),
        $supplier('EM1020304050', ['correo' => 'empleado@empresa.test']),
        $supplier('EMP9', ['correo' => 'otro@empresa.test']),
    ];

    foreach ($rows as $row) {
        DB::connection('maestros')->table('proveedores')->insert($row);
    }

    $rows = DB::connection('maestros')->table('v_proveedores_compras')->orderBy('codigo')->get()
        ->mapWithKeys(fn (object $row): array => [$row->codigo => [
            'correo' => $row->correo,
            'activo' => (bool) $row->activo,
            'bloqueado' => $row->bloqueado === null ? null : (bool) $row->bloqueado,
        ]])->all();
    $first = (array) DB::connection('maestros')->table('v_proveedores_compras')->where('codigo', 'P1')->sole();

    expect($rows)->toBe([
        'P1' => ['correo' => 'ventas@uno.test', 'activo' => true, 'bloqueado' => false],
        'P2' => ['correo' => 'a@dos.test;b@dos.test', 'activo' => false, 'bloqueado' => true],
        'P3' => ['correo' => 'contacto@tres.test', 'activo' => true, 'bloqueado' => null],
        'P4' => ['correo' => null, 'activo' => true, 'bloqueado' => null],
        'P5' => ['correo' => null, 'activo' => true, 'bloqueado' => null],
    ])
        ->and($first['empresa'])->toBe('SGX')
        ->and($first['nit'])->toBe('900111222')
        ->and($first['tipo_documento'])->toBe('31')
        ->and($first)->not->toHaveKeys(['id', 'corrida_id', 'correo_contacto']);
});

it('rolls bloqueado, correo_contacto and v_proveedores_compras back, leaving proveedores and v_proveedores as they were', function () {
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000026_add_compras_columns_to_proveedores.php');
    $schema = Schema::connection('maestros');
    $listing = fn (string $name): array => $schema->getColumnListing($name);

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $before = ['proveedores' => $listing('proveedores'), 'v_proveedores' => $listing('v_proveedores'), 'v_proveedores_compras' => $listing('v_proveedores_compras')];

    DB::usingConnection('maestros', fn () => $migration->down());

    expect($listing('proveedores'))->toBe(array_values(array_diff($before['proveedores'], ['bloqueado', 'correo_contacto'])))
        ->and($listing('v_proveedores'))->toBe(array_slice($before['v_proveedores'], 0, -2))
        ->and(end($before['v_proveedores']))->toBe('correo_contacto')
        ->and($listing('v_proveedores_compras'))->toBe([])
        ->and($listing('clientes'))->not->toContain('bloqueado');

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('maestros', fn () => $migration->up());

    expect([
        'proveedores' => $listing('proveedores'), 'v_proveedores' => $listing('v_proveedores'), 'v_proveedores_compras' => $listing('v_proveedores_compras'),
    ])->toBe($before);
});

it('adds fecha_corte at the end of v_cartera, after every older column', function () {
    $columns = Schema::connection('cartera')->getColumnListing('v_cartera');

    expect(end($columns))->toBe('fecha_corte')
        ->and(array_slice($columns, -2, 1))->toBe(['sincronizado_en']);
});

it('rolls fecha_corte of v_cartera back, leaving the table and view as they were', function () {
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000015_add_fecha_corte_to_cartera.php');
    $listing = fn (string $name): array => Schema::connection('cartera')->getColumnListing($name);
    $before = $listing('v_cartera');

    DB::usingConnection('cartera', fn () => $migration->down());

    expect($listing('cartera'))->not->toContain('fecha_corte')
        ->and($listing('v_cartera'))->toBe(array_slice($before, 0, -1));

    DB::usingConnection('cartera', fn () => $migration->up());

    expect($listing('v_cartera'))->toBe($before);
});

/** The migrations that added columns at the end of v_ventas, oldest first, with the columns each added. */
const VENTAS_ADDED_COLUMNS = [
    '2026_11_02_000017_add_kilos_to_ventas' => ['kilos'],
    '2026_11_02_000018_add_codigo_envio_to_ventas' => ['codigo_envio'],
    '2026_11_02_000022_add_familia_gsp_to_ventas' => ['familia_gsp'],
    '2026_11_02_000023_add_entrega_and_unidad_medida_to_ventas' => ['entrega', 'unidad_medida'],
];

it('adds every new column at the end of v_ventas, after every older column', function () {
    $columns = Schema::connection('ventas')->getColumnListing('v_ventas');

    expect(array_slice($columns, -6))->toBe(['sincronizado_en', 'kilos', 'codigo_envio', 'familia_gsp', 'entrega', 'unidad_medida']);
});

it('rolls a v_ventas migration back, leaving ventas and v_ventas as they were', function (string $name) {
    $load = fn (string $file): object => require base_path("app/Modules/Sap/database/migrations/{$file}.php");
    $migration = $load($name);
    $later = array_map($load, array_slice(array_keys(VENTAS_ADDED_COLUMNS), array_search($name, array_keys(VENTAS_ADDED_COLUMNS), true) + 1));
    $listing = fn (string $table): array => Schema::connection('ventas')->getColumnListing($table);

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it must run here and not inside usingConnection, which would migrate
    // with ventas as the default connection (on MySQL it then finds its tables).
    $full = $listing('v_ventas');

    // Roll back in order: the later migrations go first, as migrate:rollback would.
    foreach (array_reverse($later) as $step) {
        DB::usingConnection('ventas', fn () => $step->down());
    }

    $before = $listing('v_ventas');
    $added = VENTAS_ADDED_COLUMNS[$name];

    DB::usingConnection('ventas', fn () => $migration->down());

    expect(array_intersect($listing('ventas'), $added))->toBe([])
        ->and($listing('v_ventas'))->toBe(array_slice($before, 0, -count($added)));

    DB::usingConnection('ventas', fn () => $migration->up());

    expect($listing('v_ventas'))->toBe($before);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    foreach ($later as $step) {
        DB::usingConnection('ventas', fn () => $step->up());
    }

    expect($listing('v_ventas'))->toBe($full);
})->with(array_keys(VENTAS_ADDED_COLUMNS));

it('keeps one row per company, part, entry and line in CUENTAS_POR_PAGAR', function (Part $part) {
    $table = DB::connection('cartera')->table($part->table());
    $row = fn (string $company, int $line): array => [
        ...inventedRow($part, $company), 'trans_id' => 501, 'no_plazo' => $line,
        ...($part === Part::AccountsPayable ? ['fecha_corte' => '2026-11-30'] : []),
    ];

    // Another line of the entry and the same key in the other company are other rows.
    $table->insert([$row('SGX', 0), $row('SGX', 1), $row('SDC', 0)]);

    expect($table->count())->toBe(3)
        ->and(fn () => $table->insert($row('SGX', 1)))->toThrow(QueryException::class);
})->with([Part::AccountsPayable, Part::SupplierCredits]);

it('stores signed CUENTAS_POR_PAGAR amounts and reads them through the views without internal columns', function () {
    DB::connection('cartera')->table('cuentas_por_pagar')->insert([
        ...inventedRow(Part::AccountsPayable, 'SGX'),
        'saldo' => '-1234567.89', 'por_pagar' => '1234567.89', 'd_mas_180' => '-0.01', 'dias' => -3,
        'fecha_corte' => '2026-11-30', 'corrida_id' => 42,
    ]);
    DB::connection('cartera')->table('saldos_favor')->insert([
        ...inventedRow(Part::SupplierCredits, 'SDC'),
        'saldo' => '500.00', 'por_pagar' => '-500.00', 'corrida_id' => 42,
    ]);

    $owed = (array) DB::connection('cartera')->table('v_cuentas_por_pagar')->sole();
    $credit = (array) DB::connection('cartera')->table('v_saldos_favor')->sole();

    expect((float) $owed['saldo'])->toBe(-1234567.89)
        ->and((float) $owed['por_pagar'])->toBe(1234567.89)
        ->and((float) $owed['d_mas_180'])->toBe(-0.01)
        ->and((int) $owed['dias'])->toBe(-3)
        ->and((float) $credit['por_pagar'])->toBe(-500.0)
        ->and($credit['empresa'])->toBe('SDC')
        ->and($owed)->not->toHaveKeys(['id', 'corrida_id'])
        ->and($credit)->not->toHaveKeys(['id', 'corrida_id', 'fecha_corte']);
});

it('lists the columns of v_cuentas_por_pagar and v_saldos_favor in contract order, fecha_corte last', function () {
    $columns = ['empresa', ...array_keys(Part::AccountsPayable->columns()), 'sincronizado_en'];

    expect(Schema::connection('cartera')->getColumnListing('v_cuentas_por_pagar'))->toBe([...$columns, 'fecha_corte'])
        ->and(Schema::connection('cartera')->getColumnListing('v_saldos_favor'))->toBe($columns);
});

it('stores the daily photo of cuentas_por_pagar by cut-off date, once per company, day and key', function () {
    $photos = DB::connection('cartera')->table('cuentas_por_pagar_fotos');
    $photo = fn (string $company, string $day): array => [
        ...inventedRow(Part::AccountsPayable, $company), 'trans_id' => 501, 'no_plazo' => 0, 'fecha_corte' => $day,
    ];

    $photos->insert([$photo('SGX', '2026-11-28'), $photo('SGX', '2026-11-29'), $photo('SDC', '2026-11-29')]);

    $row = (array) DB::connection('cartera')->table('v_cuentas_por_pagar_fotos')->where('empresa', 'SDC')->sole();

    expect(Schema::connection('cartera')->getColumnListing('v_cuentas_por_pagar_fotos'))
        ->toBe(['empresa', 'fecha_corte', ...array_keys(Part::AccountsPayable->columns()), 'sincronizado_en'])
        ->and($row['fecha_corte'])->toStartWith('2026-11-29')
        ->and($row)->not->toHaveKeys(['id', 'corrida_id'])
        ->and(fn () => $photos->insert($photo('SGX', '2026-11-29')))->toThrow(QueryException::class);
});

it('rolls the CUENTAS_POR_PAGAR tables and views back and brings them up again', function () {
    $migration = require base_path('app/Modules/Sap/database/migrations/2026_11_02_000020_create_cuentas_por_pagar_tables.php');
    $schema = Schema::connection('cartera');
    $names = ['cuentas_por_pagar', 'saldos_favor', 'cuentas_por_pagar_fotos', 'v_cuentas_por_pagar', 'v_saldos_favor', 'v_cuentas_por_pagar_fotos'];

    // The first query of a test migrates the test databases (LazilyRefreshDatabase),
    // so it runs here and not inside usingConnection.
    $before = array_map(fn (string $name): array => $schema->getColumnListing($name), $names);

    DB::usingConnection('cartera', fn () => $migration->down());

    expect(array_map(fn (string $name): array => $schema->getColumnListing($name), $names))->each->toBe([])
        ->and($schema->getColumnListing('cartera'))->not->toBe([]);

    // Leave the schema as the migrations left it: DDL commits on MySQL.
    DB::usingConnection('cartera', fn () => $migration->up());

    expect(array_map(fn (string $name): array => $schema->getColumnListing($name), $names))->toBe($before);
});
