<?php

use Symfony\Component\Process\ExecutableFinder;
use Symfony\Component\Process\Process;

/*
|--------------------------------------------------------------------------
| deploy/asegurar-cron.sh
|--------------------------------------------------------------------------
|
| The cPanel account has one crontab shared by five apps. Each test runs the
| script with a temp HOME and a fake `crontab` (CRONTAB_BIN) that keeps the
| table in a temp file, so the machine's real crontab is never read or
| written.
|
*/

const CRON_TEST_APP = '/home/fixture/bases-sap';

const CRON_TEST_LINE = '* * * * * cd /home/fixture/bases-sap && /opt/alt/php83/usr/bin/php artisan schedule:run >> /dev/null 2>&1';

const CRON_TEST_WANT = CRON_TEST_LINE.' # oficina:bases-sap';

/**
 * The shared crontab as it is on the server (other apps' paths invented),
 * with Bases SAP's line added by hand, unmarked, at the end.
 */
const CRON_TEST_SHARED = <<<'CRON'
    MAILTO=""
    */5 * * * * cd /home/fixture/firmas && /usr/local/bin/php cron.php >/dev/null 2>&1
    SHELL="/bin/bash"
    * * * * * cd /home/fixture/gestor-cartera && /usr/local/bin/php artisan schedule:run >> /dev/null 2>&1

    SHELL="/bin/bash"
    * * * * * cd /home/fixture/panel/current && /opt/alt/php83/usr/bin/php artisan schedule:run >> /dev/null 2>&1

    SHELL="/bin/bash"
    * * * * * cd /home/fixture/agente-ryr && /usr/local/bin/php artisan schedule:run >> /dev/null 2>&1

    * * * * * cd /home/fixture/bases-sap && /opt/alt/php83/usr/bin/php artisan schedule:run >> /dev/null 2>&1

    CRON;

/** Git for Windows' bash on Windows (never WSL), bash from PATH elsewhere. */
function cronBash(): ?string
{
    if (PHP_OS_FAMILY !== 'Windows') {
        return (new ExecutableFinder)->find('bash');
    }

    $execPath = new Process(['git', '--exec-path']);
    $execPath->run();

    if (! $execPath->isSuccessful()) {
        return null;
    }

    $bash = dirname(trim($execPath->getOutput()), 3).'/bin/bash.exe';

    return is_file($bash) ? $bash : null;
}

/**
 * A temp HOME and the fake crontab. The fake answers `-l` like the real one
 * (exit 1 and "no crontab for …" when there is none), installs a file or
 * stdin, and logs every call. With FAKE_CRONTAB_CORRUPT set, its first
 * install changes the first line, the way a broken write would; with
 * FAKE_CRONTAB_WRITE_ERROR, its first install fails with that message.
 * FAKE_CRONTAB_LIST_ERROR (plus FAKE_CRONTAB_LIST_LEAK, which prints the
 * table first) and FAKE_CRONTAB_LIST_STDERR (a file) make `-l` fail.
 *
 * @return array{root: string, home: string, bash: string, crontab: string, table: string, log: string}
 */
function cronFixture(string $bash): array
{
    $root = str_replace('\\', '/', sys_get_temp_dir()).'/cron-'.bin2hex(random_bytes(6));
    mkdir("{$root}/home", 0777, true);

    file_put_contents("{$root}/crontab-stub", <<<'BASH'
        #!/usr/bin/env bash
        set -euo pipefail
        printf '%s\n' "$*" >> "$FAKE_CRONTAB_LOG"
        table="$FAKE_CRONTAB_FILE"
        case "${1:-}" in
            -l)
                if [ -n "${FAKE_CRONTAB_LIST_ERROR:-}" ]; then
                    # A crontab that leaks the table on stdout before it fails.
                    if [ -n "${FAKE_CRONTAB_LIST_LEAK:-}" ] && [ -f "$table" ]; then
                        cat "$table"
                    fi
                    echo "crontab: $FAKE_CRONTAB_LIST_ERROR" >&2
                    exit 1
                fi
                if [ -n "${FAKE_CRONTAB_LIST_STDERR:-}" ]; then
                    cat "$FAKE_CRONTAB_LIST_STDERR" >&2
                    exit 1
                fi
                if [ ! -f "$table" ]; then
                    echo "no crontab for fixture" >&2
                    exit 1
                fi
                cat "$table"
                ;;
            *)
                source="${1:--}"
                [ "$source" = - ] && source=/dev/stdin
                if [ -n "${FAKE_CRONTAB_WRITE_ERROR:-}" ] && [ ! -f "$table.refused" ]; then
                    touch "$table.refused"
                    echo "crontab: $FAKE_CRONTAB_WRITE_ERROR" >&2
                    exit 1
                fi
                if [ -n "${FAKE_CRONTAB_CORRUPT:-}" ] && [ ! -f "$table.corrupted" ]; then
                    touch "$table.corrupted"
                    sed '1s/.*/MAILTO="broken"/' "$source" > "$table"
                else
                    cat "$source" > "$table"
                fi
                ;;
        esac

        BASH);
    chmod("{$root}/crontab-stub", 0755);

    return [
        'root' => $root,
        'home' => "{$root}/home",
        'bash' => $bash,
        'crontab' => "{$root}/crontab-stub",
        'table' => "{$root}/table",
        'log' => "{$root}/crontab.log",
    ];
}

/**
 * Runs `bash deploy/asegurar-cron.sh bases-sap <app> <line>`.
 *
 * @param  array{root: string, home: string, bash: string, crontab: string, table: string, log: string}  $fx
 * @param  array<string, string|false>  $env  false removes the variable
 * @param  list<string>|null  $args
 */
function cronRun(array $fx, array $env = [], ?array $args = null): Process
{
    $process = new Process([$fx['bash'], 'deploy/asegurar-cron.sh', ...($args ?? ['bases-sap', CRON_TEST_APP, CRON_TEST_LINE])], base_path(), [
        'HOME' => $fx['home'],
        'CRONTAB_BIN' => $fx['crontab'],
        'FAKE_CRONTAB_FILE' => $fx['table'],
        'FAKE_CRONTAB_LOG' => $fx['log'],
        ...$env,
    ]);
    $process->setTimeout(60);
    $process->run();

    return $process;
}

/**
 * @param  array{root: string, home: string, bash: string, crontab: string, table: string, log: string}  $fx
 */
function cronTable(array $fx): ?string
{
    return is_file($fx['table']) ? (string) file_get_contents($fx['table']) : null;
}

/**
 * The backups of the crontab, oldest first.
 *
 * @param  array{root: string, home: string, bash: string, crontab: string, table: string, log: string}  $fx
 * @return list<string>
 */
function cronBackups(array $fx): array
{
    $files = glob("{$fx['home']}/respaldos/crontab/*.txt") ?: [];
    sort($files);

    return array_values($files);
}

/**
 * @param  array{root: string, home: string, bash: string, crontab: string, table: string, log: string}  $fx
 * @return list<string>
 */
function cronWrites(array $fx): array
{
    $calls = is_file($fx['log']) ? file($fx['log'], FILE_IGNORE_NEW_LINES) ?: [] : [];

    return array_values(array_filter($calls, fn (string $call): bool => $call !== '-l'));
}

/**
 * PATH set to one folder only. On Windows the inherited variable is "Path",
 * so it is removed, or the child would get both.
 *
 * @return array<string, string|false>
 */
function cronPathEnv(string $dir): array
{
    return PHP_OS_FAMILY === 'Windows' ? ['Path' => false, 'PATH' => $dir] : ['PATH' => $dir];
}

function cronRemove(string $path): void
{
    if (is_link($path) || is_file($path)) {
        @chmod($path, 0666);
        unlink($path);

        return;
    }

    if (! is_dir($path)) {
        return;
    }

    foreach (scandir($path) ?: [] as $entry) {
        if ($entry !== '.' && $entry !== '..') {
            cronRemove("{$path}/{$entry}");
        }
    }

    rmdir($path);
}

beforeEach(function () {
    $bash = cronBash();

    if ($bash === null) {
        $this->markTestSkipped('The cron tests need bash.');
    }

    $this->fx = cronFixture($bash);
});

afterEach(function () {
    if (isset($this->fx)) {
        cronRemove($this->fx['root']);
    }
});

it('adds the marked line at the end when it is missing, after a backup', function () {
    $before = "MAILTO=\"\"\n* * * * * cd /home/fixture/panel/current && php artisan schedule:run >> /dev/null 2>&1\n";
    file_put_contents($this->fx['table'], $before);

    $process = cronRun($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($process->getOutput())->toContain('cron: línea agregada')
        ->and(cronTable($this->fx))->toBe($before.CRON_TEST_WANT."\n")
        ->and(cronBackups($this->fx))->toHaveCount(1)
        ->and(file_get_contents(cronBackups($this->fx)[0]))->toBe($before)
        ->and(basename(cronBackups($this->fx)[0]))->toMatch('/^\d{4}-\d{2}-\d{2}_\d{6}_bases-sap\.txt$/')
        // Which crontab it used, once, on stderr.
        ->and(substr_count($process->getErrorOutput(), 'cron: usando '))->toBe(1)
        ->and($process->getErrorOutput())->toContain("cron: usando {$this->fx['crontab']}\n")
        // It never prints the crontab.
        ->and($process->getOutput().$process->getErrorOutput())->not->toContain('panel/current');
});

it('touches nothing and makes no backup when the marked line is already there', function () {
    $table = "MAILTO=\"\"\n".CRON_TEST_WANT."\n";
    file_put_contents($this->fx['table'], $table);

    $process = cronRun($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toBe("cron: ya estaba\n")
        ->and(cronTable($this->fx))->toBe($table)
        ->and(cronWrites($this->fx))->toBe([])
        ->and(cronBackups($this->fx))->toBe([]);
});

it('adopts the unmarked line of the app in place and keeps every other line byte for byte', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx);
    $after = (string) cronTable($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($after)->toBe(str_replace(
            "\n".CRON_TEST_LINE."\n",
            "\n".CRON_TEST_WANT."\n",
            CRON_TEST_SHARED,
        ))
        // One schedule:run for the app, never two.
        ->and(substr_count($after, 'cd /home/fixture/bases-sap '))->toBe(1)
        ->and($after)->not->toContain("\r")
        ->and(file_get_contents(cronBackups($this->fx)[0]))->toBe(CRON_TEST_SHARED);

    // A second deploy finds it in place.
    $again = cronRun($this->fx);

    expect($again->getOutput())->toBe("cron: ya estaba\n")
        ->and(cronTable($this->fx))->toBe($after)
        ->and(cronBackups($this->fx))->toHaveCount(1);
});

it('replaces an outdated marked line and drops duplicates of the app line', function () {
    $old = '* * * * * cd /home/fixture/bases-sap && /usr/local/bin/php artisan schedule:run >> /dev/null 2>&1 # oficina:bases-sap';
    $table = "MAILTO=\"\"\n{$old}\nSHELL=\"/bin/bash\"\n".CRON_TEST_LINE."\n";
    file_put_contents($this->fx['table'], $table);

    $process = cronRun($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(cronTable($this->fx))->toBe("MAILTO=\"\"\n".CRON_TEST_WANT."\nSHELL=\"/bin/bash\"\n");
});

it('never adopts another office\'s line, a commented line or a similar folder', function () {
    $table = implode("\n", [
        '* * * * * cd /home/fixture/bases-sap && php artisan schedule:run # oficina:panel',
        '# * * * * * cd /home/fixture/bases-sap && php artisan schedule:run >> /dev/null 2>&1',
        '* * * * * cd /home/fixture/bases-sap-old && php artisan schedule:run >> /dev/null 2>&1',
        '* * * * * cd /home/fixture/bases-sap && php artisan queue:work --stop-when-empty',
    ])."\n";
    file_put_contents($this->fx['table'], $table);

    $process = cronRun($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(cronTable($this->fx))->toBe($table.CRON_TEST_WANT."\n");
});

it('creates the crontab when the account has none', function () {
    $process = cronRun($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(cronTable($this->fx))->toBe(CRON_TEST_WANT."\n")
        ->and(cronBackups($this->fx))->toHaveCount(1)
        ->and(file_get_contents(cronBackups($this->fx)[0]))->toBe('');
});

it('handles an empty crontab and one without a trailing newline', function (string $before, string $expected) {
    file_put_contents($this->fx['table'], $before);

    $process = cronRun($this->fx);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(cronTable($this->fx))->toBe($expected)
        ->and(file_get_contents(cronBackups($this->fx)[0]))->toBe($before);
})->with([
    'empty' => ['', CRON_TEST_WANT."\n"],
    'no trailing newline' => ["MAILTO=\"\"\nSHELL=\"/bin/bash\"", "MAILTO=\"\"\nSHELL=\"/bin/bash\"\n".CRON_TEST_WANT."\n"],
    'adopted last line without newline' => ["MAILTO=\"\"\n".CRON_TEST_LINE, "MAILTO=\"\"\n".CRON_TEST_WANT."\n"],
]);

it('never writes when the crontab cannot be read for another reason, and says why', function () {
    // Treating the error as an empty table would wipe the other apps' lines.
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx, ['FAKE_CRONTAB_LIST_ERROR' => 'permission denied']);

    // 69: unreadable, nothing changed. The dispatcher only warns about it.
    expect($process->getExitCode())->toBe(69)
        ->and($process->getErrorOutput())->toContain("cron: no se pudo leer el crontab, no se cambió nada (crontab: permission denied)\n")
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and(cronWrites($this->fx))->toBe([])
        ->and(cronBackups($this->fx))->toBe([]);
});

it('exits 69 without a write or a backup when the restricted key cannot read the crontab', function () {
    // What /usr/bin/crontab -l answers through the forced-command key on the server
    // (deploy run 46718307070): no pty, CageFS.
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);
    $stderr = "{$this->fx['root']}/stderr";
    file_put_contents($stderr, "Invalid argument\n");

    $process = cronRun($this->fx, ['FAKE_CRONTAB_LIST_STDERR' => $stderr]);

    expect($process->getExitCode())->toBe(69)
        ->and($process->getOutput())->toBe('')
        ->and($process->getErrorOutput())->toContain("cron: no se pudo leer el crontab, no se cambió nada (Invalid argument)\n")
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and(cronWrites($this->fx))->toBe([])
        ->and(cronBackups($this->fx))->toBe([]);
});

it('never prints what crontab -l wrote on stdout when it fails', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx, ['FAKE_CRONTAB_LIST_ERROR' => 'permission denied', 'FAKE_CRONTAB_LIST_LEAK' => '1']);
    $output = $process->getOutput().$process->getErrorOutput();

    expect($process->getExitCode())->toBe(69)
        ->and($output)->toContain('(crontab: permission denied)')
        ->and($output)->not->toContain('MAILTO')
        ->and($output)->not->toContain('gestor-cartera')
        ->and($output)->not->toContain('firmas')
        ->and(cronWrites($this->fx))->toBe([]);
});

it('gives only the first line of the error, without control characters and at most 200 characters', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);
    $stderr = "{$this->fx['root']}/stderr";
    file_put_contents($stderr, "crontab: \e[31mdenied\t".str_repeat('x', 300)."\nSECOND_LINE_9c1d\n");

    $process = cronRun($this->fx, ['FAKE_CRONTAB_LIST_STDERR' => $stderr]);
    $reason = substr('crontab: [31mdenied'.str_repeat('x', 300), 0, 200);

    expect($process->getExitCode())->toBe(69)
        ->and($process->getErrorOutput())->toContain("cron: no se pudo leer el crontab, no se cambió nada ({$reason})\n")
        ->and($process->getErrorOutput())->not->toContain("\e")
        ->and($process->getErrorOutput())->not->toContain('SECOND_LINE_9c1d')
        ->and(cronWrites($this->fx))->toBe([]);
});

it('says why the write failed and restores the backup', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx, ['FAKE_CRONTAB_WRITE_ERROR' => 'cannot write the table']);
    $backups = cronBackups($this->fx);
    $writes = cronWrites($this->fx);

    // The refused new table, then `crontab <backup>`.
    expect($process->getExitCode())->toBe(1)
        ->and($backups)->toHaveCount(1)
        ->and($process->getErrorOutput())->toContain('cron: no se pudo escribir (crontab: cannot write the table), restaurado ~/respaldos/crontab/'.basename($backups[0]))
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and($writes)->toHaveCount(2)
        ->and(basename($writes[1]))->toBe(basename($backups[0]))
        ->and($process->getOutput().$process->getErrorOutput())->not->toContain('gestor-cartera');
});

it('finds crontab on PATH without CRONTAB_BIN, also when PATH lacks /usr/bin', function () {
    file_put_contents($this->fx['table'], "MAILTO=\"\"\n");
    $bin = "{$this->fx['root']}/bin";
    mkdir($bin);
    copy($this->fx['crontab'], "{$bin}/crontab-fixture");
    chmod("{$bin}/crontab-fixture", 0755);

    // Only the fixture folder: the script appends /usr/local/bin:/usr/bin:/bin for its own tools.
    $process = cronRun($this->fx, [
        ...cronPathEnv($bin),
        'CRONTAB_BIN' => false,
        'CRONTAB_NAME' => 'crontab-fixture',
        'CRONTAB_FALLBACKS' => "{$this->fx['root']}/missing/crontab",
    ]);

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($process->getErrorOutput())->toMatch('#cron: usando \S*/bin/crontab-fixture\n#')
        ->and(cronTable($this->fx))->toBe("MAILTO=\"\"\n".CRON_TEST_WANT."\n");
});

it('falls back to the fixed crontab paths when PATH has none', function () {
    file_put_contents($this->fx['table'], "MAILTO=\"\"\n");
    mkdir("{$this->fx['root']}/usr-bin");
    $fallback = "{$this->fx['root']}/usr-bin/crontab";
    copy($this->fx['crontab'], $fallback);
    chmod($fallback, 0755);

    $process = cronRun($this->fx, [
        'CRONTAB_BIN' => false,
        'CRONTAB_NAME' => 'crontab-not-on-path-4b2e',
        'CRONTAB_FALLBACKS' => "{$this->fx['root']}/missing/crontab {$fallback}",
    ]);

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($process->getErrorOutput())->toContain("cron: usando {$fallback}\n")
        ->and(cronTable($this->fx))->toBe("MAILTO=\"\"\n".CRON_TEST_WANT."\n");
});

it('fails without touching anything when no crontab can be found', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx, [
        'CRONTAB_BIN' => false,
        'CRONTAB_NAME' => 'crontab-not-on-path-4b2e',
        'CRONTAB_FALLBACKS' => "{$this->fx['root']}/missing/crontab",
    ]);

    expect($process->getExitCode())->toBe(1)
        ->and($process->getErrorOutput())->toContain('cron: no se encontró crontab (PATH=')
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and(cronWrites($this->fx))->toBe([])
        ->and(is_dir("{$this->fx['home']}/respaldos"))->toBeFalse();
});

it('restores the backup and fails when the write changed another line', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx, ['FAKE_CRONTAB_CORRUPT' => '1']);
    $backups = cronBackups($this->fx);
    $writes = cronWrites($this->fx);

    // The new table, then `crontab <backup>`.
    expect($process->getExitCode())->not->toBe(0)
        ->and($process->getErrorOutput())->toContain('cron: verificación falló, restaurado')
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and($backups)->toHaveCount(1)
        ->and($writes)->toHaveCount(2)
        ->and(basename($writes[1]))->toBe(basename($backups[0]));
});

it('keeps only the latest 30 backups of its own office', function () {
    $dir = "{$this->fx['home']}/respaldos/crontab";
    mkdir($dir, 0700, true);

    foreach (range(1, 35) as $i) {
        file_put_contents(sprintf('%s/2000-01-01_0000%02d_bases-sap.txt', $dir, $i), "old {$i}\n");
    }

    // Another office's backups in the shared folder are never removed.
    foreach (range(1, 3) as $i) {
        file_put_contents(sprintf('%s/2000-01-01_0000%02d_panel.txt', $dir, $i), "panel {$i}\n");
    }

    file_put_contents($this->fx['table'], "MAILTO=\"\"\n");

    $process = cronRun($this->fx);
    $own = array_values(array_filter(cronBackups($this->fx), fn (string $file): bool => str_ends_with($file, '_bases-sap.txt')));

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($own)->toHaveCount(30)
        ->and(basename($own[0]))->toBe('2000-01-01_000007_bases-sap.txt')
        ->and(file_get_contents($own[29]))->toBe("MAILTO=\"\"\n")
        ->and(glob("{$dir}/*_panel.txt"))->toHaveCount(3);
});

it('refuses bad arguments without touching the crontab', function (array $args) {
    if (PHP_OS_FAMILY === 'Windows' && str_contains(implode('', $args), "\r")) {
        $this->markTestSkipped('The Windows command line drops a CR inside an argument; CI checks it on Linux.');
    }

    file_put_contents($this->fx['table'], CRON_TEST_SHARED);

    $process = cronRun($this->fx, [], $args);

    expect($process->getExitCode())->toBe(64)
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and(cronWrites($this->fx))->toBe([]);
})->with([
    'missing line' => [['bases-sap', CRON_TEST_APP]],
    'bad office id' => [['Bases SAP', CRON_TEST_APP, CRON_TEST_LINE]],
    'relative folder' => [['bases-sap', 'bases-sap', CRON_TEST_LINE]],
    'line with a newline' => [['bases-sap', CRON_TEST_APP, CRON_TEST_LINE."\n* * * * * id"]],
    'line with a carriage return' => [['bases-sap', CRON_TEST_APP, str_replace(' && ', "\r && ", CRON_TEST_LINE)]],
    'line already marked' => [['bases-sap', CRON_TEST_APP, CRON_TEST_WANT]],
]);

it('fails without touching the crontab while another deploy holds the lock (mkdir fallback)', function () {
    file_put_contents($this->fx['table'], CRON_TEST_SHARED);
    mkdir("{$this->fx['home']}/respaldos/crontab/.lock.d", 0700, true);

    $process = cronRun($this->fx, ['FLOCK_BIN' => 'no-such-flock', 'CRON_LOCK_WAIT' => '2']);

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('cron: no se pudo tomar el candado')
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and(cronWrites($this->fx))->toBe([])
        // It never releases a lock it does not own.
        ->and(is_dir("{$this->fx['home']}/respaldos/crontab/.lock.d"))->toBeTrue();
});

it('waits for the lock to be released (mkdir fallback)', function () {
    file_put_contents($this->fx['table'], "MAILTO=\"\"\n");
    $lock = "{$this->fx['home']}/respaldos/crontab/.lock.d";
    mkdir($lock, 0700, true);

    $holder = new Process([$this->fx['bash'], '-c', 'sleep 2; rmdir "$1"', 'holder', $lock]);
    $holder->start();

    $process = cronRun($this->fx, ['FLOCK_BIN' => 'no-such-flock', 'CRON_LOCK_WAIT' => '20']);
    $holder->wait();

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(cronTable($this->fx))->toBe("MAILTO=\"\"\n".CRON_TEST_WANT."\n")
        ->and(is_dir($lock))->toBeFalse();
});

it('fails without touching the crontab while another deploy holds the flock', function () {
    $probe = new Process([$this->fx['bash'], '-c', 'command -v flock']);
    $probe->run();

    if (! $probe->isSuccessful()) {
        $this->markTestSkipped('flock is not installed here; the mkdir fallback is tested above.');
    }

    file_put_contents($this->fx['table'], CRON_TEST_SHARED);
    $dir = "{$this->fx['home']}/respaldos/crontab";
    mkdir($dir, 0700, true);

    $holder = new Process([$this->fx['bash'], '-c', 'exec 9>"$1"; flock 9; echo held; sleep 6', 'holder', "{$dir}/.lock"]);
    $holder->start();
    $holder->waitUntil(fn (string $type, string $output): bool => str_contains($output, 'held'));

    $process = cronRun($this->fx, ['CRON_LOCK_WAIT' => '1']);
    $holder->stop(0);

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('cron: no se pudo tomar el candado')
        ->and(cronTable($this->fx))->toBe(CRON_TEST_SHARED)
        ->and(cronWrites($this->fx))->toBe([]);
});

it('keeps the script with LF endings', function () {
    expect((string) file_get_contents(base_path('deploy/asegurar-cron.sh')))->not->toContain("\r");
});
