<?php

use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Domain\Runs\RunState;
use App\Modules\Sap\Models\Run;
use Illuminate\Support\Facades\DB;
use Tests\Modules\Sap\Support\RobotClient;
use Tests\TestCase;

/*
| The MAESTROS catalogs of Compras (docs/contrato-robot.md, sections 5 and
| 16.1): cuentas_contables (OACT), centros_costo (OPRC) and unidades_medida
| (OUOM), always in mode todo. Their close upserts by company and code and
| inactivates what stopped coming; a full run that leaves them out while the
| robot catches up (section 4.1) inactivates nothing of them.
*/

beforeEach(function () {
    RobotClient::configure();
    $this->freezeSecond();
});

/** @var list<Part> */
const COMPRAS_CATALOGS_RUN = [Part::LedgerAccounts, Part::CostCenters, Part::UnitsOfMeasure];

/**
 * Opens a MAESTROS run of the company, sends one batch per part and returns the run id.
 *
 * @param  array<string, list<array<string, mixed>>>  $rows  part => rows by column name
 */
function sendCatalogRun(TestCase $test, string $type, string $company, array $rows): int
{
    $run = RobotClient::openRun($test, [
        'empresa' => $company,
        'tipo' => $type,
        'partes' => array_fill_keys(array_keys($rows), 'todo'),
    ]);
    $number = 0;

    foreach ($rows as $part => $partRows) {
        RobotClient::post($test, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(++$number, Part::from($part), $partRows))
            ->assertCreated();
    }

    return $run;
}

/**
 * The close body for the rows sent, one batch per part.
 *
 * @param  array<string, list<array<string, mixed>>>  $rows
 * @param  array<string, mixed>  $extra
 * @return array<string, mixed>
 */
function catalogCloseBody(array $rows, array $extra = []): array
{
    return ['batches' => count($rows), 'filas' => array_map('count', $rows), ...$extra];
}

/**
 * Stores a catalog row as an earlier run left it.
 *
 * @param  array<string, mixed>  $overrides
 */
function storedCatalogRow(Part $part, string $company, string $code, array $overrides = []): void
{
    $row = RobotClient::row($part, ['codigo' => $code, 'nombre' => "Viejo {$code}"]);

    DB::connection('maestros')->table($part->table())->insert([
        'empresa' => $company, ...$row, 'sincronizado_en' => '2026-10-01 02:30:00', ...$overrides,
    ]);
}

/** @return array<string, bool> Each "company-code" of the part and whether it is active. */
function catalogActivity(Part $part): array
{
    return DB::connection('maestros')->table($part->table())->orderBy('empresa')->orderBy('codigo')->get()
        ->mapWithKeys(fn (object $row): array => ["{$row->empresa}-{$row->codigo}" => (bool) $row->activo])
        ->all();
}

it('stores the Compras catalogs of a run and inactivates what stopped coming, leaving the other company alone', function () {
    foreach (COMPRAS_CATALOGS_RUN as $part) {
        storedCatalogRow($part, 'SGX', 'OLD');
        storedCatalogRow($part, 'SDC', 'OLD');
    }

    $rows = [
        'cuentas_contables' => [
            RobotClient::row(Part::LedgerAccounts, [
                'codigo' => '11050501', 'nombre' => 'Caja general', 'codigo_formato' => '1-1-05-05-01',
                'imputable' => true, 'nivel' => 5, 'cuenta_padre' => '110505',
            ]),
            RobotClient::row(Part::LedgerAccounts, ['codigo' => '1', 'nombre' => 'Activo', 'imputable' => false, 'nivel' => 1]),
        ],
        'centros_costo' => [
            RobotClient::row(Part::CostCenters, [
                'codigo' => 'ADM01', 'nombre' => 'Administración', 'dimension' => 1,
                'valido_desde' => '2026-01-01', 'valido_hasta' => '2026-12-31', 'activo' => false,
            ]),
        ],
        'unidades_medida' => [
            RobotClient::row(Part::UnitsOfMeasure, ['codigo' => 'KG', 'nombre' => 'Kilogramo', 'numero_interno' => 3]),
        ],
    ];

    $run = sendCatalogRun($this, 'solicitud', 'SGX', $rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", catalogCloseBody($rows))->assertOk();

    $account = (array) DB::connection('maestros')->table('v_cuentas_contables')->where('empresa', 'SGX')->where('codigo', '11050501')->sole();
    $center = (array) DB::connection('maestros')->table('centros_costo')->where('empresa', 'SGX')->where('codigo', 'ADM01')->sole();

    expect(Run::find($run)->estado)->toBe(RunState::Closed)
        ->and($account['nombre'])->toBe('Caja general')
        ->and($account['codigo_formato'])->toBe('1-1-05-05-01')
        ->and((bool) $account['imputable'])->toBeTrue()
        ->and((int) $account['nivel'])->toBe(5)
        ->and($account['cuenta_padre'])->toBe('110505')
        ->and($account['sincronizado_en'])->toStartWith(now()->format('Y-m-d H:i:s'))
        ->and((int) $center['dimension'])->toBe(1)
        ->and($center['valido_desde'])->toStartWith('2026-01-01')
        ->and($center['valido_hasta'])->toStartWith('2026-12-31')
        ->and((int) $center['corrida_id'])->toBe($run)
        ->and(catalogActivity(Part::LedgerAccounts))->toBe(['SDC-OLD' => true, 'SGX-1' => true, 'SGX-11050501' => true, 'SGX-OLD' => false])
        ->and(catalogActivity(Part::CostCenters))->toBe(['SDC-OLD' => true, 'SGX-ADM01' => false, 'SGX-OLD' => false])
        ->and(catalogActivity(Part::UnitsOfMeasure))->toBe(['SDC-OLD' => true, 'SGX-KG' => true, 'SGX-OLD' => false])
        ->and((int) DB::connection('maestros')->table('unidades_medida')->where('codigo', 'KG')->value('numero_interno'))->toBe(3);
});

it('keys unidades_medida by numero_interno: KG and Kg stay apart, a renamed code updates its row and an absent one goes inactive', function () {
    $stored = fn (string $company, string $code, int $entry) => storedCatalogRow(Part::UnitsOfMeasure, $company, $code, ['numero_interno' => $entry]);
    $stored('SDC', 'KGS', 111);
    $stored('SDC', 'UN', 50);
    $stored('SGX', 'UN', 50);

    $rows = ['unidades_medida' => [
        RobotClient::row(Part::UnitsOfMeasure, ['codigo' => 'KG', 'nombre' => 'Kilogramo', 'numero_interno' => 111]),
        RobotClient::row(Part::UnitsOfMeasure, ['codigo' => 'Kg', 'nombre' => 'Kilogramo de empaque', 'numero_interno' => 261]),
    ]];

    $run = sendCatalogRun($this, 'solicitud', 'SDC', $rows);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", catalogCloseBody($rows))->assertOk();

    $units = DB::connection('maestros')->table('unidades_medida')->orderBy('empresa')->orderBy('numero_interno')->get()
        ->map(fn (object $row): array => [$row->empresa, (int) $row->numero_interno, $row->codigo, $row->nombre, (bool) $row->activo])
        ->all();

    expect(Run::find($run)->estado)->toBe(RunState::Closed)
        ->and($units)->toBe([
            ['SDC', 50, 'UN', 'Viejo UN', false],
            ['SDC', 111, 'KG', 'Kilogramo', true],
            ['SDC', 261, 'Kg', 'Kilogramo de empaque', true],
            ['SGX', 50, 'UN', 'Viejo UN', true],
        ]);
});

it('fails the run instead of emptying a Compras catalog that came with no rows', function () {
    storedCatalogRow(Part::UnitsOfMeasure, 'SGX', 'KG');

    $run = RobotClient::openRun($this, ['partes' => ['unidades_medida' => 'todo']]);

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", ['batches' => 0, 'filas' => ['unidades_medida' => 0]])
        ->assertUnprocessable()
        ->assertJsonValidationErrorFor('filas.unidades_medida');

    expect(Run::find($run)->estado)->toBe(RunState::Failed)
        ->and(catalogActivity(Part::UnitsOfMeasure))->toBe(['SGX-KG' => true]);
});

it('closes a full MAESTROS run without the Compras catalogs and inactivates none of them', function () {
    foreach (COMPRAS_CATALOGS_RUN as $part) {
        storedCatalogRow($part, 'SGX', 'K1');
    }

    $withoutCatalogs = array_values(array_filter(
        Part::forDataset(Dataset::Maestros),
        fn (Part $part): bool => ! in_array($part, COMPRAS_CATALOGS_RUN, true),
    ));
    $rows = [];

    foreach ($withoutCatalogs as $part) {
        $rows[$part->value] = [RobotClient::row($part)];
    }

    $run = sendCatalogRun($this, 'completa', 'SGX', $rows);
    $counts = array_map('count', $rows);

    $response = RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", catalogCloseBody($rows, ['conteo_sap' => $counts]))
        ->assertOk();

    expect(Run::find($run)->estado)->toBe(RunState::Closed)
        ->and(array_keys($response->json('conteo')))->toEqualCanonicalizing(array_keys($rows))
        ->and(catalogActivity(Part::LedgerAccounts))->toBe(['SGX-K1' => true])
        ->and(catalogActivity(Part::CostCenters))->toBe(['SGX-K1' => true])
        ->and(catalogActivity(Part::UnitsOfMeasure))->toBe(['SGX-K1' => true])
        ->and(DB::table('daily_counts')->whereIn('parte', ['cuentas_contables', 'centros_costo', 'unidades_medida'])->count())->toBe(0);
});
