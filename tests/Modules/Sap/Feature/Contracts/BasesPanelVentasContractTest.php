<?php

use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/*
| Contract bases-panel-ventas (N1): v_ventas keeps giving the Panel what it
| reads. consumers/bases-panel-ventas.json is the Panel's own file, copied
| byte for byte; it changes only through a ticket from the Panel. Never
| edit it to make this test pass: a failure here means a change in
| v_ventas breaks the Panel.
*/

/**
 * The Panel's expected columns.
 *
 * @return list<array{name: string, mysql_types: list<string>, nullable: bool}>
 */
function panelVentasColumns(): array
{
    $contract = json_decode((string) file_get_contents(__DIR__.'/consumers/bases-panel-ventas.json'), true, flags: JSON_THROW_ON_ERROR);

    return $contract['columns'];
}

it('keeps every column the Panel reads in v_ventas', function () {
    $present = Schema::connection('ventas')->getColumnListing('v_ventas');
    $missing = array_values(array_diff(array_column(panelVentasColumns(), 'name'), $present));

    expect($missing)->toBe([], 'bases-panel-ventas: v_ventas has lost columns the Panel reads: '.implode(', ', $missing));
});

it('keeps the type and nullability of every column the Panel reads', function () {
    $connection = DB::connection('ventas');
    $found = collect($connection->select(
        'SELECT COLUMN_NAME AS name, DATA_TYPE AS type, IS_NULLABLE AS nullable FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ?',
        [$connection->getDatabaseName(), 'v_ventas'],
    ))->keyBy(fn (object $column): string => strtolower($column->name));

    $differences = [];

    foreach (panelVentasColumns() as $column) {
        $actual = $found->get($column['name']);

        if ($actual === null) {
            $differences[] = "{$column['name']}: missing in v_ventas";

            continue;
        }

        $type = strtolower($actual->type);

        if (! in_array($type, $column['mysql_types'], true)) {
            $differences[] = "{$column['name']}: DATA_TYPE is {$type}, the Panel accepts ".implode(', ', $column['mysql_types']);
        }

        if ($column['nullable'] === false && $actual->nullable !== 'NO') {
            $differences[] = "{$column['name']}: IS_NULLABLE is {$actual->nullable}, the Panel relies on NO";
        }
    }

    expect($differences)->toBe([], "bases-panel-ventas: v_ventas no longer matches the Panel:\n".implode("\n", $differences));
})->skip(fn (): bool => DB::connection('ventas')->getDriverName() !== 'mysql', 'information_schema.COLUMNS exists only on MySQL; SQLite has other type names and does not keep a view\'s nullability. CI checks it on MySQL 8.');
