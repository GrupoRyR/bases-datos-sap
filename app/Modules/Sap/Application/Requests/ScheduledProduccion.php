<?php

namespace App\Modules\Sap\Application\Requests;

use App\Modules\Sap\Contracts\Data\UpdateRequestData;
use App\Modules\Sap\Contracts\Enums\Company;
use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\UpdateRequests;
use Illuminate\Support\Facades\Log;

/**
 * The daytime PRODUCCION requests of SGX (panel ticket 20261130-panel-003):
 * production is keyed into SAP during the day, so at each configured time
 * the schedule asks for the whole dataset through the same contract the
 * panel's button uses, and the robot serves it in its per-minute check.
 * An identical request still waiting is joined, never stacked.
 *
 * The requester is a system one with an address under .invalid, which can
 * never receive mail. Nothing in the app or the robot mails requesters.
 */
final class ScheduledProduccion
{
    public const REQUESTER_NAME = 'Programado';

    public const REQUESTER_EMAIL = 'programado@bases-sap.invalid';

    public function __construct(private readonly UpdateRequests $requests) {}

    public function place(): UpdateRequestData
    {
        return $this->requests->request(Company::Sgx, Dataset::Produccion, null, self::REQUESTER_EMAIL, self::REQUESTER_NAME);
    }

    /**
     * The valid "HH:MM" times of a comma-separated list, in order and without
     * repeats. A bad entry is skipped with a warning and never throws, so it
     * cannot break the other scheduled tasks. Empty means none.
     *
     * @return list<string>
     */
    public static function times(string $configured): array
    {
        $times = [];

        foreach (explode(',', $configured) as $entry) {
            $entry = trim($entry);

            if ($entry === '') {
                continue;
            }

            if (preg_match('/^([01]?\d|2[0-3]):([0-5]\d)$/', $entry, $parts) !== 1) {
                Log::warning('sap.scheduled_produccion.bad_time', ['valor' => $entry]);

                continue;
            }

            $times[] = sprintf('%02d:%s', (int) $parts[1], $parts[2]);
        }

        return array_values(array_unique($times));
    }
}
