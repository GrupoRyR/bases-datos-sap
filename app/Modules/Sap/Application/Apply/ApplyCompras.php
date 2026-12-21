<?php

namespace App\Modules\Sap\Application\Apply;

use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Models\Run;
use Carbon\CarbonInterface;
use Illuminate\Support\Facades\DB;

/**
 * Applies a closed COMPRAS run (docs/contrato-robot.md, section 16.3). The
 * caller wraps it in one transaction on the maestros connection.
 *
 * Every purchase order received is inserted or updated by company and
 * doc_entry, stamped with sincronizado_en and the run. In SAP an order is
 * never deleted, only closed or cancelled, and it comes again with its new
 * state, so nothing is ever deleted nor inactivated here: an order that did
 * not come stays as it was. An empty run changes nothing.
 */
final class ApplyCompras
{
    /** Rows per statement: well under the placeholder limits of MySQL and SQLite. */
    private const CHUNK = 200;

    public function apply(Run $run, CarbonInterface $appliedAt): void
    {
        $part = Part::PurchaseOrders;
        $key = ['empresa', ...$part->key()];

        $run->rowsOf($part)->chunk(self::CHUNK)->each(function ($rows) use ($run, $part, $key, $appliedAt) {
            $rows = $rows->map(fn (array $row): array => [
                'empresa' => $run->empresa->value,
                ...$row,
                'sincronizado_en' => $appliedAt,
                'corrida_id' => $run->id,
            ])->values()->all();

            DB::connection(Dataset::Compras->connection())->table($part->table())
                ->upsert($rows, $key, array_values(array_diff(array_keys($rows[0]), $key)));
        });
    }
}
