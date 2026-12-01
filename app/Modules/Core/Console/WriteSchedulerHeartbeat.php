<?php

namespace App\Modules\Core\Console;

use RuntimeException;

/**
 * Scheduled every minute as "core:latido": writes the current Unix time to
 * storage/app/scheduler-heartbeat. After a deploy, `estado-cron` of
 * deploy/despachar.sh reads its age to prove that cron runs schedule:run.
 */
final class WriteSchedulerHeartbeat
{
    public const string NAME = 'core:latido';

    public const string PATH = 'app/scheduler-heartbeat';

    public function __invoke(): void
    {
        $path = storage_path(self::PATH);
        $tmp = $path.'.'.getmypid().'.tmp';

        // Temp file and rename: the dispatcher never reads a half-written file.
        if (file_put_contents($tmp, now()->getTimestamp()."\n") === false || ! rename($tmp, $path)) {
            @unlink($tmp);

            throw new RuntimeException("Could not write the scheduler heartbeat to {$path}.");
        }
    }
}
