<?php

use App\Modules\Sap\Application\Requests\ScheduledProduccion;
use App\Modules\Sap\Contracts\Enums\Company;
use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Contracts\Enums\RequestState;
use App\Modules\Sap\Models\UpdateRequest;
use App\Modules\Sap\Providers\SapServiceProvider;
use Illuminate\Console\Scheduling\Event;
use Illuminate\Console\Scheduling\Schedule;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Log;
use Illuminate\Support\Facades\Mail;
use Illuminate\Support\Facades\Notification;
use Tests\Modules\Sap\Support\RobotClient;

/*
| The server asks for PRODUCCION of SGX during the day (panel ticket
| 20261130-panel-003): at each time of sap.requests.scheduled_produccion
| (10:00 and 18:00 in Bogota by default) the schedule places one request
| for the whole dataset, requested by «Programado», with the rules of
| docs/contrato-robot.md, section 7.2. The robot serves it in its
| per-minute check.
*/

beforeEach(function () {
    Carbon::setTestNow(Carbon::parse('2026-11-30 10:00:00', 'America/Bogota'));
});

/**
 * The module's tasks on a fresh schedule, so each test sees its own config.
 *
 * @return list<Event>
 */
function sapScheduledEvents(): array
{
    $schedule = new Schedule;

    (fn (Schedule $schedule) => $this->schedule($schedule))->call(app()->getProvider(SapServiceProvider::class), $schedule);

    return $schedule->events();
}

/** @return list<Event> */
function scheduledProduccionEvents(): array
{
    return array_values(array_filter(
        sapScheduledEvents(),
        fn (Event $event): bool => str_starts_with((string) $event->description, 'sap:produccion-programada'),
    ));
}

it('schedules PRODUCCION at 10:00 and 18:00 in Bogota by default, without overlapping', function () {
    $events = scheduledProduccionEvents();

    expect(config('sap.requests.scheduled_produccion'))->toBe('10:00,18:00')
        ->and(array_map(fn (Event $event): string => $event->expression, $events))->toBe(['0 10 * * *', '0 18 * * *'])
        ->and(array_map(fn (Event $event): string => (string) $event->timezone, $events))->toBe(['America/Bogota', 'America/Bogota'])
        ->and(array_map(fn (Event $event): bool => $event->withoutOverlapping, $events))->toBe([true, true])
        ->and($events[0]->isDue(app()))->toBeTrue()
        ->and($events[1]->isDue(app()))->toBeFalse();

    Carbon::setTestNow(Carbon::parse('2026-11-30 18:00:00', 'America/Bogota'));

    expect($events[1]->isDue(app()))->toBeTrue();
});

it('places one PRODUCCION request of SGX for the whole dataset, requested by Programado', function () {
    scheduledProduccionEvents()[0]->run(app());

    $request = UpdateRequest::sole();

    expect($request->empresa)->toBe(Company::Sgx)
        ->and($request->conjunto)->toBe(Dataset::Produccion)
        ->and($request->parte)->toBeNull()
        ->and($request->estado)->toBe(RequestState::Pending)
        ->and(DB::table('update_request_requesters')->where('update_request_id', $request->id)->get(['correo', 'nombre', 'client_app_id'])->map(fn ($row) => (array) $row)->all())
        ->toBe([['correo' => ScheduledProduccion::REQUESTER_EMAIL, 'nombre' => 'Programado', 'client_app_id' => null]])
        ->and(ScheduledProduccion::REQUESTER_EMAIL)->toEndWith('.invalid');
});

it('joins a PRODUCCION request of SGX that is still waiting instead of stacking another', function (RequestState $state) {
    $first = app(ScheduledProduccion::class)->place();
    DB::table('update_requests')->where('id', $first->id)->update(['estado' => $state->value]);

    $second = app(ScheduledProduccion::class)->place();

    expect($second->created)->toBeFalse()
        ->and($second->id)->toBe($first->id)
        ->and(UpdateRequest::count())->toBe(1);
})->with([RequestState::Pending, RequestState::Queued]);

it('schedules nothing when the times are empty', function () {
    config(['sap.requests.scheduled_produccion' => '']);

    expect(scheduledProduccionEvents())->toBe([]);
});

it('skips a bad time with a warning and keeps the good ones and the other tasks', function () {
    Log::spy();
    config(['sap.requests.scheduled_produccion' => '25:00, abc ,9:30,18:00,18:00,10:60']);

    $events = scheduledProduccionEvents();

    expect(array_map(fn (Event $event): string => $event->expression, $events))->toBe(['30 9 * * *', '0 18 * * *'])
        ->and(collect(sapScheduledEvents())->contains(fn (Event $event): bool => str_contains((string) $event->command, 'sap:vencer')))->toBeTrue();

    Log::shouldHaveReceived('warning')->with('sap.scheduled_produccion.bad_time', ['valor' => '25:00'])->atLeast()->once();
    Log::shouldHaveReceived('warning')->with('sap.scheduled_produccion.bad_time', ['valor' => 'abc'])->atLeast()->once();
    Log::shouldHaveReceived('warning')->with('sap.scheduled_produccion.bad_time', ['valor' => '10:60'])->atLeast()->once();
});

it('never mails or notifies Programado while its request is placed, taken and finished', function () {
    Mail::fake();
    Notification::fake();
    RobotClient::configure();

    scheduledProduccionEvents()[0]->run(app());
    $id = UpdateRequest::sole()->id;

    RobotClient::post($this, '/api/robot/v1/solicitudes/tomar', ['max' => 20])
        ->assertOk()
        ->assertJsonPath('solicitudes.0.id', $id);

    $parts = Part::forDataset(Dataset::Produccion);
    $run = (int) RobotClient::post($this, '/api/robot/v1/corridas', [
        'conjunto' => 'PRODUCCION', 'empresa' => 'SGX', 'tipo' => 'solicitud',
        'partes' => array_fill_keys(array_map(fn (Part $part): string => $part->value, $parts), 'todo'),
        'solicitudes' => [$id], 'fecha_corte' => null, 'ventana_desde' => '2026-10-25', 'extraida_en' => '2026-11-30T10:01:00-05:00',
    ])->assertCreated()->json('run_id');

    foreach ($parts as $index => $part) {
        $row = RobotClient::row($part, $part->windowColumn() === null ? [] : [$part->windowColumn() => '2026-11-29']);
        RobotClient::post($this, "/api/robot/v1/corridas/{$run}/lotes", RobotClient::batch($index + 1, $part, [$row]))->assertCreated();
    }

    RobotClient::post($this, "/api/robot/v1/corridas/{$run}/cerrar", [
        'batches' => count($parts),
        'filas' => array_fill_keys(array_map(fn (Part $part): string => $part->value, $parts), 1),
    ])->assertOk();

    expect(UpdateRequest::find($id)->estado)->toBe(RequestState::Done);

    Mail::assertNothingOutgoing();
    Notification::assertNothingSent();
});
