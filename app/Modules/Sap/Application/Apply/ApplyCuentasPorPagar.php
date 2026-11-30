<?php

namespace App\Modules\Sap\Application\Apply;

use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Domain\Runs\RunType;
use App\Modules\Sap\Models\Run;
use Carbon\CarbonImmutable;
use Carbon\CarbonInterface;
use Illuminate\Support\Facades\DB;

/**
 * Applies a closed CUENTAS_POR_PAGAR run (docs/contrato-robot.md, section
 * 14.3). The caller wraps it in one transaction on the cartera connection,
 * so each part of the company is replaced at once and never seen empty.
 *
 * Each part the run brings replaces every row of the company: what was paid
 * or crossed since the last run disappears. CloseRun already refused an
 * empty cuentas_por_pagar; an empty saldos_favor empties that part.
 *
 * As in CARTERA (ApplyCartera), cuentas_por_pagar carries fecha_corte, the
 * Bogota date of extraida_en that its overdue days are counted to, and the
 * nightly full run also keeps the photo of its own cut-off date (the day
 * before), replacing an earlier photo of the same company and day, with the
 * overdue days counted to that date. saldos_favor has neither.
 */
final class ApplyCuentasPorPagar
{
    /** Lines per insert: 41 columns stay under the placeholder limits. */
    private const CHUNK = 200;

    /** The daily photos of cuentas_por_pagar, one per company and fecha_corte. */
    public const PHOTOS = 'cuentas_por_pagar_fotos';

    public function apply(Run $run, CarbonInterface $appliedAt): void
    {
        $db = DB::connection(Dataset::CuentasPorPagar->connection());
        $company = $run->empresa->value;
        $cutOff = $run->fecha_corte === null ? null : CarbonImmutable::parse($run->fecha_corte->toDateString());
        $countedTo = $run->extraida_en->setTimezone((string) config('app.timezone'))->toDateString();

        foreach (array_keys($run->partes) as $name) {
            $part = Part::from($name);
            $dated = $part === Part::AccountsPayable;
            $photo = $dated && $run->tipo === RunType::Full && $cutOff !== null;

            $db->table($part->table())->where('empresa', $company)->delete();

            if ($photo) {
                $db->table(self::PHOTOS)->where('empresa', $company)->where('fecha_corte', $cutOff->toDateString())->delete();
            }

            $run->rowsOf($part)->chunk(self::CHUNK)->each(function ($lines) use ($db, $part, $run, $company, $appliedAt, $dated, $photo, $cutOff, $countedTo) {
                $lines = $lines->map(fn (array $line): array => [
                    'empresa' => $company,
                    ...$line,
                    'sincronizado_en' => $appliedAt,
                    'corrida_id' => $run->id,
                ])->values()->all();

                $db->table($part->table())->insert($dated
                    ? array_map(fn (array $line): array => [...$line, 'fecha_corte' => $countedTo], $lines)
                    : $lines);

                if ($photo) {
                    $db->table(self::PHOTOS)->insert(array_map(fn (array $line): array => [
                        ...$line,
                        'fecha_corte' => $cutOff->toDateString(),
                        // A line without a due date has no overdue days to recount.
                        'dias' => $line['fecha_vencimiento'] === null
                            ? $line['dias']
                            : (int) CarbonImmutable::parse($line['fecha_vencimiento'])->diffInDays($cutOff, false),
                    ], $lines));
                }
            });
        }
    }
}
