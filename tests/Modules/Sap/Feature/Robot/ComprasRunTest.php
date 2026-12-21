<?php

use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Domain\Runs\RunState;
use App\Modules\Sap\Models\Run;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Tests\Modules\Sap\Support\RobotClient;
use Tests\TestCase;

/*
| A COMPRAS run (docs/contrato-robot.md, sections 4 and 16.3): the purchase
| order headers of a company (ordenes_compra), always in mode todo, with a
| ventana_desde between 2026-01-01 and tomorrow. A row older than the window
| is fine (it came by its UpdateDate). The close upserts by company and
| doc_entry and never deletes nor inactivates; it may come empty.
*/

beforeEach(function () {
    RobotClient::configure();
    Carbon::setTestNow(Carbon::parse('2026-12-21 10:00:00', 'America/Bogota'));
});

/**
 * The start body of a COMPRAS run of SGX.
 *
 * @param  array<string, mixed>  $overrides
 * @return array<string, mixed>
 */
function comprasRun(array $overrides = []): array
{
    return array_merge([
        'conjunto' => 'COMPRAS',
        'empresa' => 'SGX',
        'tipo' => 'solicitud',
        'partes' => ['ordenes_compra' => 'todo'],
        'solicitudes' => [],
        'ventana_desde' => '2026-11-24',
        'extraida_en' => '2026-12-21T09:58:00-05:00',
    ], $overrides);
}

/**
 * A purchase order header as the robot sends it. Invented values only.
 *
 * @param  array<string, mixed>  $overrides
 * @return array<string, mixed>
 */
function purchaseOrder(int $entry, array $overrides = []): array
{
    return RobotClient::row(Part::PurchaseOrders, [
        'doc_entry' => $entry,
        'numero_documento' => 90000 + $entry,
        'fecha' => '2026-12-01',
        'codigo_proveedor' => 'P900111222',
        'estado' => 'abierto',
        'cancelada' => false,
        'actualizado_en_sap' => '2026-12-20T15:30:00-05:00',
        ...$overrides,
    ]);
}

/**
 * Opens a COMPRAS run, sends the orders in one batch (none if empty) and closes it.
 *
 * @param  list<array<string, mixed>>  $orders
 * @param  array<string, mixed>  $overrides
 * @return array<string, mixed> The close response.
 */
function closeComprasRun(TestCase $test, array $orders, array $overrides = []): array
{
    $run = (int) RobotClient::post($test, '/api/robot/v1/corridas', comprasRun($overrides))->assertCreated()->json('run_id');

    if ($orders !== []) {
        RobotClient::post($test, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(1, Part::PurchaseOrders, $orders))->assertCreated();
    }

    $whole = ($overrides['tipo'] ?? 'solicitud') === 'completa';

    return RobotClient::post($test, "/api/robot/v1/corridas/{$run}/cerrar", [
        'batches' => $orders === [] ? 0 : 1,
        'filas' => ['ordenes_compra' => count($orders)],
        ...($whole ? ['conteo_sap' => ['ordenes_compra' => count($orders)]] : []),
    ])->assertOk()->json();
}

/** @return array<string, array<string, mixed>> The stored orders, keyed by "company-doc_entry". */
function storedPurchaseOrders(): array
{
    return DB::connection('maestros')->table('v_ordenes_compra')->orderBy('empresa')->orderBy('doc_entry')->get()
        ->mapWithKeys(fn (object $row): array => ["{$row->empresa}-{$row->doc_entry}" => [
            'estado' => $row->estado,
            'cancelada' => (bool) $row->cancelada,
            'numero_documento' => (int) $row->numero_documento,
        ]])->all();
}

it('opens a COMPRAS run with its window, for either company and as the nightly run', function (array $overrides) {
    RobotClient::post($this, '/api/robot/v1/corridas', comprasRun($overrides))->assertCreated();

    expect(Run::sole()->ventana_desde?->toDateString())->toBe($overrides['ventana_desde'] ?? '2026-11-24');
})->with([
    'request of SGX' => [[]],
    'nightly run of SDC' => [['empresa' => 'SDC', 'tipo' => 'completa']],
    'initial load from 2026-11-01' => [['ventana_desde' => '2026-11-01']],
    'earliest window' => [['ventana_desde' => '2026-01-01']],
    'window starting tomorrow' => [['ventana_desde' => '2026-12-22']],
]);

it('refuses a COMPRAS run the contract does not allow with 422', function (array $overrides, string $field) {
    RobotClient::post($this, '/api/robot/v1/corridas', comprasRun($overrides))
        ->assertUnprocessable()
        ->assertJsonValidationErrorFor($field);

    expect(Run::count())->toBe(0);
})->with([
    'window before 2026' => [['ventana_desde' => '2025-12-31'], 'ventana_desde'],
    'window after tomorrow' => [['ventana_desde' => '2026-12-23'], 'ventana_desde'],
    'no window' => [['ventana_desde' => null], 'ventana_desde'],
    'window that is not a date' => [['ventana_desde' => '2026-02-30'], 'ventana_desde'],
    'end of window' => [['ventana_hasta' => '2026-11-30'], 'ventana_hasta'],
    'cut-off date' => [['fecha_corte' => '2026-12-20'], 'fecha_corte'],
    'orders in changes' => [['partes' => ['ordenes_compra' => 'cambios']], 'partes.ordenes_compra'],
    'historical run' => [['tipo' => 'historico'], 'tipo'],
    'complemento run' => [['tipo' => 'complemento'], 'tipo'],
    'part of MAESTROS' => [['partes' => ['proveedores' => 'todo']], 'partes.proveedores'],
    'nightly run without the orders' => [['tipo' => 'completa', 'partes' => []], 'partes'],
]);

it('refuses a window on MAESTROS, now that COMPRAS lives next to it', function () {
    RobotClient::post($this, '/api/robot/v1/corridas', comprasRun([
        'conjunto' => 'MAESTROS', 'partes' => ['proveedores' => 'todo'],
    ]))->assertUnprocessable()->assertJsonValidationErrorFor('ventana_desde');
});

it('accepts an order dated before the window, which came by its UpdateDate', function () {
    closeComprasRun($this, [purchaseOrder(1, ['fecha' => '2026-03-15', 'estado' => 'cerrado'])]);

    expect(storedPurchaseOrders())->toBe(['SGX-1' => ['estado' => 'cerrado', 'cancelada' => false, 'numero_documento' => 90001]]);
});

it('refuses an estado other than abierto or cerrado', function () {
    $run = (int) RobotClient::post($this, '/api/robot/v1/corridas', comprasRun())->assertCreated()->json('run_id');

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(1, Part::PurchaseOrders, [purchaseOrder(1, ['estado' => 'O'])]))
        ->assertUnprocessable()
        ->assertJsonValidationErrorFor('rows.0.estado');
});

it('stores the orders of a run with every column of the contract', function () {
    closeComprasRun($this, [purchaseOrder(5, ['referencia_app' => 'CMP-2026-0005'])]);

    $order = (array) DB::connection('maestros')->table('ordenes_compra')->sole();

    expect($order['empresa'])->toBe('SGX')
        ->and((int) $order['doc_entry'])->toBe(5)
        ->and((int) $order['numero_documento'])->toBe(90005)
        ->and($order['fecha'])->toStartWith('2026-12-01')
        ->and($order['codigo_proveedor'])->toBe('P900111222')
        ->and($order['estado'])->toBe('abierto')
        ->and((bool) $order['cancelada'])->toBeFalse()
        ->and($order['referencia_app'])->toBe('CMP-2026-0005')
        ->and($order['actualizado_en_sap'])->toStartWith('2026-12-20 15:30:00')
        ->and($order['sincronizado_en'])->toStartWith('2026-12-21 10:00:00')
        ->and((int) $order['corrida_id'])->toBe(Run::sole()->id);
});

it('updates an order that comes again and never deletes the ones that did not come, nor the other company', function () {
    closeComprasRun($this, [purchaseOrder(1), purchaseOrder(2)]);
    closeComprasRun($this, [purchaseOrder(1)], ['empresa' => 'SDC']);

    closeComprasRun($this, [purchaseOrder(2, ['estado' => 'cerrado', 'cancelada' => true]), purchaseOrder(3)]);

    expect(storedPurchaseOrders())->toBe([
        'SDC-1' => ['estado' => 'abierto', 'cancelada' => false, 'numero_documento' => 90001],
        'SGX-1' => ['estado' => 'abierto', 'cancelada' => false, 'numero_documento' => 90001],
        'SGX-2' => ['estado' => 'cerrado', 'cancelada' => true, 'numero_documento' => 90002],
        'SGX-3' => ['estado' => 'abierto', 'cancelada' => false, 'numero_documento' => 90003],
    ]);
});

it('closes an empty run, which changes nothing', function () {
    closeComprasRun($this, [purchaseOrder(1)]);
    $before = DB::connection('maestros')->table('ordenes_compra')->get()->map(fn (object $row): array => (array) $row)->all();

    closeComprasRun($this, []);

    expect(Run::orderByDesc('id')->first()->estado)->toBe(RunState::Closed)
        ->and(DB::connection('maestros')->table('ordenes_compra')->get()->map(fn (object $row): array => (array) $row)->all())->toBe($before);
});

it('counts the nightly run with the rows this close wrote, not the older ones', function () {
    closeComprasRun($this, [purchaseOrder(1), purchaseOrder(2), purchaseOrder(3)]);

    $response = closeComprasRun($this, [purchaseOrder(3), purchaseOrder(4)], ['tipo' => 'completa']);

    expect($response['conteo'])->toBe(['ordenes_compra' => [
        'sap' => 2, 'recibidas' => 2, 'activas_recibidas' => 2, 'activas_mysql' => 2, 'cuadra' => true,
    ]])
        ->and(DB::table('daily_counts')->where('conjunto', 'COMPRAS')->sole(['empresa', 'parte', 'activas_mysql']))
        ->toEqual((object) ['empresa' => 'SGX', 'parte' => 'ordenes_compra', 'activas_mysql' => 2]);
});

it('counts an empty nightly run as matching', function () {
    $response = closeComprasRun($this, [], ['tipo' => 'completa', 'empresa' => 'SDC']);

    expect($response['conteo']['ordenes_compra'])->toBe([
        'sap' => 0, 'recibidas' => 0, 'activas_recibidas' => 0, 'activas_mysql' => 0, 'cuadra' => true,
    ]);
});
