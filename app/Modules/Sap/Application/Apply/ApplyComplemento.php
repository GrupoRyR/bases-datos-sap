<?php

namespace App\Modules\Sap\Application\Apply;

use App\Modules\Sap\Contracts\Enums\Dataset;
use App\Modules\Sap\Contracts\Enums\Part;
use App\Modules\Sap\Models\Run;
use Illuminate\Database\Connection;
use Illuminate\Database\Query\Builder;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\LazyCollection;
use LogicException;

/**
 * Applies a closed complemento run (docs/contrato-robot.md, section 10.5):
 * it writes only the kilos and codigo_envio of the company's VENTAS lines of
 * the range, by key, and the ciudad_envio, familia_gsp, entrega and
 * unidad_medida each batch header brought; a column a batch left out stays
 * as it was on that batch's lines. It inserts and deletes nothing and touches no other
 * column, not even sincronizado_en nor corrida_id, so the frozen history
 * Comisiones reads keeps every value it had. The caller first checks that
 * the received lines are exactly the stored ones (unmatched) and wraps the
 * update in one transaction on the ventas connection; the open run lock
 * keeps every other VENTAS run of the company out meanwhile, so the stored
 * lines cannot change in between.
 */
final class ApplyComplemento
{
    /** The columns the run may fill, each set by its own CASE on the line key; kilos and codigo_envio always come. */
    private const FILLED = ['kilos', 'codigo_envio', 'ciudad_envio', 'familia_gsp', 'entrega', 'unidad_medida'];

    /**
     * Lines per update: four placeholders per line in each of up to six CASEs
     * plus up to one doc_entry each keeps a statement near 5,000 placeholders,
     * well under the SQLite (32,766) and MySQL (65,535) limits.
     */
    private const CHUNK = 200;

    /**
     * How many received lines are not stored for the company in the range
     * (sobran) and how many stored lines of the range did not arrive (faltan).
     * Keys never repeat within a run, so each stored key is crossed off once.
     *
     * @return array{sobran: int, faltan: int}
     */
    public function unmatched(Run $run): array
    {
        $stored = [];

        foreach ($this->lines($run)->select(['tipo_objeto', 'doc_entry', 'linea'])->cursor() as $line) {
            $stored[self::key((array) $line)] = true;
        }

        $extra = 0;

        foreach ($run->rowsOf(Part::Sales) as $line) {
            $key = self::key($line);

            if (isset($stored[$key])) {
                unset($stored[$key]);
            } else {
                $extra++;
            }
        }

        return ['sobran' => $extra, 'faltan' => count($stored)];
    }

    public function apply(Run $run): void
    {
        $connection = DB::connection(Dataset::Ventas->connection());
        $table = $connection->getQueryGrammar()->wrapTable(Part::Sales->table());
        [$from, $until] = $this->range($run);

        foreach ($run->batchesOf(Part::Sales) as $batch) {
            // A batch fills only the columns its header brought.
            $filled = array_values(array_diff(self::FILLED, $batch['omitted']));

            LazyCollection::make($batch['rows'])->chunk(self::CHUNK)->each(
                fn (LazyCollection $lines) => $this->update($connection, $table, $filled, $lines, [$run->empresa->value, $from, $until]),
            );
        }
    }

    /**
     * @param  list<string>  $filled
     * @param  LazyCollection<int, array<string, mixed>>  $lines
     * @param  array{0: string, 1: string, 2: string}  $scope  The company and the range.
     */
    private function update(Connection $connection, string $table, array $filled, LazyCollection $lines, array $scope): void
    {
        $sets = [];
        $bindings = [];

        foreach ($filled as $column) {
            $cases = [];

            foreach ($lines as $line) {
                $cases[] = 'WHEN tipo_objeto = ? AND doc_entry = ? AND linea = ? THEN ?';
                array_push($bindings, $line['tipo_objeto'], $line['doc_entry'], $line['linea'], $line[$column]);
            }

            $sets[] = "{$column} = CASE ".implode(' ', $cases)." ELSE {$column} END";
        }

        $entries = array_values(array_unique($lines->pluck('doc_entry')->all()));

        $connection->update(
            "UPDATE {$table} SET ".implode(', ', $sets)
            .' WHERE empresa = ? AND fecha_contabilizacion BETWEEN ? AND ?'
            .' AND doc_entry IN ('.implode(', ', array_fill(0, count($entries), '?')).')',
            [...$bindings, ...$scope, ...$entries],
        );
    }

    /** The company's stored lines of the run's range. */
    private function lines(Run $run): Builder
    {
        return DB::connection(Dataset::Ventas->connection())->table(Part::Sales->table())
            ->where('empresa', $run->empresa->value)
            ->whereBetween('fecha_contabilizacion', $this->range($run));
    }

    /**
     * @return array{0: string, 1: string}
     */
    private function range(Run $run): array
    {
        return [
            $run->ventana_desde?->toDateString() ?? throw new LogicException("Complemento run {$run->id} has no ventana_desde."),
            $run->ventana_hasta?->toDateString() ?? throw new LogicException("Complemento run {$run->id} has no ventana_hasta."),
        ];
    }

    /**
     * @param  array<string, mixed>  $line
     */
    private static function key(array $line): string
    {
        return implode(':', array_map(fn (mixed $value): int => (int) $value, [$line['tipo_objeto'], $line['doc_entry'], $line['linea']]));
    }
}
