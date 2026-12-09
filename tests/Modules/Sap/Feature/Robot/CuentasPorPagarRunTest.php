<?php

use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Domain\Runs\RunState;
use App\Modules\Sap\Models\Run;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Tests\Modules\Sap\Support\RobotClient;
use Tests\TestCase;

/*
| A CUENTAS_POR_PAGAR run (docs/contrato-robot.md, sections 4 and 14): what
| each company owes its suppliers (cuentas_por_pagar) and the supplier
| balances in its favour (saldos_favor), both in mode todo. Its close
| replaces every row of each part and company; cuentas_por_pagar never comes
| empty, saldos_favor may. Like CARTERA, v_cuentas_por_pagar carries
| fecha_corte and the nightly run keeps a daily photo of cuentas_por_pagar.
*/

beforeEach(function () {
    RobotClient::configure();
    Carbon::setTestNow(Carbon::parse('2026-11-30 10:00:00', 'America/Bogota'));
});

/**
 * The start body of a CUENTAS_POR_PAGAR run of SGX.
 *
 * @param  array<string, mixed>  $overrides
 * @return array<string, mixed>
 */
function cxpRun(array $overrides = []): array
{
    return array_merge([
        'conjunto' => 'CUENTAS_POR_PAGAR',
        'empresa' => 'SGX',
        'tipo' => 'solicitud',
        'partes' => ['cuentas_por_pagar' => 'todo', 'saldos_favor' => 'todo'],
        'solicitudes' => [],
        'fecha_corte' => '2026-11-30',
        'extraida_en' => '2026-11-30T09:58:00-05:00',
    ], $overrides);
}

/**
 * A journal line as the robot sends it: owed (negative saldo) in
 * cuentas_por_pagar, in the supplier's favour (positive saldo) in
 * saldos_favor. Invented values only.
 *
 * @param  array<string, mixed>  $overrides
 * @return array<string, mixed>
 */
function cxpLine(Part $part, int $entry, int $line = 0, array $overrides = []): array
{
    $owed = $part === Part::AccountsPayable;

    return RobotClient::row($part, [
        'codigo_sn' => 'PN900000001',
        'cuenta' => '22050505',
        'trans_id' => $entry,
        'no_plazo' => $line,
        'saldo' => $owed ? '-1000.50' : '250.00',
        'por_pagar' => $owed ? '1000.50' : '-250.00',
        ...$overrides,
    ]);
}

/**
 * A row already in cartera_sap.
 *
 * @return array<string, mixed>
 */
function cxpStored(Part $part, string $company, int $entry, string $balance): array
{
    $row = [
        ...cxpLine($part, $entry, 0, ['saldo' => $balance]),
        'empresa' => $company,
        'sincronizado_en' => '2026-11-29 02:30:00',
    ];

    return $part === Part::AccountsPayable ? [...$row, 'fecha_corte' => '2026-11-29'] : $row;
}

/**
 * Opens a CUENTAS_POR_PAGAR run, sends one batch per part that has rows and
 * returns the run id.
 *
 * @param  array<string, list<array<string, mixed>>>  $rows  part => rows
 * @param  array<string, mixed>  $overrides
 */
function cxpSend(TestCase $test, array $rows, array $overrides = []): int
{
    $run = (int) RobotClient::post($test, '/api/robot/v1/corridas', cxpRun($overrides))->assertCreated()->json('run_id');
    $number = 0;

    foreach (array_filter($rows) as $part => $partRows) {
        RobotClient::post($test, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(++$number, Part::from($part), $partRows))->assertCreated();
    }

    return $run;
}

/**
 * The close body of a run sent with cxpSend.
 *
 * @param  array<string, list<array<string, mixed>>>  $rows
 * @param  array<string, mixed>  $extra
 * @return array<string, mixed>
 */
function cxpClose(array $rows, array $extra = []): array
{
    return ['batches' => count(array_filter($rows)), 'filas' => array_map('count', $rows), ...$extra];
}

/** @return list<string> "<empresa>/<trans_id>-<no_plazo>/<saldo>" of every stored row of the table, sorted. */
function cxpRows(string $table): array
{
    return DB::connection('cartera')->table($table)->orderBy('empresa')->orderBy('trans_id')->orderBy('no_plazo')->get()
        ->map(fn (object $row): string => "{$row->empresa}/{$row->trans_id}-{$row->no_plazo}/".number_format((float) $row->saldo, 2, '.', ''))
        ->all();
}

it('opens a CUENTAS_POR_PAGAR run of either company with its cut-off date and no window', function (string $company) {
    RobotClient::post($this, '/api/robot/v1/corridas', cxpRun(['empresa' => $company]))->assertCreated();

    $run = Run::sole();

    expect($run->conjunto->value)->toBe('CUENTAS_POR_PAGAR')
        ->and($run->fecha_corte->toDateString())->toBe('2026-11-30')
        ->and($run->ventana_desde)->toBeNull()
        // toEqual, not toBe: MySQL's JSON type keeps object keys in its own order.
        ->and($run->partes)->toEqual(['cuentas_por_pagar' => 'todo', 'saldos_favor' => 'todo']);
})->with(['SGX', 'SDC']);

it('refuses a CUENTAS_POR_PAGAR run with a window, without cut-off date, in changes or without its parts', function (array $overrides, string $field) {
    RobotClient::post($this, '/api/robot/v1/corridas', cxpRun($overrides))
        ->assertUnprocessable()
        ->assertJsonValidationErrorFor($field);

    expect(Run::count())->toBe(0);
})->with([
    'window' => [['ventana_desde' => '2026-11-01'], 'ventana_desde'],
    'without cut-off date' => [['fecha_corte' => null], 'fecha_corte'],
    'invalid cut-off date' => [['fecha_corte' => '2026-02-30'], 'fecha_corte'],
    'in changes' => [['partes' => ['cuentas_por_pagar' => 'cambios', 'saldos_favor' => 'todo']], 'partes.cuentas_por_pagar'],
    'a part of another dataset' => [['partes' => ['cartera' => 'todo']], 'partes.cartera'],
    'full run without saldos_favor' => [['tipo' => 'completa', 'partes' => ['cuentas_por_pagar' => 'todo']], 'partes'],
    'a historical run' => [['tipo' => 'historico'], 'tipo'],
]);

it('refuses a key repeated in the run, inside a batch or across batches, but not across parts', function () {
    $run = cxpSend($this, [
        'cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, 501), cxpLine(Part::AccountsPayable, 501, 1)],
        // The same journal key in the other part is another row.
        'saldos_favor' => [cxpLine(Part::SupplierCredits, 501)],
    ]);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(3, Part::AccountsPayable, [
        cxpLine(Part::AccountsPayable, 502),
        cxpLine(Part::AccountsPayable, 501, 1),
        cxpLine(Part::AccountsPayable, 502),
    ]))->assertUnprocessable()
        ->assertJsonValidationErrors(['rows.1.trans_id', 'rows.2.trans_id'])
        ->assertJsonMissingValidationErrors(['rows.0.trans_id']);
});

it('refuses a line without a required column or with a value of the wrong type', function (array $overrides, string $field) {
    $run = cxpSend($this, []);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(1, Part::AccountsPayable, [cxpLine(Part::AccountsPayable, 1, 0, $overrides)]))
        ->assertUnprocessable()
        ->assertJsonValidationErrors(["rows.0.{$field}"]);

    expect(DB::table('robot_batches')->count())->toBe(0);
})->with([
    'no supplier' => [['codigo_sn' => ''], 'codigo_sn'],
    'no account' => [['cuenta' => null], 'cuenta'],
    'no posting date' => [['fecha_contabilizacion' => null], 'fecha_contabilizacion'],
    'no balance' => [['saldo' => null], 'saldo'],
    'no amount to pay' => [['por_pagar' => null], 'por_pagar'],
    'no entry' => [['trans_id' => null], 'trans_id'],
    'entry as text' => [['trans_id' => '501'], 'trans_id'],
    'line as text' => [['no_plazo' => '0'], 'no_plazo'],
    'amount with 3 decimals' => [['d_mas_180' => '-10.505'], 'd_mas_180'],
    'impossible due date' => [['fecha_vencimiento' => '2026-02-30'], 'fecha_vencimiento'],
]);

it('replaces both parts of the company, drops what was paid and leaves the other company alone', function () {
    DB::connection('cartera')->table('cuentas_por_pagar')->insert([
        // Paid since the last run: gone with the replacement.
        cxpStored(Part::AccountsPayable, 'SGX', 1, '-111.00'),
        // Still owed: replaced by what arrives.
        cxpStored(Part::AccountsPayable, 'SGX', 2, '-222.00'),
        // The other company: untouched.
        cxpStored(Part::AccountsPayable, 'SDC', 2, '-333.00'),
    ]);
    DB::connection('cartera')->table('saldos_favor')->insert([
        cxpStored(Part::SupplierCredits, 'SGX', 8, '80.00'),
        cxpStored(Part::SupplierCredits, 'SDC', 8, '90.00'),
    ]);

    $rows = [
        'cuentas_por_pagar' => [
            cxpLine(Part::AccountsPayable, 2, 0, ['saldo' => '-200.50', 'por_pagar' => '200.50', 'dias' => -4, 'd_0_30' => '-200.50']),
            cxpLine(Part::AccountsPayable, 3, 1, ['saldo' => '-0.01', 'por_pagar' => '0.01', 'cuenta' => '22100505']),
        ],
        'saldos_favor' => [cxpLine(Part::SupplierCredits, 9, 2, ['saldo' => '15.00', 'por_pagar' => '-15.00'])],
    ];
    $run = cxpSend($this, $rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows))
        ->assertOk()
        ->assertJsonPath('estado', 'cerrada');

    $line = (array) DB::connection('cartera')->table('cuentas_por_pagar')->where('empresa', 'SGX')->where('trans_id', 2)->sole();

    expect(cxpRows('cuentas_por_pagar'))->toBe(['SDC/2-0/-333.00', 'SGX/2-0/-200.50', 'SGX/3-1/-0.01'])
        ->and(cxpRows('saldos_favor'))->toBe(['SDC/8-0/90.00', 'SGX/9-2/15.00'])
        ->and((int) $line['dias'])->toBe(-4)
        ->and((float) $line['por_pagar'])->toBe(200.5)
        ->and((float) $line['d_0_30'])->toBe(-200.5)
        ->and($line['sincronizado_en'])->toStartWith('2026-11-30 10:00:00')
        ->and((int) $line['corrida_id'])->toBe($run)
        ->and(DB::connection('cartera')->table('cuentas_por_pagar')->where('empresa', 'SDC')->value('sincronizado_en'))->toStartWith('2026-11-29 02:30:00')
        ->and(DB::connection('cartera')->table('cuentas_por_pagar_fotos')->count())->toBe(0);
});

it('fails a close with no accounts payable and keeps the previous rows of both parts', function () {
    DB::connection('cartera')->table('cuentas_por_pagar')->insert(cxpStored(Part::AccountsPayable, 'SGX', 7, '-70.00'));
    DB::connection('cartera')->table('saldos_favor')->insert(cxpStored(Part::SupplierCredits, 'SGX', 8, '80.00'));
    $rows = ['cuentas_por_pagar' => [], 'saldos_favor' => [cxpLine(Part::SupplierCredits, 9)]];
    $run = cxpSend($this, $rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows))
        ->assertUnprocessable()
        ->assertJsonValidationErrorFor('filas.cuentas_por_pagar')
        ->assertJsonMissingValidationErrors(['filas.saldos_favor']);

    expect(Run::find($run)->estado)->toBe(RunState::Failed)
        ->and(cxpRows('cuentas_por_pagar'))->toBe(['SGX/7-0/-70.00'])
        ->and(cxpRows('saldos_favor'))->toBe(['SGX/8-0/80.00']);
});

it('accepts an empty saldos_favor and empties that part for the company only', function () {
    DB::connection('cartera')->table('saldos_favor')->insert([
        cxpStored(Part::SupplierCredits, 'SGX', 8, '80.00'),
        cxpStored(Part::SupplierCredits, 'SDC', 8, '90.00'),
    ]);
    $rows = ['cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, 1)], 'saldos_favor' => []];
    $run = cxpSend($this, $rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows))
        ->assertOk()
        ->assertJsonPath('estado', 'cerrada');

    expect(cxpRows('cuentas_por_pagar'))->toBe(['SGX/1-0/-1000.50'])
        ->and(cxpRows('saldos_favor'))->toBe(['SDC/8-0/90.00']);
});

it('exposes both parts through their views, fecha_corte only at the end of v_cuentas_por_pagar', function () {
    $rows = ['cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, 1)], 'saldos_favor' => [cxpLine(Part::SupplierCredits, 2)]];
    $run = cxpSend($this, $rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows))->assertOk();

    $owed = (array) DB::connection('cartera')->table('v_cuentas_por_pagar')->sole();
    $credit = (array) DB::connection('cartera')->table('v_saldos_favor')->sole();
    $columns = ['empresa', ...array_keys(Part::AccountsPayable->columns()), 'sincronizado_en'];

    expect(array_keys($owed))->toBe([...$columns, 'fecha_corte'])
        ->and(array_keys($credit))->toBe($columns)
        ->and($owed['fecha_corte'])->toStartWith('2026-11-30')
        ->and((int) $owed['trans_id'])->toBe(1)
        ->and((float) $owed['saldo'])->toBe(-1000.5)
        ->and((float) $credit['por_pagar'])->toBe(-250.0);
});

it('dates v_cuentas_por_pagar with the Bogota day of the extraction, not the cut-off date of the run', function (string $type, string $cutOff, string $extractedAt, string $day) {
    $rows = ['cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, 1)], 'saldos_favor' => []];
    $run = cxpSend($this, $rows, ['tipo' => $type, 'fecha_corte' => $cutOff, 'extraida_en' => $extractedAt]);
    $close = $type === 'completa' ? cxpClose($rows, ['conteo_sap' => ['cuentas_por_pagar' => 1, 'saldos_favor' => 0]]) : cxpClose($rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", $close)->assertOk();

    expect(DB::connection('cartera')->table('v_cuentas_por_pagar')->value('fecha_corte'))->toStartWith($day);

    if ($type === 'completa') {
        expect(DB::connection('cartera')->table('v_cuentas_por_pagar_fotos')->value('fecha_corte'))->toStartWith($cutOff);
    }
})->with([
    'nightly full run' => ['completa', '2026-11-29', '2026-11-30T02:10:00-05:00', '2026-11-30'],
    'run on request' => ['solicitud', '2026-11-30', '2026-11-30T12:05:00-05:00', '2026-11-30'],
    'extraction time in UTC, still the 29th in Bogota' => ['solicitud', '2026-11-29', '2026-11-30T03:00:00Z', '2026-11-29'],
]);

it('keeps a photo of cuentas_por_pagar on the nightly run only, with overdue days counted to the cut-off date', function () {
    $rows = [
        'cuentas_por_pagar' => [
            cxpLine(Part::AccountsPayable, 1, 0, ['fecha_vencimiento' => '2026-11-20', 'dias' => 10]),
            cxpLine(Part::AccountsPayable, 2, 0, ['fecha_vencimiento' => null, 'dias' => null]),
        ],
        'saldos_favor' => [cxpLine(Part::SupplierCredits, 3)],
    ];
    $request = cxpSend($this, $rows, ['empresa' => 'SDC']);
    RobotClient::post($this, "/api/robot/v1/corridas/{$request}/cerrar", cxpClose($rows))->assertOk();

    expect(DB::connection('cartera')->table('cuentas_por_pagar_fotos')->count())->toBe(0);

    $nightly = cxpSend($this, $rows, ['tipo' => 'completa', 'fecha_corte' => '2026-11-29', 'extraida_en' => '2026-11-30T02:10:00-05:00']);
    RobotClient::post($this, "/api/robot/v1/corridas/{$nightly}/cerrar", cxpClose($rows, ['conteo_sap' => ['cuentas_por_pagar' => 2, 'saldos_favor' => 1]]))->assertOk();

    $photo = DB::connection('cartera')->table('v_cuentas_por_pagar_fotos')->orderBy('trans_id')->get();

    expect($photo)->toHaveCount(2)
        ->and($photo[0]->empresa)->toBe('SGX')
        ->and($photo[0]->fecha_corte)->toStartWith('2026-11-29')
        // The query counted days to the run (10); the photo stands for the cut-off day.
        ->and((int) $photo[0]->dias)->toBe(9)
        // Without a due date there is nothing to count: the photo keeps what came.
        ->and($photo[1]->dias)->toBeNull()
        ->and((int) DB::connection('cartera')->table('cuentas_por_pagar')->where('empresa', 'SGX')->where('trans_id', 1)->value('dias'))->toBe(10);
});

it('keeps one photo per company and day, replacing a repeated day and never deleting older days', function () {
    $nightly = function (string $company, string $cutOff, int $entry): void {
        $rows = ['cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, $entry)], 'saldos_favor' => []];
        $run = cxpSend($this, $rows, ['empresa' => $company, 'tipo' => 'completa', 'fecha_corte' => $cutOff]);
        RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows, ['conteo_sap' => ['cuentas_por_pagar' => 1, 'saldos_favor' => 0]]))->assertOk();
    };

    $nightly('SGX', '2026-11-28', 1);
    $nightly('SGX', '2026-11-29', 2);
    $nightly('SDC', '2026-11-29', 3);
    // The nightly run repeated the same day: its photo replaces the first one.
    $nightly('SGX', '2026-11-29', 4);

    $photos = DB::connection('cartera')->table('cuentas_por_pagar_fotos')->orderBy('empresa')->orderBy('fecha_corte')->get()
        ->map(fn (object $row): string => "{$row->empresa}/".substr((string) $row->fecha_corte, 0, 10)."/{$row->trans_id}")->all();

    expect($photos)->toBe(['SDC/2026-11-29/3', 'SGX/2026-11-28/1', 'SGX/2026-11-29/4'])
        ->and(cxpRows('cuentas_por_pagar'))->toBe(['SDC/3-0/-1000.50', 'SGX/4-0/-1000.50']);
});

it('counts every row of each part and company in the nightly run', function () {
    DB::connection('cartera')->table('cuentas_por_pagar')->insert(cxpStored(Part::AccountsPayable, 'SDC', 1, '-1.00'));
    $rows = [
        'cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, 1), cxpLine(Part::AccountsPayable, 1, 1), cxpLine(Part::AccountsPayable, 2)],
        'saldos_favor' => [],
    ];
    $run = cxpSend($this, $rows, ['tipo' => 'completa', 'fecha_corte' => '2026-11-29']);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows, ['conteo_sap' => ['cuentas_por_pagar' => 3, 'saldos_favor' => 0]]))
        ->assertOk()
        ->assertJsonPath('conteo.cuentas_por_pagar', ['sap' => 3, 'recibidas' => 3, 'activas_recibidas' => 3, 'activas_mysql' => 3, 'cuadra' => true])
        ->assertJsonPath('conteo.saldos_favor', ['sap' => 0, 'recibidas' => 0, 'activas_recibidas' => 0, 'activas_mysql' => 0, 'cuadra' => true]);

    $counts = DB::table('daily_counts')->orderBy('parte')->get();

    expect($counts->pluck('parte')->all())->toBe(['cuentas_por_pagar', 'saldos_favor'])
        ->and($counts->pluck('conjunto')->unique()->all())->toBe(['CUENTAS_POR_PAGAR'])
        ->and($counts->pluck('empresa')->unique()->all())->toBe(['SGX'])
        ->and($counts[0]->fecha)->toStartWith('2026-11-30');
});

it('records a nightly count that does not match SAP without failing the run', function () {
    $rows = ['cuentas_por_pagar' => [cxpLine(Part::AccountsPayable, 1)], 'saldos_favor' => [cxpLine(Part::SupplierCredits, 2)]];
    $run = cxpSend($this, $rows, ['tipo' => 'completa', 'fecha_corte' => '2026-11-29']);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", cxpClose($rows, ['conteo_sap' => ['cuentas_por_pagar' => 1, 'saldos_favor' => 4]]))
        ->assertOk()
        ->assertJsonPath('estado', 'cerrada')
        ->assertJsonPath('conteo.cuentas_por_pagar.cuadra', true)
        ->assertJsonPath('conteo.saldos_favor.cuadra', false);
});
