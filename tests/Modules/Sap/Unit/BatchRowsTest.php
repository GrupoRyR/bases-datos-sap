<?php

use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Domain\Batches\BatchRows;
use App\Modules\Sap\Domain\Columns\Column;
use Tests\Modules\Sap\Support\RobotClient;

/*
| How a batch's rows are checked and normalized (docs/contrato-robot.md,
| section 4.2): exact columns in any order, one value per column, typed
| values, required columns never null or empty.
*/

/**
 * @param  array<string, mixed>  $overrides
 * @return array{rows: list<list<mixed>>, errors: array<string, string>}
 */
function checkOneCustomer(array $overrides): array
{
    $body = RobotClient::batch(1, Part::Customers, [RobotClient::row(Part::Customers, $overrides)]);

    return BatchRows::check(Part::Customers, $body['columns'], $body['rows']);
}

it('normalizes a valid row into the column order of the part', function () {
    $columns = ['activo', 'codigo', 'nombre', 'actualizado_en_sap', ...array_diff(array_keys(Part::Customers->columns()), ['activo', 'codigo', 'nombre', 'actualizado_en_sap'])];
    $values = array_fill(0, count($columns), null);
    [$values[0], $values[1], $values[2], $values[3]] = [false, '  C800123456 ', 'Ferretería La Llave SAS', '2026-10-23T14:15:02Z'];

    $result = BatchRows::check(Part::Customers, $columns, [$values]);
    $row = array_combine(array_keys(Part::Customers->columns()), $result['rows'][0]);

    expect($result['errors'])->toBe([])
        ->and($row['codigo'])->toBe('C800123456')
        ->and($row['activo'])->toBeFalse()
        // Stored in the app timezone, America/Bogota.
        ->and($row['actualizado_en_sap'])->toBe('2026-10-23 09:15:02');
});

it('requires exactly the columns of the part, without repeats', function (array $columns, string $message) {
    $result = BatchRows::check(Part::Brands, $columns, [[1, 'Acme', true]]);

    expect($result['errors'])->toHaveKey('columns')
        ->and($result['errors']['columns'])->toContain($message);
})->with([
    'missing' => [['codigo', 'nombre'], 'Faltan columnas: activo'],
    'unknown' => [['codigo', 'nombre', 'activo', 'color'], 'Columnas desconocidas: color'],
    'repeated' => [['codigo', 'nombre', 'nombre'], 'Columnas repetidas: nombre'],
]);

it('refuses a row without one value per column', function () {
    $result = BatchRows::check(Part::Brands, ['codigo', 'nombre', 'activo'], [[1, 'Acme']]);

    expect($result['errors'])->toBe(['rows.0' => 'La fila debe traer un valor por columna.']);
});

it('checks every type as the contract says', function (array $overrides, string $column, string $message) {
    expect(checkOneCustomer($overrides)['errors'])->toBe(["rows.0.{$column}" => $message]);
})->with([
    'required null' => [['nombre' => null], 'nombre', 'Es obligatoria.'],
    'required blank' => [['nombre' => '   '], 'nombre', 'Es obligatoria.'],
    'text as number' => [['nit' => 800123456], 'nit', 'Debe ser texto.'],
    'text over 4,000' => [['ciudad' => str_repeat('a', 4001)], 'ciudad', 'Pasa de 4.000 caracteres.'],
    'key over its length' => [['codigo' => str_repeat('C', 51)], 'codigo', 'Pasa de 50 caracteres.'],
    'integer as text' => [['grupo_codigo' => '100'], 'grupo_codigo', 'Debe ser un entero.'],
    'integer out of range' => [['grupo_codigo' => 3000000000], 'grupo_codigo', 'Debe ser un entero.'],
    'amount as number' => [['limite_credito' => 1000.5], 'limite_credito', 'Debe ser un monto como texto, con punto y hasta 2 decimales.'],
    'amount with comma' => [['limite_credito' => '1.000,50'], 'limite_credito', 'Debe ser un monto como texto, con punto y hasta 2 decimales.'],
    'amount with 3 decimals' => [['limite_credito' => '10.505'], 'limite_credito', 'Debe ser un monto como texto, con punto y hasta 2 decimales.'],
    'boolean as text' => [['activo' => 'Y'], 'activo', 'Debe ser true o false.'],
    'impossible date' => [['creado_en_sap' => '2026-02-30'], 'creado_en_sap', 'Debe ser una fecha AAAA-MM-DD.'],
    'time without offset' => [['actualizado_en_sap' => '2026-10-23T09:15:02'], 'actualizado_en_sap', 'Debe ser una hora ISO 8601 con zona.'],
]);

it('enforces the minimum of an integer column', function () {
    $result = BatchRows::check(Part::SalesPeople, ['codigo', 'nombre', 'correo', 'celular', 'activo'], [[-1, 'Sin vendedor', null, null, true]]);

    expect($result['errors'])->toBe(['rows.0.codigo' => 'Debe ser mayor o igual a 0.']);
});

it('cuts optional text to its column and keeps negative amounts', function () {
    $result = checkOneCustomer(['nombre_extranjero' => str_repeat('n', 300), 'limite_credito' => '-1234567.8']);
    $row = array_combine(array_keys(Part::Customers->columns()), $result['rows'][0]);

    expect($result['errors'])->toBe([])
        ->and(mb_strlen($row['nombre_extranjero']))->toBe(255)
        ->and($row['limite_credito'])->toBe('-1234567.8');
});

it('reports at most 50 errors', function () {
    $rows = array_fill(0, 60, RobotClient::row(Part::Customers, ['nombre' => null]));
    $body = RobotClient::batch(1, Part::Customers, $rows);

    expect(BatchRows::check(Part::Customers, $body['columns'], $body['rows'])['errors'])->toHaveCount(50);
});

it('hashes the key of a row so equal keys match exactly', function () {
    $key = fn (array $overrides): string => BatchRows::keyHash(Part::Addresses, BatchRows::check(
        Part::Addresses,
        array_keys(Part::Addresses->columns()),
        [array_values(RobotClient::row(Part::Addresses, $overrides))],
    )['rows'][0]);

    expect($key(['nombre' => 'Bodega']))->toBe($key(['nombre' => 'Bodega', 'calle' => 'Cra 7']))
        ->and($key(['nombre' => 'Bodega']))->not->toBe($key(['nombre' => 'BODEGA']));
});

/**
 * @param  array<string, mixed>  $overrides
 * @return array{rows: list<list<mixed>>, errors: array<string, string>}
 */
function checkOneSale(array $overrides): array
{
    $body = RobotClient::batch(1, Part::Sales, [RobotClient::row(Part::Sales, $overrides)]);

    return BatchRows::check(Part::Sales, $body['columns'], $body['rows']);
}

it('keeps quantities and rates with up to 6 decimals and negative credit note amounts', function () {
    $result = checkOneSale([
        'tipo_objeto' => 14, 'cantidad' => '-2.500000', 'trm' => '4123.456789',
        'costo_total' => '-1500.25', 'total' => '-2380.00', 'iva' => '-380', 'precio_unitario' => '952.38',
    ]);
    $row = array_combine(array_keys(Part::Sales->columns()), $result['rows'][0]);

    expect($result['errors'])->toBe([])
        ->and($row['cantidad'])->toBe('-2.500000')
        ->and($row['trm'])->toBe('4123.456789')
        ->and($row['total'])->toBe('-2380.00')
        ->and($row['iva'])->toBe('-380');
});

it('checks quantities and rates as decimal text with up to 6 decimals', function (mixed $value) {
    expect(checkOneSale(['cantidad' => $value])['errors'])
        ->toBe(['rows.0.cantidad' => 'Debe ser una cantidad como texto, con punto y hasta 6 decimales.']);
})->with([
    'as number' => [2.5],
    'with 7 decimals' => ['2.5000001'],
    'with comma' => ['2,5'],
    'over 13 digits' => ['12345678901234'],
]);

it('lets a VENTAS header leave out ganancia_bruta and fills it with null', function () {
    $body = RobotClient::batch(1, Part::Sales, [RobotClient::row(Part::Sales)]);
    $position = array_search('ganancia_bruta', $body['columns'], true);
    unset($body['columns'][$position], $body['rows'][0][$position]);

    $result = BatchRows::check(Part::Sales, array_values($body['columns']), [array_values($body['rows'][0])]);
    $row = array_combine(array_keys(Part::Sales->columns()), $result['rows'][0]);

    expect($result['errors'])->toBe([])
        ->and(array_keys($row))->toContain('ganancia_bruta')
        ->and($row['ganancia_bruta'])->toBeNull()
        ->and($row['total'])->toBe('1000.50');
});

it('only lets the transition columns be left out', function () {
    // The exceptions of contract section 4.2. If this fails, widening it is a contract change: the user approves it first.
    $omittable = [];

    foreach (Part::cases() as $part) {
        $omittable[$part->value] = array_keys(array_filter($part->columns(), fn (Column $column): bool => $column->omittable));
    }

    expect(array_filter($omittable))->toBe([
        'clientes' => ['contacto_principal', 'tipo_documento'],
        'proveedores' => ['contacto_principal', 'tipo_documento', 'bloqueado', 'correo_contacto'],
        'contactos' => ['telefono_2'],
        'ventas' => ['ganancia_bruta', 'kilos', 'codigo_envio', 'familia_gsp', 'entrega', 'unidad_medida'],
    ]);
});

it('keeps amounts of VENTAS to 2 decimals', function () {
    expect(checkOneSale(['total' => '10.505'])['errors'])
        ->toBe(['rows.0.total' => 'Debe ser un monto como texto, con punto y hasta 2 decimales.']);
});

it('lets a partner header leave out contacto_principal or tipo_documento and a contact header leave out telefono_2', function (Part $part, string $column) {
    $body = RobotClient::batch(1, $part, [RobotClient::row($part, [$column => 'Kept'])]);
    $position = array_search($column, $body['columns'], true);
    $columns = array_values(array_diff($body['columns'], [$column]));
    $values = $body['rows'][0];
    unset($values[$position]);

    $without = BatchRows::check($part, $columns, [array_values($values)]);
    $with = BatchRows::check($part, $body['columns'], $body['rows']);

    expect($without['errors'])->toBe([])
        ->and(array_combine(array_keys($part->columns()), $without['rows'][0])[$column])->toBeNull()
        ->and($with['errors'])->toBe([])
        ->and(array_combine(array_keys($part->columns()), $with['rows'][0])[$column])->toBe('Kept');
})->with([
    'clientes' => [Part::Customers, 'contacto_principal'],
    'proveedores' => [Part::Suppliers, 'contacto_principal'],
    'contactos' => [Part::Contacts, 'telefono_2'],
    'clientes tipo_documento' => [Part::Customers, 'tipo_documento'],
    'proveedores tipo_documento' => [Part::Suppliers, 'tipo_documento'],
    'proveedores correo_contacto' => [Part::Suppliers, 'correo_contacto'],
]);

it('lets a supplier header leave out bloqueado, which then reads as null', function () {
    $body = RobotClient::batch(1, Part::Suppliers, [RobotClient::row(Part::Suppliers, ['bloqueado' => true])]);
    $position = array_search('bloqueado', $body['columns'], true);
    $values = $body['rows'][0];
    unset($values[$position]);

    $without = BatchRows::check(Part::Suppliers, array_values(array_diff($body['columns'], ['bloqueado'])), [array_values($values)]);
    $with = BatchRows::check(Part::Suppliers, $body['columns'], $body['rows']);

    expect($without['errors'])->toBe([])
        ->and(array_combine(array_keys(Part::Suppliers->columns()), $without['rows'][0])['bloqueado'])->toBeNull()
        ->and($with['errors'])->toBe([])
        ->and(array_combine(array_keys(Part::Suppliers->columns()), $with['rows'][0])['bloqueado'])->toBeTrue();
});

it('refuses bloqueado and correo_contacto in a customer header, since only suppliers carry them', function (string $column) {
    $body = RobotClient::batch(1, Part::Customers, [RobotClient::row(Part::Customers)]);

    $result = BatchRows::check(Part::Customers, [...$body['columns'], $column], [[...$body['rows'][0], null]]);

    expect($result['errors'])->not->toBe([]);
})->with(['bloqueado', 'correo_contacto']);

it('cuts the document type of a partner to 50 characters, as OCRD.U_HBT_TipDoc', function (Part $part) {
    $body = RobotClient::batch(1, $part, [RobotClient::row($part, ['tipo_documento' => str_repeat('C', 51)])]);
    $checked = BatchRows::check($part, $body['columns'], $body['rows']);

    expect($checked['errors'])->toBe([])
        ->and(array_combine(array_keys($part->columns()), $checked['rows'][0])['tipo_documento'])->toBe(str_repeat('C', 50));
})->with([
    'clientes' => [Part::Customers],
    'proveedores' => [Part::Suppliers],
]);

it('lets a VENTAS header leave out kilos, keeps a negative weight and checks it as a quantity', function () {
    $body = RobotClient::batch(1, Part::Sales, [RobotClient::row(Part::Sales, ['kilos' => '-12.500000'])]);
    $position = array_search('kilos', $body['columns'], true);
    $columns = array_values(array_diff($body['columns'], ['kilos']));
    $values = $body['rows'][0];
    unset($values[$position]);

    $without = BatchRows::check(Part::Sales, $columns, [array_values($values)]);
    $with = BatchRows::check(Part::Sales, $body['columns'], $body['rows']);
    $named = fn (array $row): array => array_combine(array_keys(Part::Sales->columns()), $row);

    expect($without['errors'])->toBe([])
        ->and($named($without['rows'][0])['kilos'])->toBeNull()
        ->and($with['errors'])->toBe([])
        ->and($named($with['rows'][0])['kilos'])->toBe('-12.500000')
        ->and(checkOneSale(['kilos' => 12.5])['errors'])
        ->toBe(['rows.0.kilos' => 'Debe ser una cantidad como texto, con punto y hasta 6 decimales.']);
});
