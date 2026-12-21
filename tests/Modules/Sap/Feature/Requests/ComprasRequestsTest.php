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
| Update requests of COMPRAS (docs/contrato-robot.md, sections 7.1 and
| 16.3): the dataset is asked whole, for SGX or SDC, and its run brings
| ordenes_compra in mode todo, with no "desde".
*/

beforeEach(function () {
    RobotClient::configure();
    Carbon::setTestNow(Carbon::parse('2026-12-21 10:00:00', 'America/Bogota'));
    $this->key = app(ClientAppKeys::class)->issue('Compras')->key;
});

/** @param  array<string, mixed>  $overrides */
function comprasAsk(array $overrides = []): array
{
    return array_merge([
        'empresa' => 'SGX',
        'conjunto' => 'COMPRAS',
        'parte' => null,
        'solicitado_por' => ['correo' => 'compras@segurex.com', 'nombre' => 'Compras'],
    ], $overrides);
}

it('lets an app ask for COMPRAS whole for either company and refuses any part', function () {
    foreach (['SGX', 'SDC'] as $company) {
        $this->postJson('/api/v1/solicitudes', comprasAsk(['empresa' => $company]), ['Authorization' => "Bearer {$this->key}"])
            ->assertCreated()
            ->assertJsonPath('conjunto', 'COMPRAS')
            ->assertJsonPath('empresa', $company)
            ->assertJsonPath('parte', null);
    }

    $this->postJson('/api/v1/solicitudes', comprasAsk(['parte' => 'ordenes_compra']), ['Authorization' => "Bearer {$this->key}"])
        ->assertUnprocessable()
        ->assertJsonPath('errors.parte.0', 'COMPRAS se pide completo: parte debe ser null.');
});

it('names COMPRAS among the datasets when an app asks for an unknown one', function () {
    $this->postJson('/api/v1/solicitudes', comprasAsk(['conjunto' => 'INVENTARIO']), ['Authorization' => "Bearer {$this->key}"])
        ->assertUnprocessable()
        ->assertJsonPath('errors.conjunto.0', 'Conjunto desconocido: solo MAESTROS, CARTERA, VENTAS, PEDIDOS, PRODUCCION, CUENTAS_POR_PAGAR o COMPRAS.');
});

it('brings ordenes_compra for a request of COMPRAS and never by scope', function () {
    expect(RequestScope::forDataset(Dataset::Compras))->toBe([])
        ->and(RequestScope::partsFor(Dataset::Compras, null))->toBe([Part::PurchaseOrders]);
});

it('answers the status of ordenes_compra', function () {
    $this->getJson('/api/v1/estado?empresa=SDC&conjunto=COMPRAS', ['Authorization' => "Bearer {$this->key}"])
        ->assertOk()
        ->assertExactJson(['empresa' => 'SDC', 'conjunto' => 'COMPRAS', 'partes' => ['ordenes_compra' => ['actualizado_en' => null]]]);
});

it('is taken without desde and finished by the COMPRAS run that serves it', function (Company $company) {
    $id = app(UpdateRequests::class)->request($company, Dataset::Compras, null, 'compras@segurex.com', 'Compras')->id;

    RobotClient::post($this, '/api/robot/v1/solicitudes/tomar', ['max' => 20])
        ->assertOk()
        ->assertJsonPath('solicitudes.0.id', $id)
        ->assertJsonPath('solicitudes.0.conjunto', 'COMPRAS')
        ->assertJsonPath('solicitudes.0.desde', []);

    $run = (int) RobotClient::post($this, '/api/robot/v1/corridas', [
        'conjunto' => 'COMPRAS', 'empresa' => $company->value, 'tipo' => 'solicitud',
        'partes' => ['ordenes_compra' => 'todo'], 'solicitudes' => [$id],
        'ventana_desde' => '2026-11-24', 'extraida_en' => '2026-12-21T09:58:00-05:00',
    ])->assertCreated()->json('run_id');

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", ['batches' => 0, 'filas' => ['ordenes_compra' => 0]])->assertOk();

    expect(UpdateRequest::find($id)->estado)->toBe(RequestState::Done)
        ->and(UpdateRequest::find($id)->run_id)->toBe($run);

    $this->getJson("/api/v1/estado?empresa={$company->value}&conjunto=COMPRAS", ['Authorization' => "Bearer {$this->key}"])
        ->assertOk()
        ->assertJsonPath('partes.ordenes_compra.actualizado_en', '2026-12-21T10:00:00-05:00');
})->with([Company::Sgx, Company::Sdc]);
