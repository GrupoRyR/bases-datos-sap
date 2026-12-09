<?php

use App\Modules\Core\Providers\CoreServiceProvider;
use Illuminate\Console\Scheduling\Event;
use Illuminate\Console\Scheduling\Schedule;
use Illuminate\Support\Carbon;

/*
| The scheduler's heartbeat: every minute the schedule writes the time to
| storage/app/scheduler-heartbeat. After a deploy, the dispatcher's
| estado-cron reads its age to prove that cron really runs schedule:run.
*/

function coreHeartbeatEvent(): Event
{
    $schedule = new Schedule;

    (fn (Schedule $schedule) => $this->schedule($schedule))->call(app()->getProvider(CoreServiceProvider::class), $schedule);

    $events = array_values(array_filter(
        $schedule->events(),
        fn (Event $event): bool => $event->description === 'core:latido',
    ));

    expect($events)->toHaveCount(1);

    return $events[0];
}

beforeEach(function () {
    $this->storage = str_replace('\\', '/', sys_get_temp_dir()).'/latido-'.bin2hex(random_bytes(6));
    mkdir("{$this->storage}/app", 0777, true);
    $this->realStorage = storage_path();
    app()->useStoragePath($this->storage);
});

afterEach(function () {
    app()->useStoragePath($this->realStorage);
    Carbon::setTestNow();

    foreach (glob("{$this->storage}/app/*") ?: [] as $file) {
        unlink($file);
    }

    rmdir("{$this->storage}/app");
    rmdir($this->storage);
});

it('schedules the heartbeat every minute', function () {
    $event = coreHeartbeatEvent();

    expect($event->expression)->toBe('* * * * *')
        ->and($event->isDue(app()))->toBeTrue();
});

it('writes the current Unix time to storage/app/scheduler-heartbeat', function () {
    Carbon::setTestNow('2026-12-01 10:00:00');

    coreHeartbeatEvent()->run(app());

    expect(file_get_contents("{$this->storage}/app/scheduler-heartbeat"))
        ->toBe(Carbon::parse('2026-12-01 10:00:00')->getTimestamp()."\n")
        // Written through a temp file and a rename: no leftovers.
        ->and(glob("{$this->storage}/app/*"))->toBe(["{$this->storage}/app/scheduler-heartbeat"]);
});

it('replaces the previous heartbeat', function () {
    file_put_contents("{$this->storage}/app/scheduler-heartbeat", "1\n");
    Carbon::setTestNow('2026-12-01 10:05:00');

    coreHeartbeatEvent()->run(app());

    expect(file_get_contents("{$this->storage}/app/scheduler-heartbeat"))
        ->toBe(Carbon::parse('2026-12-01 10:05:00')->getTimestamp()."\n");
});
