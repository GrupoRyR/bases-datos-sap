<?php

use App\Modules\Sap\Contracts\ClientAppKeys;
use App\Modules\Sap\Contracts\Enums\Company;
use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Contracts\Enums\RequestScope;
use App\Modules\Sap\Contracts\Enums\RequestState;
use App\Modules\Sap\Contracts\UpdateRequests;
use App\Modules\Sap\Models\UpdateRequest;
use Illuminate\Support\Carbon;
use Tests\Modules\Sap\Support\RobotClient;

/*
| Update requests of CUENTAS_POR_PAGAR (docs/contrato-robot.md, sections
| 7.1 and 14.3): the dataset is asked whole, like CARTERA, and its run
| brings cuentas_por_pagar and saldos_favor in mode todo, with no "desde".
*/

beforeEach(function () {
    RobotClient::configure();
    Carbon::setTestNow(Carbon::parse('2026-11-30 10:00:00', 'America/Bogota'));
    $this->key = app(ClientAppKeys::class)->issue('Cuentas por pagar')->key;
});

/** @param  array<string, mixed>  $overrides */
function cxpAsk(array $overrides = []): array
{
    return array_merge([
        'empresa' => 'SDC',
        'conjunto' => 'CUENTAS_POR_PAGAR',
        'parte' => null,
        'solicitado_por' => ['correo' => 'tesoreria@segurex.com', 'nombre' => 'Tesorería'],
    ], $overrides);
}

it('lets an app ask for CUENTAS_POR_PAGAR whole for either company and refuses any part', function () {
    foreach (['SGX', 'SDC'] as $company) {
        $this->postJson('/api/v1/solicitudes', cxpAsk(['empresa' => $company]), ['Authorization' => "Bearer {$this->key}"])
            ->assertCreated()
            ->assertJsonPath('conjunto', 'CUENTAS_POR_PAGAR')
            ->assertJsonPath('empresa', $company)
            ->assertJsonPath('parte', null);
    }

    foreach (['cuentas_por_pagar', 'saldos_favor'] as $part) {
        $this->postJson('/api/v1/solicitudes', cxpAsk(['parte' => $part]), ['Authorization' => "Bearer {$this->key}"])
            ->assertUnprocessable()
            ->assertJsonPath('errors.parte.0', 'CUENTAS_POR_PAGAR se pide completo: parte debe ser null.');
    }
});

it('brings both parts for a request of CUENTAS_POR_PAGAR and never by scope', function () {
    expect(RequestScope::forDataset(Dataset::CuentasPorPagar))->toBe([])
        ->and(RequestScope::partsFor(Dataset::CuentasPorPagar, null))->toBe([Part::AccountsPayable, Part::SupplierCredits]);
});

it('answers the status of each part of CUENTAS_POR_PAGAR', function () {
    $this->getJson('/api/v1/estado?empresa=SGX&conjunto=CUENTAS_POR_PAGAR', ['Authorization' => "Bearer {$this->key}"])
        ->assertOk()
        ->assertJsonPath('partes.cuentas_por_pagar.actualizado_en', null)
        ->assertJsonPath('partes.saldos_favor.actualizado_en', null);
});

it('is taken without desde and finished by the CUENTAS_POR_PAGAR run that serves it', function () {
    $id = app(UpdateRequests::class)->request(Company::Sgx, Dataset::CuentasPorPagar, null, 'tesoreria@segurex.com', 'Tesorería')->id;

    RobotClient::post($this, '/api/robot/v1/solicitudes/tomar', ['max' => 20])
        ->assertOk()
        ->assertJsonPath('solicitudes.0.id', $id)
        ->assertJsonPath('solicitudes.0.conjunto', 'CUENTAS_POR_PAGAR')
        ->assertJsonPath('solicitudes.0.desde', []);

    $run = (int) RobotClient::post($this, '/api/robot/v1/corridas', [
        'conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SGX', 'tipo' => 'solicitud',
        'partes' => ['cuentas_por_pagar' => 'todo', 'saldos_favor' => 'todo'],
        'solicitudes' => [$id], 'fecha_corte' => '2026-11-30', 'extraida_en' => '2026-11-30T09:58:00-05:00',
    ])->assertCreated()->json('run_id');

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch(1, Part::AccountsPayable, [RobotClient::row(Part::AccountsPayable)]))->assertCreated();
    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", ['batches' => 1, 'filas' => ['cuentas_por_pagar' => 1, 'saldos_favor' => 0]])->assertOk();

    expect(UpdateRequest::find($id)->estado)->toBe(RequestState::Done)
        ->and(UpdateRequest::find($id)->run_id)->toBe($run);
});

it('refuses a run serving a CUENTAS_POR_PAGAR request without saldos_favor', function () {
    $id = app(UpdateRequests::class)->request(Company::Sgx, Dataset::CuentasPorPagar, null, 'tesoreria@segurex.com', 'Tesorería')->id;
    RobotClient::post($this, '/api/robot/v1/solicitudes/tomar', ['max' => 20])->assertOk();

    RobotClient::post($this, '/api/robot/v1/corridas', [
        'conjunto' => 'CUENTAS_POR_PAGAR', 'empresa' => 'SGX', 'tipo' => 'solicitud',
        'partes' => ['cuentas_por_pagar' => 'todo'],
        'solicitudes' => [$id], 'fecha_corte' => '2026-11-30', 'extraida_en' => '2026-11-30T09:58:00-05:00',
    ])->assertUnprocessable()->assertJsonValidationErrorFor('solicitudes');
});
