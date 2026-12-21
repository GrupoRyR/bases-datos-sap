<?php

use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use Illuminate\Support\Facades\DB;
use Illuminate\Testing\TestResponse;
use Tests\Modules\Sap\Support\RobotClient;
use Tests\TestCase;

/*
| POST /api/robot/v1/totales (docs/contrato-robot.md, section 13.2): the
| totals the robot compares with SAP. Read only: rows, exact sums and null
| counts per month in VENTAS, the current receivables in CARTERA, the
| active rows per part in MAESTROS and, in CUENTAS_POR_PAGAR, rows, balance
| and null due dates per part and account (section 14.5).
*/

const TOTALS_PATH = '/api/robot/v1/totales';

beforeEach(function () {
    RobotClient::configure();
});

/** @param  array<string, mixed>  $body */
function totals(TestCase $test, array $body): TestResponse
{
    return RobotClient::post($test, TOTALS_PATH, $body);
}

/**
 * A VENTAS line of a company with invented required columns.
 *
 * @param  array<string, mixed>  $overrides
 */
function totalsSale(string $date, string $total, string $quantity = '1.000000', array $overrides = []): void
{
    static $entry = 0;
    $entry++;

    DB::connection('ventas')->table('ventas')->insert(array_merge([
        'empresa' => 'SGX', 'tipo_objeto' => 13, 'doc_entry' => $entry, 'numero_documento' => $entry, 'linea' => 0,
        'clase_documento' => 'factura', 'estado_documento' => 'cerrado', 'fecha_documento' => $date,
        'fecha_contabilizacion' => $date, 'slp_code' => 1, 'codigo_cliente' => 'C1', 'cantidad' => $quantity,
        'total' => $total, 'kilos' => '1.000000', 'codigo_envio' => 'E1', 'sincronizado_en' => now(),
    ], $overrides));
}

function totalsReceivable(string $balance, string $company = 'SGX'): void
{
    DB::connection('cartera')->table('cartera')->insert([
        'empresa' => $company, 'codigo_sn' => 'C1', 'documento' => 'F1', 'fecha_vencimiento' => '2026-10-01',
        'dias' => 10, 'saldo' => $balance, 'sincronizado_en' => now(),
    ]);
}

/** A CUENTAS_POR_PAGAR row of a part, with invented required columns. */
function totalsPayable(string $table, string $account, string $balance, ?string $dueDate = '2026-11-15', string $company = 'SGX'): void
{
    static $entry = 0;
    $entry++;

    DB::connection('cartera')->table($table)->insert([
        'empresa' => $company, 'codigo_sn' => 'PN1', 'cuenta' => $account, 'no_plazo' => 0, 'trans_id' => $entry,
        'fecha_contabilizacion' => '2026-11-01', 'fecha_vencimiento' => $dueDate, 'saldo' => $balance,
        'por_pagar' => str_starts_with($balance, '-') ? substr($balance, 1) : "-{$balance}", 'sincronizado_en' => now(),
        ...($table === 'cuentas_por_pagar' ? ['fecha_corte' => '2026-11-30'] : []),
    ]);
}

/** @param  array<string, mixed>  $extra  Other required columns of the part. */
function totalsMaster(string $table, string $code, bool $active = true, string $company = 'SGX', array $extra = []): void
{
    DB::connection('maestros')->table($table)->insert([
        'empresa' => $company, 'codigo' => $code, 'nombre' => "Fila {$code}", 'activo' => $active, 'sincronizado_en' => now(), ...$extra,
    ]);
}

it('groups VENTAS by posting month, ascending, with rows, exact sums and nulls', function () {
    totalsSale('2026-09-30', '1000.50', '2.500000');
    totalsSale('2026-10-01', '200.00', '1.000000', ['kilos' => null]);
    totalsSale('2026-10-31', '-50.25', '-0.500000', ['tipo_objeto' => 14, 'clase_documento' => 'nota_credito', 'codigo_envio' => null]);
    totalsSale('2026-08-15', '10.00', '1.000000', ['kilos' => null, 'codigo_envio' => null]);

    totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SGX'])->assertOk()->assertExactJson([
        'conjunto' => 'VENTAS',
        'empresa' => 'SGX',
        'grupos' => [
            ['clave' => '2026-08', 'filas' => 1, 'sumas' => ['total' => '10.00', 'cantidad' => '1.000000'], 'nulos' => ['kilos' => 1, 'codigo_envio' => 1]],
            ['clave' => '2026-09', 'filas' => 1, 'sumas' => ['total' => '1000.50', 'cantidad' => '2.500000'], 'nulos' => ['kilos' => 0, 'codigo_envio' => 0]],
            ['clave' => '2026-10', 'filas' => 2, 'sumas' => ['total' => '149.75', 'cantidad' => '0.500000'], 'nulos' => ['kilos' => 1, 'codigo_envio' => 1]],
        ],
    ]);
});

it('adds VENTAS amounts exactly, never as floats', function () {
    // 0.10 + 0.20 drifts as a float (0.30000000000000004); a thousand of them reach 300.00 only if exact.
    foreach (range(1, 500) as $i) {
        totalsSale('2026-10-05', '0.10', '0.100000');
        totalsSale('2026-10-06', '0.20', '0.000001');
    }
    totalsSale('2026-10-07', '12345678901.23', '1234567.123456');

    $group = totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SGX'])->assertOk()->json('grupos.0');

    expect($group['filas'])->toBe(1001)
        ->and($group['sumas'])->toBe(['total' => '12345679051.23', 'cantidad' => '1234617.123956']);
});

it('answers negative sums with a minus sign and exactly 2 and 6 decimals', function () {
    totalsSale('2026-10-05', '-12.5', '-3');

    expect(totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SGX'])->json('grupos.0.sumas'))
        ->toBe(['total' => '-12.50', 'cantidad' => '-3.000000']);
});

it('filters VENTAS by posting date, both ends included', function (array $range, array $months) {
    totalsSale('2026-09-30', '1.00');
    totalsSale('2026-10-01', '2.00');
    totalsSale('2026-10-31', '3.00');
    totalsSale('2026-11-01', '4.00');

    $groups = totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SGX', ...$range])->assertOk()->json('grupos');

    expect(array_map(fn (array $group): array => [$group['clave'], $group['sumas']['total']], $groups))->toBe($months);
})->with([
    'no range' => [[], [['2026-09', '1.00'], ['2026-10', '5.00'], ['2026-11', '4.00']]],
    'from only' => [['desde' => '2026-10-01'], [['2026-10', '5.00'], ['2026-11', '4.00']]],
    'until only' => [['hasta' => '2026-10-31'], [['2026-09', '1.00'], ['2026-10', '5.00']]],
    'one month' => [['desde' => '2026-10-01', 'hasta' => '2026-10-31'], [['2026-10', '5.00']]],
    'one day' => [['desde' => '2026-10-31', 'hasta' => '2026-10-31'], [['2026-10', '3.00']]],
    'nulls are no range' => [['desde' => null, 'hasta' => null], [['2026-09', '1.00'], ['2026-10', '5.00'], ['2026-11', '4.00']]],
]);

it('leaves out the other company and answers no groups when nothing matches', function () {
    totalsSale('2026-10-05', '9.99', '1.000000', ['empresa' => 'SDC']);

    totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SGX'])->assertOk()
        ->assertExactJson(['conjunto' => 'VENTAS', 'empresa' => 'SGX', 'grupos' => []]);

    expect(totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SDC'])->json('grupos.0.sumas.total'))->toBe('9.99');
});

it('totals the current CARTERA of the company in one group', function () {
    totalsReceivable('1000.10');
    totalsReceivable('-200.05');
    totalsReceivable('0.20');
    totalsReceivable('5.00', 'SDC');

    $response = totals($this, ['conjunto' => 'CARTERA', 'empresa' => 'SGX'])->assertOk()->assertExactJson([
        'conjunto' => 'CARTERA',
        'empresa' => 'SGX',
        'grupos' => [['clave' => 'actual', 'filas' => 3, 'sumas' => ['saldo' => '800.25'], 'nulos' => []]],
    ]);

    expect($response->getContent())->toContain('"nulos":{}');
});

it('answers an empty CARTERA with 0 rows and a 0.00 balance', function () {
    totals($this, ['conjunto' => 'CARTERA', 'empresa' => 'SDC'])->assertOk()->assertExactJson([
        'conjunto' => 'CARTERA',
        'empresa' => 'SDC',
        'grupos' => [['clave' => 'actual', 'filas' => 0, 'sumas' => ['saldo' => '0.00'], 'nulos' => []]],
    ]);
});

it('counts the active MAESTROS rows of the company per part, every part in order', function () {
    totalsMaster('clientes', 'C1');
    totalsMaster('clientes', 'C2');
    totalsMaster('clientes', 'C3', active: false);
    totalsMaster('clientes', 'C4', company: 'SDC');
    totalsMaster('marcas', '1');

    $response = totals($this, ['conjunto' => 'MAESTROS', 'empresa' => 'SGX'])->assertOk();
    $groups = $response->json('grupos');

    expect(array_column($groups, 'clave'))->toBe(array_map(fn (Part $part): string => $part->value, Part::forDataset(Dataset::Maestros)))
        ->and(array_column($groups, 'filas', 'clave'))->toMatchArray(['clientes' => 2, 'marcas' => 1, 'proveedores' => 0, 'municipios' => 0])
        ->and($response->getContent())->toContain('{"clave":"proveedores","filas":0,"sumas":{},"nulos":{}}');
});

it('counts the active rows of the Compras catalogs in MAESTROS, with no sums or nulls', function () {
    totalsMaster('cuentas_contables', '11050501', extra: ['imputable' => true]);
    totalsMaster('cuentas_contables', '1105', extra: ['imputable' => false]);
    totalsMaster('cuentas_contables', '2205', active: false, extra: ['imputable' => true]);
    totalsMaster('cuentas_contables', '11050501', company: 'SDC', extra: ['imputable' => true]);
    totalsMaster('unidades_medida', 'KG', extra: ['numero_interno' => 3]);

    $response = totals($this, ['conjunto' => 'MAESTROS', 'empresa' => 'SGX'])->assertOk();
    $groups = array_column($response->json('grupos'), null, 'clave');

    expect(array_slice(array_keys($groups), 12))->toBe(['cuentas_contables', 'centros_costo', 'unidades_medida'])
        ->and(array_column($groups, 'filas', 'clave'))->toMatchArray(['cuentas_contables' => 2, 'centros_costo' => 0, 'unidades_medida' => 1])
        ->and($response->getContent())
        ->toContain('{"clave":"cuentas_contables","filas":2,"sumas":{},"nulos":{}}')
        ->toContain('{"clave":"centros_costo","filas":0,"sumas":{},"nulos":{}}');
});

it('groups CUENTAS_POR_PAGAR by part and account, cxp before sf, accounts ascending', function () {
    totalsPayable('cuentas_por_pagar', '22100505', '-500.25');
    totalsPayable('cuentas_por_pagar', '22050505', '-1000.10', null);
    totalsPayable('cuentas_por_pagar', '22050505', '-0.20');
    totalsPayable('cuentas_por_pagar', '22050505', '-9.99', company: 'SDC');
    totalsPayable('saldos_favor', '22100505', '30.00');
    totalsPayable('saldos_favor', '22050505', '15.50', null);
    totalsPayable('saldos_favor', '22050505', '-0.50');

    totals($this, ['conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SGX'])->assertOk()->assertExactJson([
        'conjunto' => 'CUENTAS_POR_PAGAR',
        'empresa' => 'SGX',
        'grupos' => [
            ['clave' => 'cxp-22050505', 'filas' => 2, 'sumas' => ['saldo' => '-1000.30'], 'nulos' => ['fecha_vencimiento' => 1]],
            ['clave' => 'cxp-22100505', 'filas' => 1, 'sumas' => ['saldo' => '-500.25'], 'nulos' => ['fecha_vencimiento' => 0]],
            ['clave' => 'sf-22050505', 'filas' => 2, 'sumas' => ['saldo' => '15.00'], 'nulos' => ['fecha_vencimiento' => 1]],
            ['clave' => 'sf-22100505', 'filas' => 1, 'sumas' => ['saldo' => '30.00'], 'nulos' => ['fecha_vencimiento' => 0]],
        ],
    ]);
});

it('adds CUENTAS_POR_PAGAR balances exactly and leaves out accounts and parts without rows', function () {
    // -0.10 - 0.20 drifts as a float; a thousand of them reach -150.00 only if exact.
    foreach (range(1, 500) as $i) {
        totalsPayable('cuentas_por_pagar', '22050550', '-0.10', company: 'SDC');
        totalsPayable('cuentas_por_pagar', '22050550', '-0.20', company: 'SDC');
    }
    totalsPayable('cuentas_por_pagar', '22050550', '-12345678901.23', company: 'SDC');
    totalsPayable('saldos_favor', '22100505', '1.00');

    $groups = totals($this, ['conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SDC'])->assertOk()->json('grupos');

    expect($groups)->toBe([
        ['clave' => 'cxp-22050550', 'filas' => 1001, 'sumas' => ['saldo' => '-12345679051.23'], 'nulos' => ['fecha_vencimiento' => 0]],
    ]);
});

it('answers no groups for a company without CUENTAS_POR_PAGAR rows', function () {
    totals($this, ['conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SGX'])->assertOk()
        ->assertExactJson(['conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SGX', 'grupos' => []]);
});

it('changes nothing', function () {
    totalsSale('2026-10-05', '1.00');
    $before = DB::connection('ventas')->table('ventas')->get()->toArray();

    totals($this, ['conjunto' => 'VENTAS', 'empresa' => 'SGX'])->assertOk();

    expect(DB::connection('ventas')->table('ventas')->get()->toArray())->toEqual($before)
        ->and(DB::table('robot_comparisons')->count())->toBe(0);
});

it('refuses what the contract does not allow with 422', function (array $body, string $field) {
    totals($this, $body)->assertUnprocessable()
        ->assertJsonPath('message', 'La consulta no cumple el contrato.')
        ->assertJsonStructure(['errors' => [$field]]);
})->with([
    'unknown dataset' => [['conjunto' => 'INVENTARIO', 'empresa' => 'SGX'], 'conjunto'],
    'COMPRAS' => [['conjunto' => 'COMPRAS', 'empresa' => 'SGX'], 'conjunto'],
    'no dataset' => [['empresa' => 'SGX'], 'conjunto'],
    'PEDIDOS' => [['conjunto' => 'PEDIDOS', 'empresa' => 'SGX'], 'conjunto'],
    'PRODUCCION' => [['conjunto' => 'PRODUCCION', 'empresa' => 'SGX'], 'conjunto'],
    'from on CUENTAS_POR_PAGAR' => [['conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SGX', 'desde' => '2026-10-01'], 'desde'],
    'until on CUENTAS_POR_PAGAR' => [['conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SDC', 'hasta' => '2026-10-01'], 'hasta'],
    'lowercase dataset' => [['conjunto' => 'ventas', 'empresa' => 'SGX'], 'conjunto'],
    'unknown company' => [['conjunto' => 'VENTAS', 'empresa' => 'XYZ'], 'empresa'],
    'no company' => [['conjunto' => 'VENTAS'], 'empresa'],
    'from on CARTERA' => [['conjunto' => 'CARTERA', 'empresa' => 'SGX', 'desde' => '2026-10-01'], 'desde'],
    'until on MAESTROS' => [['conjunto' => 'MAESTROS', 'empresa' => 'SGX', 'hasta' => '2026-10-01'], 'hasta'],
    'not a date' => [['conjunto' => 'VENTAS', 'empresa' => 'SGX', 'desde' => '2026-02-30'], 'desde'],
    'a time' => [['conjunto' => 'VENTAS', 'empresa' => 'SGX', 'hasta' => '2026-10-01T00:00:00-05:00'], 'hasta'],
    'a number' => [['conjunto' => 'VENTAS', 'empresa' => 'SGX', 'desde' => 20261001], 'desde'],
    'from after until' => [['conjunto' => 'VENTAS', 'empresa' => 'SGX', 'desde' => '2026-10-02', 'hasta' => '2026-10-01'], 'hasta'],
]);

it('refuses an unsigned request with the usual 401', function () {
    RobotClient::post($this, TOTALS_PATH, ['conjunto' => 'VENTAS', 'empresa' => 'SGX'], headers: ['X-Robot-Signature' => 'sha256='.str_repeat('a', 64)])
        ->assertUnauthorized()
        ->assertExactJson(['message' => 'Firma inválida.']);
});

it('reads a gzip body signed over the compressed bytes', function () {
    totalsReceivable('1.00');

    RobotClient::post($this, TOTALS_PATH, ['conjunto' => 'CARTERA', 'empresa' => 'SGX'], gzip: true)
        ->assertOk()
        ->assertJsonPath('grupos.0.filas', 1);
});
