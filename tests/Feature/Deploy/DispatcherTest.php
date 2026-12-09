<?php

use Symfony\Component\Process\ExecutableFinder;
use Symfony\Component\Process\Process;

/*
|--------------------------------------------------------------------------
| deploy/despachar.sh
|--------------------------------------------------------------------------
|
| The dispatcher is the only entry point of the deploy key. Each test builds a
| throwaway fixture: a bare "origin", the "app" clone the dispatcher works on,
| and a "work" clone that pushes new commits to origin/main. PHP and the deploy
| script are stubs that log what they were asked to do, so nothing real runs.
|
*/

/**
 * Git for Windows' bin/bash.exe sets up the PATH (git, grep, cut…) for the
 * script; System32\bash.exe would be WSL, so it is never used.
 */
function dispatcherBash(): ?string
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
 * Isolates every git call (the fixture's and the dispatcher's) from the
 * machine's own git config: no signing, hooks or default branch leak in.
 *
 * @return array<string, string>
 */
function dispatcherGitEnv(string $root): array
{
    return [
        'GIT_CONFIG_GLOBAL' => "{$root}/gitconfig",
        'GIT_CONFIG_NOSYSTEM' => '1',
        'GIT_AUTHOR_NAME' => 'Fixture',
        'GIT_AUTHOR_EMAIL' => 'fixture@example.test',
        'GIT_COMMITTER_NAME' => 'Fixture',
        'GIT_COMMITTER_EMAIL' => 'fixture@example.test',
    ];
}

function dispatcherGit(string $root, string $cwd, string ...$args): string
{
    $process = new Process(['git', ...$args], $cwd, dispatcherGitEnv($root));
    $process->setTimeout(60);
    $process->mustRun();

    return trim($process->getOutput());
}

/**
 * Commits the given files in the work clone, pushes them to origin/main and
 * returns the new sha. A null content deletes the file.
 *
 * @param  array<string, string|null>  $files
 */
function dispatcherPush(string $root, array $files, string $branch = 'main'): string
{
    $work = "{$root}/work";

    foreach ($files as $path => $contents) {
        if ($contents === null) {
            unlink("{$work}/{$path}");

            continue;
        }

        if (! is_dir(dirname("{$work}/{$path}"))) {
            mkdir(dirname("{$work}/{$path}"), 0777, true);
        }

        file_put_contents("{$work}/{$path}", $contents);
    }

    dispatcherGit($root, $work, 'add', '--all');
    dispatcherGit($root, $work, 'commit', '--quiet', '--message', 'fixture '.count($files));
    dispatcherGit($root, $work, 'push', '--quiet', 'origin', "HEAD:{$branch}");

    return dispatcherGit($root, $work, 'rev-parse', 'HEAD');
}

/**
 * The stubs and a plain app folder: enough for the orders that never touch git.
 * Tests that need repositories call dispatcherRepos() first.
 *
 * @return array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}
 */
function dispatcherFixture(string $bash): array
{
    $root = str_replace('\\', '/', sys_get_temp_dir()).'/despachar-'.bin2hex(random_bytes(6));
    mkdir($root);
    touch("{$root}/gitconfig");
    mkdir("{$root}/app/storage", 0777, true);

    // `$PHP artisan …`: logs its arguments and exits with STUB_PHP_EXIT.
    file_put_contents("{$root}/php-stub", <<<'BASH'
        #!/usr/bin/env bash
        printf '%s\n' "$*" >> "$STUB_LOG"
        printf 'php stub: %s\n' "$*"
        exit "${STUB_PHP_EXIT:-0}"

        BASH);
    chmod("{$root}/php-stub", 0755);

    // What deploy/deploy.sh does with DEPLOY_REF, DEPLOY_MODE and DEPLOY_CONFIRM, without
    // composer or artisan.
    file_put_contents("{$root}/deploy-stub", <<<'BASH'
        set -euo pipefail
        if [ "${DEPLOY_MODE:-}" = revert ]; then
            printf 'revert %s\n' "$DEPLOY_REF" >> "$STUB_LOG"
            git reset --quiet --hard "$DEPLOY_REF"
        else
            printf 'deploy %s\n' "$DEPLOY_REF" >> "$STUB_LOG"
            git fetch --quiet origin
            git merge --quiet --ff-only "$DEPLOY_REF"
        fi
        mkdir -p storage/app/deploy
        git rev-parse HEAD > storage/app/deploy/deployed
        if [ "${DEPLOY_CONFIRM:-}" != later ]; then
            git rev-parse HEAD > storage/app/deploy/commit
        fi

        BASH);

    // A deploy (or revert) that "succeeds" without moving HEAD.
    file_put_contents("{$root}/noop-deploy-stub", <<<'BASH'
        printf '%s %s\n' "${DEPLOY_MODE:-deploy}" "$DEPLOY_REF" >> "$STUB_LOG"

        BASH);

    // deploy/asegurar-cron.sh: logs its three arguments, one per line, to cron.log.
    // STUB_CRON_STDERR is a line it writes to stderr, like the real script's reason.
    file_put_contents("{$root}/cron-stub", <<<'BASH'
        printf '%s\n' "$@" >> "$STUB_CRON_LOG"
        printf 'cron: stub\n'
        if [ -n "${STUB_CRON_STDERR:-}" ]; then
            printf '%s\n' "$STUB_CRON_STDERR" >&2
        fi
        exit "${STUB_CRON_EXIT:-0}"

        BASH);

    // `crontab -l` only, from FAKE_CRONTAB_FILE: estado-cron never writes. With
    // FAKE_CRONTAB_LIST_ERROR it prints the table on stdout anyway and fails.
    file_put_contents("{$root}/crontab-stub", <<<'BASH'
        #!/usr/bin/env bash
        [ "${1:-}" = -l ] || { echo "crontab stub: only -l" >&2; exit 2; }
        if [ -n "${FAKE_CRONTAB_LIST_ERROR:-}" ]; then
            cat "$FAKE_CRONTAB_FILE" 2>/dev/null
            printf 'crontab: %s\nSECOND_LINE_5e2a\n' "$FAKE_CRONTAB_LIST_ERROR" >&2
            exit 1
        fi
        [ -f "$FAKE_CRONTAB_FILE" ] || { echo "no crontab for fixture" >&2; exit 1; }
        cat "$FAKE_CRONTAB_FILE"

        BASH);
    chmod("{$root}/crontab-stub", 0755);

    return [
        'root' => $root,
        'app' => "{$root}/app",
        'bash' => $bash,
        'php' => "{$root}/php-stub",
        'deploy' => "{$root}/deploy-stub",
        'noop' => "{$root}/noop-deploy-stub",
        'log' => "{$root}/stub.log",
    ];
}

/**
 * Replaces the plain app folder with a clone of a bare "origin" that has one
 * commit on main, plus the "work" clone that pushes the next ones.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherRepos(array $fx): void
{
    $root = $fx['root'];
    dispatcherRemove($fx['app']);

    dispatcherGit($root, $root, 'init', '--quiet', '--bare', '--initial-branch=main', 'origin.git');
    dispatcherGit($root, $root, 'clone', '--quiet', "{$root}/origin.git", 'work');
    dispatcherGit($root, "{$root}/work", 'symbolic-ref', 'HEAD', 'refs/heads/main');
    dispatcherPush($root, [
        '.gitignore' => "/storage/\n/.env\n",
        'README.md' => "fixture\n",
        'database/migrations/0001_01_01_000000_create_users_table.php' => "<?php\n",
    ]);
    dispatcherGit($root, $root, 'clone', '--quiet', "{$root}/origin.git", 'app');

    mkdir("{$fx['app']}/storage/framework", 0777, true);
    mkdir("{$fx['app']}/storage/logs", 0777, true);
}

/**
 * Runs `bash deploy/despachar.sh` the way sshd does, with the order in
 * SSH_ORIGINAL_COMMAND.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 * @param  array<string, string|false>  $env  false removes the variable
 */
function dispatcherRun(array $fx, string $order, array $env = []): Process
{
    $process = new Process([$fx['bash'], 'deploy/despachar.sh'], base_path(), [
        ...dispatcherGitEnv($fx['root']),
        'SSH_ORIGINAL_COMMAND' => $order,
        'BASES_SAP_APP_DIR' => $fx['app'],
        'PHP' => $fx['php'],
        'DEPLOY_SCRIPT' => $fx['deploy'],
        'STUB_LOG' => $fx['log'],
        'STUB_PHP_EXIT' => '0',
        // The machine's own crontab is never read or written.
        'HOME' => "{$fx['root']}/home",
        'CRONTAB_BIN' => "{$fx['root']}/crontab-stub",
        'FAKE_CRONTAB_FILE' => "{$fx['root']}/crontab",
        'CRON_SCRIPT' => "{$fx['root']}/cron-stub",
        'STUB_CRON_LOG' => "{$fx['root']}/cron.log",
        ...$env,
    ]);
    $process->setTimeout(60);
    $process->run();

    return $process;
}

/**
 * The arguments deploy/asegurar-cron.sh got, one list per call.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 * @return list<list<string>>
 */
function dispatcherCronCalls(array $fx): array
{
    $path = "{$fx['root']}/cron.log";
    $lines = is_file($path) ? file($path, FILE_IGNORE_NEW_LINES) ?: [] : [];

    return array_chunk($lines, 3);
}

/**
 * The cron line the dispatcher asks for, with the default PHP of the server.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherCronLine(array $fx, string $php = '/opt/alt/php83/usr/bin/php'): string
{
    return "* * * * * cd {$fx['app']} && {$php} artisan schedule:run >> /dev/null 2>&1";
}

/**
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherHead(array $fx): string
{
    return dispatcherGit($fx['root'], $fx['app'], 'rev-parse', 'HEAD');
}

/**
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherLog(array $fx): string
{
    return is_file($fx['log']) ? (string) file_get_contents($fx['log']) : '';
}

/**
 * Today in Bogota, computed the way the dispatcher does. Git for Windows ships
 * no time zone data, so there the same command falls back to UTC.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherToday(array $fx): string
{
    $date = new Process([$fx['bash'], '-c', 'TZ=America/Bogota date +%Y-%m-%d']);

    return trim($date->mustRun()->getOutput());
}

/**
 * The trimmed contents of storage/app/deploy/<name>, or null when it is missing.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherMarker(array $fx, string $name): ?string
{
    $path = "{$fx['app']}/storage/app/deploy/{$name}";

    return is_file($path) ? trim((string) file_get_contents($path)) : null;
}

/**
 * Leaves the app the way a finished deploy that the workflow has not confirmed
 * yet does: HEAD and storage/app/deploy/deployed on a new commit of
 * origin/main, storage/app/deploy/previous and storage/app/deploy/commit (what
 * the robot follows) on the commit before. Returns [previous, release].
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 * @param  array<string, string|null>  $files
 * @return array{0: string, 1: string}
 */
function dispatcherRelease(array $fx, array $files): array
{
    $previous = dispatcherHead($fx);
    $release = dispatcherPush($fx['root'], $files);
    dispatcherGit($fx['root'], $fx['app'], 'pull', '--quiet', '--ff-only');

    @mkdir("{$fx['app']}/storage/app/deploy", 0777, true);
    file_put_contents("{$fx['app']}/storage/app/deploy/previous", "{$previous}\n");
    file_put_contents("{$fx['app']}/storage/app/deploy/deployed", "{$release}\n");
    file_put_contents("{$fx['app']}/storage/app/deploy/commit", "{$previous}\n");

    return [$previous, $release];
}

/**
 * Copies the real deploy/deploy.sh and the applier it runs into the app, untracked, the way
 * they sit on the server; composer and artisan stay stubbed.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 * @param  list<string>  $scripts
 */
function dispatcherDeployScripts(array $fx, array $scripts = ['deploy.sh', 'aplicar-env.sh']): void
{
    @mkdir("{$fx['app']}/deploy", 0777, true);

    foreach ($scripts as $script) {
        copy(base_path("deploy/{$script}"), "{$fx['app']}/deploy/{$script}");
    }
}

/**
 * A process that keeps running until the test stops it, and its pid as bash sees it: Git for
 * Windows' bash has pids of its own, so PHP's getmypid() would never look alive there.
 *
 * @return array{0: Process, 1: string}
 */
function dispatcherSleeper(string $bash): array
{
    $process = new Process([$bash, '-c', 'echo $$; exec sleep 600']);
    $process->setTimeout(null);
    $process->start();
    $process->waitUntil(fn (string $type, string $output): bool => str_contains($output, "\n"));

    return [$process, trim($process->getOutput())];
}

/** The pid of a bash process that already exited. */
function dispatcherDeadPid(string $bash): string
{
    $process = new Process([$bash, '-c', 'echo $$']);
    $process->mustRun();

    return trim($process->getOutput());
}

/**
 * Leaves storage/despachar.lock the way another run would: with its owner's pid (none for a
 * lock left by the code before the pid file), <age> seconds old.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherLock(array $fx, ?string $pid, int $age = 0): string
{
    $lock = "{$fx['app']}/storage/despachar.lock";
    mkdir($lock);

    if ($pid !== null) {
        file_put_contents("{$lock}/pid", "{$pid}\n");
    }

    if ($age > 0) {
        touch($lock, time() - $age);
    }

    return $lock;
}

/**
 * A deploy script that runs <prefix> under the dispatcher, then does what the deploy stub does.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 */
function dispatcherDeployWith(array $fx, string $prefix): string
{
    $path = "{$fx['root']}/deploy-with-".bin2hex(random_bytes(3));
    file_put_contents($path, $prefix."\n".file_get_contents($fx['deploy']));

    return $path;
}

/**
 * Runs the real deploy/deploy.sh in a fresh fixture app with vendor/, composer and artisan stubbed,
 * on a new commit. <case> breaks the named pipes of its output copy: '' (they work), 'make'
 * (mkfifo fails), 'open' or 'err' (stdout's or stderr's write end cannot be opened, through
 * DEPLOY_TEST_BREAK_PIPES). deploy.sh writes into two pipes the script reads; once it ends, the
 * script waits up to 10 seconds for each pipe to reach EOF, then passes on what came through
 * (stdout to stdout, stderr to stderr) and writes `left:` to stderr, followed by the pipes some
 * process still held open. Every tee deploy.sh starts writes to one of them, and a bash child
 * forked to become a tee holds both, so `left:` alone means none of them outlived deploy.sh.
 * Scanning /proc instead takes seconds per pass under Git for Windows' bash.
 *
 * @param  array{root: string, app: string, bash: string, php: string, deploy: string, noop: string, log: string}  $fx
 * @return array{0: Process, 1: string} the run and the commit it deployed
 */
function dispatcherDeployDirect(array $fx, string $case): array
{
    dispatcherRepos($fx);
    $app = $fx['app'];
    dispatcherDeployScripts($fx);
    mkdir("{$app}/vendor");
    file_put_contents("{$app}/vendor/autoload.php", "<?php\n");
    $sha = dispatcherPush($fx['root'], ['README.md' => "next\n"]);
    $bin = "{$fx['root']}/bin";
    mkdir($bin);
    file_put_contents("{$bin}/mkfifo", "#!/usr/bin/env bash\necho 'mkfifo: not here' >&2\nexit 1\n");
    chmod("{$bin}/mkfifo", 0755);

    $env = match ($case) {
        '' => [],
        'make' => ['STUB_BIN' => $bin],
        'open' => ['DEPLOY_TEST_BREAK_PIPES' => 'out'],
        'err' => ['DEPLOY_TEST_BREAK_PIPES' => 'err'],
    };
    // Git for Windows' bash needs the stub folder as a POSIX path in PATH.
    $script = <<<'BASH'
        if [ -n "${STUB_BIN:-}" ]; then PATH="$(cd "$STUB_BIN" && pwd):$PATH"; fi
        out="$OUTPUT_DIR/out"
        err="$OUTPUT_DIR/err"
        bash deploy/deploy.sh > >(cat > "$out"; : > "$out.eof") 2> >(cat > "$err"; : > "$err.eof")
        status=$?
        for _ in $(seq 100); do
            [ -f "$out.eof" ] && [ -f "$err.eof" ] && break
            sleep 0.1
        done
        cat "$out"
        cat "$err" >&2
        left=''
        [ -f "$out.eof" ] || left="$left stdout"
        [ -f "$err.eof" ] || left="$left stderr"
        echo "left:$left" >&2
        exit "$status"
        BASH;
    mkdir("{$fx['root']}/output");
    $process = new Process([$fx['bash'], '-c', $script], $app, [
        ...dispatcherGitEnv($fx['root']),
        'PHP' => $fx['php'],
        'COMPOSER_BIN' => $fx['php'],
        'STUB_LOG' => $fx['log'],
        'OUTPUT_DIR' => "{$fx['root']}/output",
        ...$env,
    ]);
    // A hung tee shows up as this timeout.
    $process->setTimeout(60);
    $process->run();

    return [$process, $sha];
}

/** Git marks its objects read-only, which blocks unlink() on Windows. */
function dispatcherRemove(string $path): void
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
            dispatcherRemove("{$path}/{$entry}");
        }
    }

    rmdir($path);
}

beforeEach(function () {
    $bash = dispatcherBash();

    if ($bash === null || (new ExecutableFinder)->find('git') === null) {
        $this->markTestSkipped('The dispatcher tests need bash and git.');
    }

    $this->fx = dispatcherFixture($bash);
});

afterEach(function () {
    if (isset($this->sleeper)) {
        $this->sleeper->stop(0);
    }

    if (isset($this->fx)) {
        dispatcherRemove($this->fx['root']);
    }
});

it('answers ping with ok', function () {
    $process = dispatcherRun($this->fx, 'ping');

    expect($process->getExitCode())->toBe(0)
        ->and($process->getOutput())->toBe("ok\n");
});

it('refuses anything outside the closed list without running it', function (string $order) {
    $process = dispatcherRun($this->fx, $order);

    expect($process->getExitCode())->toBe(64)
        ->and($process->getOutput())->toBe('')
        ->and($process->getErrorOutput())->toContain('order not allowed')
        ->and(dispatcherLog($this->fx))->toBe('');
})->with([
    'empty input' => [''],
    'unknown order' => ['reboot'],
    'uppercase' => ['PING'],
    'extra argument' => ['ping now'],
    'missing sha' => ['desplegar'],
    'revertir without sha' => ['revertir'],
    'confirmar without sha' => ['confirmar'],
    'sha plus extra argument' => ['desplegar '.str_repeat('a', 40).' now'],
    'estado with two arguments' => ['estado 20261130100000 20261130110000'],
    'estado-cron with an argument' => ['estado-cron now'],
    // The crontab is only written by desplegar, never on request.
    'asegurar-cron' => ['asegurar-cron'],
    'semicolon' => ['ping; id'],
    'and list' => ['ping && id'],
    'pipe' => ['estado | cat'],
    'redirect' => ['estado > out'],
    'command substitution' => ['desplegar $(id)'],
    'backticks' => ['`id`'],
    'newline' => ["ping\nid"],
    'tab' => ["ping\tnow"],
    'double space' => ['desplegar  '.str_repeat('a', 40)],
    // Secrets are set only by the user, in their own shell (deploy/set-secret.sh).
    'set-secret' => ['set-secret'],
    'set-secret with a key' => ['set-secret app-key'],
    'set-secret uppercase key' => ['set-secret APP_KEY'],
]);

it('refuses a malformed sha', function (string $order) {
    $process = dispatcherRun($this->fx, $order);

    expect($process->getExitCode())->toBe(64)
        ->and($process->getErrorOutput())->toContain('order not allowed')
        ->and(dispatcherLog($this->fx))->toBe('');
})->with([
    'too short' => ['desplegar abc123'],
    'too long' => ['desplegar '.str_repeat('a', 41)],
    'not hex' => ['desplegar '.str_repeat('g', 40)],
    'uppercase hex' => ['desplegar '.str_repeat('A', 40)],
    'previsualizar' => ['previsualizar 123'],
    'revertir' => ['revertir '.str_repeat('a', 39)],
    'confirmar' => ['confirmar '.str_repeat('a', 41)],
]);

it('refuses a malformed start moment for estado', function (string $order) {
    $process = dispatcherRun($this->fx, $order);

    expect($process->getExitCode())->toBe(64)
        ->and($process->getOutput())->toBe('')
        ->and($process->getErrorOutput())->toContain('order not allowed');
})->with([
    'too short' => ['estado 2026113010000'],
    'too long' => ['estado 202611301000000'],
    'letters' => ['estado 2026113010000a'],
    'hyphens' => ['estado 2026-11-30-1000'],
    'word' => ['estado hoy'],
]);

it('lists the pending migrations', function () {
    $process = dispatcherRun($this->fx, 'pendientes');

    expect($process->getExitCode())->toBe(0)
        ->and(dispatcherLog($this->fx))->toBe("artisan migrate:status --pending --no-ansi\n");
});

it('passes the exit code of puede-desplegar through', function (string $code) {
    $process = dispatcherRun($this->fx, 'puede-desplegar', ['STUB_PHP_EXIT' => $code]);

    expect($process->getExitCode())->toBe((int) $code)
        ->and(dispatcherLog($this->fx))->toBe("artisan sap:puede-desplegar --no-ansi\n");
})->with(['0', '1', '3']);

it('counts the migrations a commit would add without migrating', function () {
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], [
        'database/migrations/2026_11_01_000009_create_jobs_table.php' => "<?php\n",
        'app/Modules/Sap/database/migrations/2026_11_02_000009_create_items_table.php' => "<?php\n",
        'database/migrations/0001_01_01_000000_create_users_table.php' => "<?php // changed\n",
        'app/Modules/Sap/Models/Item.php' => "<?php\n",
    ]);
    $before = dispatcherHead($this->fx);

    $process = dispatcherRun($this->fx, "previsualizar {$sha}");

    expect($process->getExitCode())->toBe(0)
        ->and($process->getOutput())->toContain("migrations: 2\n")
        ->and($process->getOutput())->toContain('create_items_table.php')
        ->and($process->getOutput())->not->toContain('create_users_table.php')
        // The release before this feature has no applier: the env check is skipped, not failed.
        ->and($process->getErrorOutput())->toContain('env-cambios: no deploy/aplicar-env.sh on HEAD, not checked')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('counts a migration renamed to a new timestamp as a new one', function () {
    // Laravel tracks migrations by file name: the renamed file runs again as a new migration.
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], [
        'database/migrations/0001_01_01_000000_create_users_table.php' => null,
        'database/migrations/2026_12_01_000001_create_users_table.php' => "<?php\n",
    ]);

    $process = dispatcherRun($this->fx, "previsualizar {$sha}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toContain("database/migrations/2026_12_01_000001_create_users_table.php\n")
        ->and($process->getOutput())->toContain("migrations: 1\n")
        ->and($process->getOutput())->not->toContain('0001_01_01_000000');
});

it('previews which allowed keys the env-cambios of a commit would change, by name only', function () {
    dispatcherRepos($this->fx);
    dispatcherDeployScripts($this->fx);
    $dotenv = "APP_NAME=Demo\nLOG_LEVEL=debug\nFAKE_SECRET=not-a-secret\n";
    file_put_contents("{$this->fx['app']}/.env", $dotenv);
    $sha = dispatcherPush($this->fx['root'], [
        'deploy/env-permitidas' => "APP_NAME\nLOG_LEVEL\n",
        'deploy/env-cambios' => "# wanted\nLOG_LEVEL=warning\nAPP_NAME=Demo\n",
    ]);
    $before = dispatcherHead($this->fx);

    $process = dispatcherRun($this->fx, "previsualizar {$sha}");
    $output = $process->getOutput().$process->getErrorOutput();

    // On stderr, so the workflow's migration summary (stdout) stays as it is.
    expect($process->getExitCode())->toBe(0, $output)
        ->and($process->getOutput())->toBe("migrations: 0\n")
        ->and($process->getErrorOutput())->toContain("LOG_LEVEL: cambia\nAPP_NAME: igual\n")
        ->and($output)->not->toContain('warning')
        ->and($output)->not->toContain('Demo')
        ->and($output)->not->toContain('not-a-secret')
        ->and(file_get_contents("{$this->fx['app']}/.env"))->toBe($dotenv)
        ->and(dispatcherMarker($this->fx, 'env.previous'))->toBeNull()
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to preview a commit whose env-cambios is invalid', function () {
    dispatcherRepos($this->fx);
    dispatcherDeployScripts($this->fx);
    file_put_contents("{$this->fx['app']}/.env", "APP_NAME=Demo\n");
    $sha = dispatcherPush($this->fx['root'], [
        'deploy/env-permitidas' => "APP_NAME\n",
        'deploy/env-cambios' => "APP_DEBUG=true\n",
    ]);

    $process = dispatcherRun($this->fx, "previsualizar {$sha}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('env-cambios line 1 (APP_DEBUG): not in deploy/env-permitidas')
        ->and($process->getErrorOutput())->toContain("deploy/env-cambios of {$sha} refused")
        ->and(file_get_contents("{$this->fx['app']}/.env"))->toBe("APP_NAME=Demo\n");
});

it('deploys a fast-forward commit from origin/main', function () {
    dispatcherRepos($this->fx);
    $previous = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toContain("previous: {$previous}\n")
        ->and($process->getOutput())->toContain("deployed: {$sha}\n")
        ->and($process->getOutput())->toContain('revert')
        ->and($process->getOutput())->toContain("confirmar {$sha}")
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        // The robot follows storage/app/deploy/commit: it moves only with confirmar.
        ->and(dispatcherMarker($this->fx, 'commit'))->toBeNull()
        ->and(dispatcherLog($this->fx))->toBe("artisan sap:puede-desplegar --no-ansi\ndeploy {$sha}\n")
        // The shared crontab gets the scheduler line of this app, marked as its own.
        ->and(dispatcherCronCalls($this->fx))->toBe([['bases-sap', $this->fx['app'], dispatcherCronLine($this->fx)]])
        ->and(strpos($process->getOutput(), 'cron: stub'))->toBeLessThan(strpos($process->getOutput(), "deployed: {$sha}"))
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('asks for the cron line with the PHP binary of CRON_PHP', function () {
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", ['CRON_PHP' => '/usr/local/bin/php']);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(dispatcherCronCalls($this->fx))->toBe([['bases-sap', $this->fx['app'], dispatcherCronLine($this->fx, '/usr/local/bin/php')]]);
});

it('fails the deploy when the cron line cannot be ensured', function (string $exit) {
    dispatcherRepos($this->fx);
    $previous = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", [
        'STUB_CRON_EXIT' => $exit,
        'STUB_CRON_STDERR' => 'cron: no se pudo escribir (crontab: disk full), restaurado ~/respaldos/crontab/x.txt',
    ]);

    // deploy.sh finished, so the workflow can still revertir to the previous release.
    expect($process->getExitCode())->toBe(71)
        ->and($process->getErrorOutput())->toContain('could not ensure the cron line')
        // asegurar-cron.sh's own reason still reaches the log.
        ->and($process->getErrorOutput())->toContain('cron: no se pudo escribir (crontab: disk full)')
        ->and($process->getErrorOutput())->not->toContain('cron: aviso')
        ->and($process->getOutput())->toContain("previous: {$previous}\n")
        ->and($process->getOutput())->not->toContain('deployed:')
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBeNull()
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
})->with([
    'failed (write, check, no crontab)' => ['1'],
    'lock not taken' => ['75'],
]);

it('deploys with a warning when the key cannot read the crontab', function () {
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", [
        'STUB_CRON_EXIT' => '69',
        'STUB_CRON_STDERR' => 'cron: no se pudo leer el crontab, no se cambió nada (Invalid argument)',
    ]);

    // The heartbeat, checked by estado-cron, is the proof that the scheduler runs.
    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getErrorOutput())->toContain("cron: no se pudo leer el crontab, no se cambió nada (Invalid argument)\n")
        ->and($process->getErrorOutput())->toContain("cron: aviso: no se pudo leer el crontab con esta llave (Invalid argument); la línea no se aseguró\n")
        ->and($process->getErrorOutput())->not->toContain('could not ensure the cron line')
        ->and($process->getOutput())->toContain("deployed: {$sha}\n")
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBeNull()
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('answers already deployed with a warning when the key cannot read the crontab', function () {
    dispatcherRepos($this->fx);
    $head = dispatcherHead($this->fx);
    mkdir("{$this->fx['app']}/storage/app/deploy", 0777, true);
    file_put_contents("{$this->fx['app']}/storage/app/deploy/deployed", "{$head}\n");

    $process = dispatcherRun($this->fx, "desplegar {$head}", ['STUB_CRON_EXIT' => '69']);

    // Without a reason line from the script the warning still says something.
    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toContain('already deployed')
        ->and($process->getErrorOutput())->toContain("cron: aviso: no se pudo leer el crontab con esta llave (sin motivo); la línea no se aseguró\n");
});

it('does nothing but ensure the cron line when the commit is already deployed', function () {
    dispatcherRepos($this->fx);
    $head = dispatcherHead($this->fx);
    mkdir("{$this->fx['app']}/storage/app/deploy", 0777, true);
    file_put_contents("{$this->fx['app']}/storage/app/deploy/deployed", "{$head}\n");

    $process = dispatcherRun($this->fx, "desplegar {$head}");

    // The first deploy of this feature runs the old dispatcher, which knows no cron step:
    // the workflow sends desplegar again and this path writes the line.
    expect($process->getExitCode())->toBe(0)
        ->and($process->getOutput())->toContain('already deployed')
        ->and(dispatcherMarker($this->fx, 'commit'))->toBeNull()
        ->and(dispatcherLog($this->fx))->toBe('')
        ->and(dispatcherCronCalls($this->fx))->toBe([['bases-sap', $this->fx['app'], dispatcherCronLine($this->fx)]]);
});

it('ensures the cron line in the shared crontab with the real script', function () {
    dispatcherRepos($this->fx);
    dispatcherDeployScripts($this->fx, ['asegurar-cron.sh']);
    $crontab = "{$this->fx['root']}/crontab";
    $other = "MAILTO=\"\"\n* * * * * cd /home/fixture/panel/current && php artisan schedule:run >> /dev/null 2>&1\n";
    file_put_contents($crontab, $other);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    // A crontab stub that also installs, like the real one.
    $writer = "{$this->fx['root']}/crontab-writer";
    file_put_contents($writer, <<<'BASH'
        #!/usr/bin/env bash
        if [ "${1:-}" = -l ]; then cat "$FAKE_CRONTAB_FILE"; else cat "$1" > "$FAKE_CRONTAB_FILE"; fi

        BASH);
    chmod($writer, 0755);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", [
        'CRON_SCRIPT' => 'deploy/asegurar-cron.sh',
        'CRONTAB_BIN' => $writer,
    ]);

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($process->getOutput())->toContain('cron: línea agregada')
        ->and(file_get_contents($crontab))->toBe($other.dispatcherCronLine($this->fx)." # oficina:bases-sap\n");

    // estado-cron sees it; no heartbeat yet.
    $estado = dispatcherRun($this->fx, 'estado-cron', ['CRONTAB_BIN' => $writer]);

    expect($estado->getExitCode())->toBe(66)
        ->and($estado->getOutput())->toBe("cron: ok\nlatido: sin latido\n");
});

it('deploys without touching an unreadable crontab with the real script, and the heartbeat proves cron', function () {
    dispatcherRepos($this->fx);
    dispatcherDeployScripts($this->fx, ['asegurar-cron.sh']);
    $crontab = "{$this->fx['root']}/crontab";
    $hand = "* * * * * cd {$this->fx['app']} && /opt/alt/php83/usr/bin/php artisan schedule:run >> /dev/null 2>&1\n";
    file_put_contents($crontab, $hand);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    // The crontab stub fails -l the way the restricted key does on the server.
    $process = dispatcherRun($this->fx, "desplegar {$sha}", [
        'CRON_SCRIPT' => 'deploy/asegurar-cron.sh',
        'FAKE_CRONTAB_LIST_ERROR' => 'Invalid argument',
    ]);

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($process->getErrorOutput())->toContain('cron: aviso: no se pudo leer el crontab con esta llave (crontab: Invalid argument); la línea no se aseguró')
        ->and($process->getOutput())->toContain("deployed: {$sha}\n")
        ->and(file_get_contents($crontab))->toBe($hand)
        ->and(glob("{$this->fx['root']}/home/respaldos/crontab/*.txt") ?: [])->toBe([]);

    // The hand-made line runs the scheduler: a fresh heartbeat passes estado-cron.
    file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", (time() - 10)."\n");
    $estado = dispatcherRun($this->fx, 'estado-cron', ['FAKE_CRONTAB_LIST_ERROR' => 'Invalid argument']);

    expect($estado->getExitCode())->toBe(0, $estado->getErrorOutput())
        ->and($estado->getOutput())->toMatch('/^cron: falta\nlatido: 1[01]\ncron-error: crontab: Invalid argument\n$/');
});

it('reports the cron line and a fresh heartbeat without printing the crontab', function () {
    dispatcherRepos($this->fx);
    file_put_contents("{$this->fx['root']}/crontab", implode("\n", [
        'MAILTO="SENTINEL_CRONTAB_7f3a"',
        dispatcherCronLine($this->fx).' # oficina:bases-sap',
    ])."\n");
    mkdir("{$this->fx['app']}/storage/app", 0777, true);
    file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", (time() - 30)."\n");

    $process = dispatcherRun($this->fx, 'estado-cron');

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toMatch('/^cron: ok\nlatido: (29|3[0-9])\n$/')
        ->and($process->getOutput().$process->getErrorOutput())->not->toContain('SENTINEL_CRONTAB_7f3a')
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('passes estado-cron on a fresh heartbeat even without the marked line', function (?string $crontab, string $expected) {
    dispatcherRepos($this->fx);

    if ($crontab !== null) {
        file_put_contents("{$this->fx['root']}/crontab", $crontab);
    }

    mkdir("{$this->fx['app']}/storage/app", 0777, true);
    file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", (time() - 10)."\n");

    $process = dispatcherRun($this->fx, 'estado-cron');

    // The heartbeat is written by schedule:run, so it alone proves cron runs it. The
    // lines stay as they are, so the workflow can still warn about the missing line.
    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toMatch($expected);
})->with([
    'no crontab' => [null, '/^cron: falta\nlatido: 1[01]\n$/'],
    'only the unmarked line' => ["* * * * * cd /home/fixture/bases-sap && php artisan schedule:run\n", '/^cron: falta\nlatido: 1[01]\n$/'],
]);

it('fails estado-cron until the scheduler is proven', function (?string $crontab, ?int $age, string $expected) {
    dispatcherRepos($this->fx);
    $marked = dispatcherCronLine($this->fx).' # oficina:bases-sap';

    if ($crontab !== null) {
        file_put_contents("{$this->fx['root']}/crontab", str_replace('{marked}', $marked, $crontab));
    }

    if ($age !== null) {
        mkdir("{$this->fx['app']}/storage/app", 0777, true);
        file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", (time() - $age)."\n");
    }

    $process = dispatcherRun($this->fx, 'estado-cron');

    // The clock may tick once between writing the heartbeat and reading it.
    expect($process->getExitCode())->toBe(66)
        ->and($process->getOutput())->toMatch($expected);
})->with([
    'no crontab and no heartbeat' => [null, null, '/^cron: falta\nlatido: sin latido\n$/'],
    'only the unmarked line and a stale heartbeat' => ["* * * * * cd /home/fixture/bases-sap && php artisan schedule:run\n", 300, '/^cron: falta\nlatido: 30[01]\n$/'],
    'another office marked line and a stale heartbeat' => ["{marked}x\n", 300, '/^cron: falta\nlatido: 30[01]\n$/'],
    'stale heartbeat' => ["{marked}\n", 600, '/^cron: ok\nlatido: 60[01]\n$/'],
    'heartbeat at the limit' => ["{marked}\n", 120, '/^cron: ok\nlatido: 12[01]\n$/'],
    'no heartbeat' => ["{marked}\n", null, '/^cron: ok\nlatido: sin latido\n$/'],
]);

it('adds the reason to estado-cron when crontab -l fails, never the crontab', function () {
    dispatcherRepos($this->fx);
    file_put_contents("{$this->fx['root']}/crontab", implode("\n", [
        'MAILTO="SENTINEL_CRONTAB_7f3a"',
        dispatcherCronLine($this->fx).' # oficina:bases-sap',
    ])."\n");
    mkdir("{$this->fx['app']}/storage/app", 0777, true);
    file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", (time() - 10)."\n");

    $process = dispatcherRun($this->fx, 'estado-cron', ['FAKE_CRONTAB_LIST_ERROR' => "permission denied\e[0m".str_repeat('y', 300)]);
    $reason = substr('crontab: permission denied[0m'.str_repeat('y', 300), 0, 200);

    // The heartbeat is fresh, so the scheduler is proven even though the crontab is unreadable.
    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toMatch('/^cron: falta\nlatido: 1[01]\ncron-error: '.preg_quote($reason, '/').'\n$/')
        ->and($process->getOutput().$process->getErrorOutput())->not->toContain('SENTINEL_CRONTAB_7f3a')
        ->and($process->getOutput().$process->getErrorOutput())->not->toContain('SECOND_LINE_5e2a');
});

it('fails estado-cron when the crontab is unreadable and the heartbeat is stale or missing', function (?int $age, string $latido) {
    dispatcherRepos($this->fx);
    file_put_contents("{$this->fx['root']}/crontab", dispatcherCronLine($this->fx)." # oficina:bases-sap\n");

    if ($age !== null) {
        mkdir("{$this->fx['app']}/storage/app", 0777, true);
        file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", (time() - $age)."\n");
    }

    $process = dispatcherRun($this->fx, 'estado-cron', ['FAKE_CRONTAB_LIST_ERROR' => 'Invalid argument']);

    expect($process->getExitCode())->toBe(66)
        ->and($process->getOutput())->toMatch('/^cron: falta\nlatido: '.$latido.'\ncron-error: crontab: Invalid argument\n$/');
})->with([
    'stale heartbeat' => [600, '60[01]'],
    'no heartbeat' => [null, 'sin latido'],
]);

it('finds crontab for estado-cron in the fixed paths when PATH has none', function () {
    dispatcherRepos($this->fx);
    file_put_contents("{$this->fx['root']}/crontab", dispatcherCronLine($this->fx)." # oficina:bases-sap\n");

    $process = dispatcherRun($this->fx, 'estado-cron', [
        'CRONTAB_BIN' => false,
        'CRONTAB_NAME' => 'crontab-not-on-path-4b2e',
        'CRONTAB_FALLBACKS' => "{$this->fx['root']}/missing/crontab {$this->fx['root']}/crontab-stub",
    ]);

    expect($process->getExitCode())->toBe(66)
        ->and($process->getOutput())->toBe("cron: ok\nlatido: sin latido\n");
});

it('says in estado-cron that no crontab was found', function () {
    dispatcherRepos($this->fx);
    file_put_contents("{$this->fx['root']}/crontab", dispatcherCronLine($this->fx)." # oficina:bases-sap\n");

    $process = dispatcherRun($this->fx, 'estado-cron', [
        'CRONTAB_BIN' => false,
        'CRONTAB_NAME' => 'crontab-not-on-path-4b2e',
        'CRONTAB_FALLBACKS' => "{$this->fx['root']}/missing/crontab",
    ]);

    expect($process->getExitCode())->toBe(66)
        ->and($process->getOutput())->toMatch('/^cron: falta\nlatido: sin latido\ncron-error: no se encontró crontab \(PATH=[^\n]*\)\n$/');
});

it('reads no heartbeat from a file that is not a timestamp', function () {
    dispatcherRepos($this->fx);
    file_put_contents("{$this->fx['root']}/crontab", dispatcherCronLine($this->fx)." # oficina:bases-sap\n");
    mkdir("{$this->fx['app']}/storage/app", 0777, true);
    file_put_contents("{$this->fx['app']}/storage/app/scheduler-heartbeat", "garbage\n");

    $process = dispatcherRun($this->fx, 'estado-cron');

    expect($process->getExitCode())->toBe(66)
        ->and($process->getOutput())->toBe("cron: ok\nlatido: sin latido\n");
});

it('runs the deploy again when HEAD is on the commit but its deploy never finished', function () {
    // deploy.sh moves HEAD before composer and migrate, and records the commit only at the end.
    dispatcherRepos($this->fx);
    $head = dispatcherHead($this->fx);
    mkdir("{$this->fx['app']}/storage/app/deploy", 0777, true);
    // The robot's file alone is not a finished deploy any more.
    file_put_contents("{$this->fx['app']}/storage/app/deploy/commit", "{$head}\n");

    $process = dispatcherRun($this->fx, "desplegar {$head}");

    expect($process->getExitCode())->toBe(0)
        ->and($process->getOutput())->not->toContain('already deployed')
        ->and($process->getOutput())->toContain("deployed: {$head}")
        ->and(dispatcherLog($this->fx))->toContain("deploy {$head}")
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($head);
});

it('confirms a finished deploy so the robot can follow it', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "good\n"]);

    $process = dispatcherRun($this->fx, "confirmar {$release}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toBe("confirmed: {$release}\n")
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($release)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($release)
        ->and(dispatcherMarker($this->fx, 'previous'))->toBe($previous)
        ->and(is_file("{$this->fx['app']}/storage/app/deploy/commit.tmp"))->toBeFalse()
        ->and(dispatcherLog($this->fx))->toBe('')
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('refuses to confirm anything but the finished deploy on HEAD', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "good\n"]);

    // Another commit, then the running one with its deploy unfinished.
    foreach ([$previous, str_repeat('0', 40)] as $sha) {
        $process = dispatcherRun($this->fx, "confirmar {$sha}");

        expect($process->getExitCode())->toBe(65)
            ->and($process->getErrorOutput())->toContain('not a finished deploy');
    }

    file_put_contents("{$this->fx['app']}/storage/app/deploy/deployed", "{$previous}\n");
    $process = dispatcherRun($this->fx, "confirmar {$release}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('not a finished deploy')
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($previous)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to confirm while a deploy holds the lock', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "good\n"]);
    mkdir("{$this->fx['app']}/storage/despachar.lock");

    $process = dispatcherRun($this->fx, "confirmar {$release}");

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('already running')
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($previous)
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeTrue();
});

it('refuses a commit that is not on origin/main', function () {
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $branch = dispatcherPush($this->fx['root'], ['README.md' => "branch\n"], 'feature');
    // The object exists in the app clone, so only the main check stops it.
    dispatcherGit($this->fx['root'], $this->fx['app'], 'fetch', '--quiet', 'origin', 'feature');

    foreach ([$branch, str_repeat('0', 40)] as $sha) {
        $process = dispatcherRun($this->fx, "desplegar {$sha}");

        expect($process->getExitCode())->toBe(65)
            ->and($process->getErrorOutput())->toContain('not on origin/main');
    }

    expect(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe('')
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('refuses a commit that is not a fast-forward of HEAD', function () {
    dispatcherRepos($this->fx);
    $older = dispatcherPush($this->fx['root'], ['README.md' => "older\n"]);
    $newer = dispatcherPush($this->fx['root'], ['README.md' => "newer\n"]);
    dispatcherGit($this->fx['root'], $this->fx['app'], 'pull', '--quiet', '--ff-only');

    $process = dispatcherRun($this->fx, "desplegar {$older}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('not a fast-forward')
        ->and(dispatcherHead($this->fx))->toBe($newer)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to deploy while another deploy holds the lock', function () {
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    mkdir("{$this->fx['app']}/storage/despachar.lock");

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('already running')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe('')
        // The refused run must not release a lock it does not own.
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeTrue();
});

it('takes over a lock whose owner is no longer running, however young', function () {
    // With a forced-command key nobody can open a shell to remove a stale lock by hand.
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    $lock = dispatcherLock($this->fx, dispatcherDeadPid($this->fx['bash']));

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getErrorOutput())->toContain('stale lock')
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(is_dir($lock))->toBeFalse();
});

it('never takes over a lock whose owner is still running and whose pid file is under 2 hours old', function (int $pidAge) {
    // A long deploy must never lose its lock to a second run. The folder's own age does not count.
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    [$this->sleeper, $pid] = dispatcherSleeper($this->fx['bash']);
    $lock = dispatcherLock($this->fx, $pid);
    touch("{$lock}/pid", time() - $pidAge);
    touch($lock, time() - 3 * 60 * 60);

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('already running')
        ->and($process->getErrorOutput())->not->toContain('stale lock')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe('')
        ->and(file_get_contents("{$lock}/pid"))->toBe("{$pid}\n");
})->with([
    'fresh pid file' => [0],
    'pid file one hour old' => [60 * 60],
]);

it('takes over a lock whose pid file is over 2 hours old even if that pid answers', function () {
    // lsphp workers and cron jobs of the account can reuse a dead owner's pid for hours.
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    [$this->sleeper, $pid] = dispatcherSleeper($this->fx['bash']);
    $lock = dispatcherLock($this->fx, $pid);
    touch("{$lock}/pid", time() - 3 * 60 * 60);

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getErrorOutput())->toContain('stale lock (its pid file is older than 120 minutes)')
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(is_dir($lock))->toBeFalse();
});

it('takes over a lock with no owner recorded only after 30 minutes', function (int $age, int $exit) {
    // The code before the pid file left empty lock folders, and so does a run killed between
    // its mkdir and writing its pid.
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    $lock = dispatcherLock($this->fx, null, $age);

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe($exit, $process->getErrorOutput())
        ->and(is_dir($lock))->toBe($exit === 75);

    if ($exit === 0) {
        expect($process->getErrorOutput())->toContain('stale lock')
            ->and(dispatcherHead($this->fx))->toBe($sha);
    }
})->with([
    'younger than 30 minutes' => [29 * 60, 75],
    'older than 30 minutes' => [31 * 60, 0],
]);

it('refuses while another run is taking over a stale lock', function () {
    // Two runs that both find a dead owner: only the one that creates the takeover mark goes on.
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    $dead = dispatcherDeadPid($this->fx['bash']);
    $lock = dispatcherLock($this->fx, $dead);
    mkdir("{$lock}/takeover");

    $process = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($process->getExitCode())->toBe(75)
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(file_get_contents("{$lock}/pid"))->toBe("{$dead}\n")
        ->and(is_dir("{$lock}/takeover"))->toBeTrue();
});

it('removes a takeover mark left by a killed run, so the next run takes the lock', function () {
    // Nobody can remove it through the restricted key: without this, every run would get 75.
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    $lock = dispatcherLock($this->fx, dispatcherDeadPid($this->fx['bash']));
    mkdir("{$lock}/takeover");
    touch("{$lock}/takeover", time() - 6 * 60);

    $first = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($first->getExitCode())->toBe(75)
        ->and($first->getErrorOutput())->toContain('removing a stale takeover mark')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(is_dir("{$lock}/takeover"))->toBeFalse();

    $second = dispatcherRun($this->fx, "desplegar {$sha}");

    expect($second->getExitCode())->toBe(0, $second->getErrorOutput())
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(is_dir($lock))->toBeFalse();
});

it('holds the lock under its own pid while it deploys', function () {
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    // The deploy script is a child of the dispatcher: $PPID is the dispatcher's pid.
    $deploy = dispatcherDeployWith($this->fx, 'printf "%s %s\n" "$(cat storage/despachar.lock/pid)" "$PPID" > "$STUB_LOG.lock"');

    $process = dispatcherRun($this->fx, "desplegar {$sha}", ['DEPLOY_SCRIPT' => $deploy]);
    [$recorded, $dispatcher] = explode(' ', trim((string) @file_get_contents("{$this->fx['log']}.lock"))) + ['', ''];

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($recorded)->toMatch('/^[1-9][0-9]*$/')
        ->and($recorded)->toBe($dispatcher)
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('leaves the lock alone at the end when it no longer owns it', function () {
    // Its pid file says another run holds it now: removing it would free that run's lock.
    dispatcherRepos($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);
    [$this->sleeper, $pid] = dispatcherSleeper($this->fx['bash']);
    $deploy = dispatcherDeployWith($this->fx, "printf '%s\\n' {$pid} > storage/despachar.lock/pid");

    $process = dispatcherRun($this->fx, "desplegar {$sha}", ['DEPLOY_SCRIPT' => $deploy]);

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and(file_get_contents("{$this->fx['app']}/storage/despachar.lock/pid"))->toBe("{$pid}\n");
});

it('refuses to deploy when puede-desplegar says no', function () {
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", ['STUB_PHP_EXIT' => '1']);

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('puede-desplegar')
        ->and($process->getOutput())->not->toContain('previous:')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe("artisan sap:puede-desplegar --no-ansi\n")
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('fails when HEAD does not land on the commit after the deploy', function () {
    dispatcherRepos($this->fx);
    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", ['DEPLOY_SCRIPT' => $this->fx['noop']]);

    expect($process->getExitCode())->toBe(70)
        ->and($process->getOutput())->not->toContain('deployed:')
        ->and($process->getErrorOutput())->toContain("expected {$sha}")
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('reports HEAD, maintenance mode and today\'s errors without reading .env or printing messages', function () {
    dispatcherRepos($this->fx);
    $today = dispatcherToday($this->fx);
    $app = $this->fx['app'];

    file_put_contents("{$app}/.env", "APP_KEY=SENTINEL_ENV_VALUE_7f3a\nDB_PASSWORD=SENTINEL_ENV_VALUE_7f3a\n");
    touch("{$app}/storage/framework/down");

    $errors = [];
    foreach (range(1, 6) as $i) {
        $errors[] = "[{$today} 10:0{$i}:00] production.ERROR: secret customer {$i}";
    }
    // Laravel writes the exception class JSON-escaped in the context.
    $errors[] = "[{$today} 11:00:00] production.ERROR: secret customer 7 {\"exception\":\"[object] "
        .'(Illuminate\\\\Database\\\\QueryException(code: 42S02): SQLSTATE secret customer 7 at /home/app/x.php:12)';

    file_put_contents("{$app}/storage/logs/laravel.log", implode("\n", [
        '[2000-01-01 10:00:00] production.ERROR: an old failure',
        "[{$today} 09:00:00] production.WARNING: not an error",
        ...$errors,
        '[stacktrace]',
        '#0 /home/app/vendor/stack/trace.php(12): a stack trace line',
    ])."\n");

    $process = dispatcherRun($this->fx, 'estado');
    $output = $process->getOutput();
    $lines = explode("\n", rtrim($output, "\n"));

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($output)->toContain('head: '.dispatcherHead($this->fx))
        ->and($output)->toContain('maintenance: on')
        ->and($output)->toContain('errors today: 7')
        // Only the timestamp, the level and the exception class: messages can carry SAP data.
        ->and($output)->not->toContain('secret customer')
        ->and($output)->not->toContain('SQLSTATE')
        ->and($output)->not->toContain("[{$today} 10:02:00]")
        ->and($output)->toContain("[{$today} 10:03:00] production.ERROR (sin clase)\n")
        ->and($output)->toContain("[{$today} 11:00:00] production.ERROR Illuminate\\Database\\QueryException\n")
        ->and($output)->not->toContain('old failure')
        ->and($output)->not->toContain('not an error')
        ->and($output)->not->toContain('stack trace')
        ->and($output.$process->getErrorOutput())->not->toContain('SENTINEL_ENV_VALUE_7f3a')
        ->and(count(array_filter($lines, fn (string $line) => str_contains($line, '.ERROR'))))->toBe(5)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('reports maintenance off and no errors on a quiet day', function () {
    dispatcherRepos($this->fx);
    $process = dispatcherRun($this->fx, 'estado');

    expect($process->getExitCode())->toBe(0)
        ->and($process->getOutput())->toContain('maintenance: off')
        ->and($process->getOutput())->toContain('errors today: 0');
});

it('counts only the errors at or after the start moment', function () {
    dispatcherRepos($this->fx);
    $today = dispatcherToday($this->fx);
    $since = str_replace('-', '', $today).'100000';
    $app = $this->fx['app'];

    // The daily channel's files from the start day on and the single channel's file are read.
    file_put_contents("{$app}/storage/logs/laravel-{$today}.log", implode("\n", [
        "[{$today} 09:59:59] production.ERROR: before the deploy",
        "[{$today} 10:00:00] production.ERROR: at the start",
    ])."\n");
    file_put_contents("{$app}/storage/logs/laravel-2000-01-01.log", "[2000-01-01 10:00:00] production.ERROR: old file\n");
    file_put_contents("{$app}/storage/logs/laravel.log", implode("\n", [
        "[{$today} 10:30:00] production.ERROR: after the start",
        "[{$today} 10:31:00] production.WARNING: not an error",
    ])."\n");

    $process = dispatcherRun($this->fx, "estado {$since}");
    $output = $process->getOutput();

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($output)->toContain("errors since {$since}: 2\n")
        ->and($output)->toContain("[{$today} 10:00:00] production.ERROR (sin clase)")
        ->and($output)->toContain("[{$today} 10:30:00] production.ERROR (sin clase)")
        ->and($output)->not->toContain('09:59:59')
        ->and($output)->not->toContain('2000-01-01')
        ->and($output)->not->toContain('the start');
});

it('reverts to the previous release when it added no migrations', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "broken\n"]);
    // Even a release someone already confirmed: the robot must end up on the reverted commit.
    file_put_contents("{$this->fx['app']}/storage/app/deploy/commit", "{$release}\n");

    $process = dispatcherRun($this->fx, "revertir {$previous}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toContain("reverted: {$previous}\n")
        ->and(dispatcherHead($this->fx))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($previous)
        ->and(dispatcherLog($this->fx))->toBe("revert {$previous}\n")
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('refuses to revert to anything but the recorded previous release', function () {
    dispatcherRepos($this->fx);
    $first = dispatcherHead($this->fx);
    dispatcherRelease($this->fx, ['README.md' => "second\n"]);
    [, $release] = dispatcherRelease($this->fx, ['README.md' => "third\n"]);

    foreach ([$first, $release, str_repeat('0', 40)] as $sha) {
        $process = dispatcherRun($this->fx, "revertir {$sha}");

        expect($process->getExitCode())->toBe(65)
            ->and($process->getErrorOutput())->toContain('not the previous release');
    }

    expect(dispatcherHead($this->fx))->toBe($release)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to revert when there is no recorded previous release', function () {
    dispatcherRepos($this->fx);
    $head = dispatcherHead($this->fx);

    $process = dispatcherRun($this->fx, "revertir {$head}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('not the previous release')
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to revert when the running release never finished its deploy', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "half\n"]);
    file_put_contents("{$this->fx['app']}/storage/app/deploy/deployed", "{$previous}\n");
    // The robot's file alone does not make it a finished deploy.
    file_put_contents("{$this->fx['app']}/storage/app/deploy/commit", "{$release}\n");

    $process = dispatcherRun($this->fx, "revertir {$previous}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('revert by hand')
        ->and(dispatcherHead($this->fx))->toBe($release)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to revert a release that added migrations', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, [
        'app/Modules/Sap/database/migrations/2026_11_02_000009_create_items_table.php' => "<?php\n",
    ]);

    $process = dispatcherRun($this->fx, "revertir {$previous}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('migrations in the release: revert by hand')
        ->and(dispatcherHead($this->fx))->toBe($release)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('refuses to revert a release that renamed a migration to a new timestamp', function () {
    // Git's rename detection would hide it from an "added" filter, but Laravel runs it as new.
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, [
        'database/migrations/0001_01_01_000000_create_users_table.php' => null,
        'database/migrations/2026_12_01_000001_create_users_table.php' => "<?php\n",
    ]);

    $process = dispatcherRun($this->fx, "revertir {$previous}");

    expect($process->getExitCode())->toBe(65)
        ->and($process->getErrorOutput())->toContain('migrations in the release: revert by hand')
        ->and(dispatcherHead($this->fx))->toBe($release)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('reverts a release that only edited or deleted a migration', function (array $files) {
    // A migration that already ran is not run again, so the schema is what it was: the
    // workflow's automatic revert (previsualizar counted 0 added) must go through.
    dispatcherRepos($this->fx);
    [$previous] = dispatcherRelease($this->fx, $files);

    $process = dispatcherRun($this->fx, "revertir {$previous}");

    expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
        ->and($process->getOutput())->toContain("reverted: {$previous}\n")
        ->and(dispatcherHead($this->fx))->toBe($previous)
        ->and(dispatcherLog($this->fx))->toBe("revert {$previous}\n");
})->with([
    'edited' => [['database/migrations/0001_01_01_000000_create_users_table.php' => "<?php // changed\n"]],
    'deleted' => [['database/migrations/0001_01_01_000000_create_users_table.php' => null]],
]);

it('refuses to revert while a deploy holds the lock', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "broken\n"]);
    mkdir("{$this->fx['app']}/storage/despachar.lock");

    $process = dispatcherRun($this->fx, "revertir {$previous}");

    expect($process->getExitCode())->toBe(75)
        ->and($process->getErrorOutput())->toContain('already running')
        ->and(dispatcherHead($this->fx))->toBe($release)
        ->and(dispatcherLog($this->fx))->toBe('')
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeTrue();
});

it('fails when HEAD does not land on the commit after the revert', function () {
    dispatcherRepos($this->fx);
    [$previous, $release] = dispatcherRelease($this->fx, ['README.md' => "broken\n"]);

    $process = dispatcherRun($this->fx, "revertir {$previous}", ['DEPLOY_SCRIPT' => $this->fx['noop']]);

    expect($process->getExitCode())->toBe(70)
        ->and($process->getOutput())->not->toContain('reverted:')
        ->and($process->getErrorOutput())->toContain("expected {$previous}")
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($release)
        ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
});

it('records the previous release in deploy.sh, confirms it apart and reverts to it', function () {
    // The real deploy/deploy.sh, with composer and artisan stubbed.
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    dispatcherDeployScripts($this->fx);
    $env = ['DEPLOY_SCRIPT' => 'deploy/deploy.sh', 'COMPOSER_BIN' => $this->fx['php']];

    $previous = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $deploy = dispatcherRun($this->fx, "desplegar {$sha}", $env);

    expect($deploy->getExitCode())->toBe(0, $deploy->getOutput().$deploy->getErrorOutput())
        ->and(dispatcherMarker($this->fx, 'previous'))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBeNull();

    // A retry after a deploy that died halfway keeps the real previous release.
    unlink("{$app}/storage/app/deploy/deployed");
    $retry = dispatcherRun($this->fx, "desplegar {$sha}", $env);

    expect($retry->getExitCode())->toBe(0, $retry->getOutput().$retry->getErrorOutput())
        ->and(dispatcherMarker($this->fx, 'previous'))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBeNull();

    $confirm = dispatcherRun($this->fx, "confirmar {$sha}", $env);

    expect($confirm->getExitCode())->toBe(0, $confirm->getErrorOutput())
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($sha);

    $revert = dispatcherRun($this->fx, "revertir {$previous}", $env);

    expect($revert->getExitCode())->toBe(0, $revert->getOutput().$revert->getErrorOutput())
        ->and($revert->getOutput())->toContain("reverted: {$previous}")
        ->and(dispatcherHead($this->fx))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($previous)
        // A revert leaves no previous release, so a second revertir cannot roll forward.
        ->and(dispatcherMarker($this->fx, 'previous'))->toBeNull()
        ->and(dispatcherLog($this->fx))->toContain('artisan migrate --force');

    $again = dispatcherRun($this->fx, "revertir {$sha}", $env);

    expect($again->getExitCode())->toBe(65)
        ->and($again->getErrorOutput())->toContain('not the previous release')
        ->and(dispatcherHead($this->fx))->toBe($previous);
});

it('writes both release files on a manual deploy.sh run', function () {
    // `cd ~/bases-sap && bash deploy/deploy.sh`, by hand: the robot follows it right away.
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    dispatcherDeployScripts($this->fx);
    $previous = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "manual\n"]);

    $process = new Process([$this->fx['bash'], 'deploy/deploy.sh'], $app, [
        ...dispatcherGitEnv($this->fx['root']),
        'PHP' => $this->fx['php'],
        'COMPOSER_BIN' => $this->fx['php'],
        'STUB_LOG' => $this->fx['log'],
    ]);
    $process->setTimeout(60);
    $process->run();

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'previous'))->toBe($previous)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'commit'))->toBe($sha);
});

it('refuses an unknown DEPLOY_CONFIRM in deploy.sh before touching anything', function () {
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    dispatcherDeployScripts($this->fx);
    $before = dispatcherHead($this->fx);
    dispatcherPush($this->fx['root'], ['README.md' => "manual\n"]);

    $process = new Process([$this->fx['bash'], 'deploy/deploy.sh'], $app, [
        ...dispatcherGitEnv($this->fx['root']),
        'PHP' => $this->fx['php'],
        'COMPOSER_BIN' => $this->fx['php'],
        'STUB_LOG' => $this->fx['log'],
        'DEPLOY_CONFIRM' => 'soon',
    ]);
    $process->setTimeout(60);
    $process->run();

    expect($process->getExitCode())->toBe(64)
        ->and($process->getErrorOutput())->toContain('DEPLOY_CONFIRM')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(dispatcherLog($this->fx))->toBe('');
});

it('applies env-cambios in deploy.sh before migrate, and a revert restores the previous .env', function () {
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    // Only deploy.sh sits here: the applier arrives with the release, like on the server.
    dispatcherDeployScripts($this->fx, ['deploy.sh']);
    $tmp = "{$this->fx['root']}/tmp";
    mkdir($tmp);
    $env = ['DEPLOY_SCRIPT' => 'deploy/deploy.sh', 'COMPOSER_BIN' => $this->fx['php'], 'TMPDIR' => $tmp];
    $dotenv = "APP_NAME=Demo\nLOG_LEVEL=debug\nFAKE_SECRET=not-a-secret\n";
    file_put_contents("{$app}/.env", $dotenv);

    $previous = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], [
        'deploy/aplicar-env.sh' => (string) file_get_contents(base_path('deploy/aplicar-env.sh')),
        'deploy/env-permitidas' => "APP_NAME\nLOG_LEVEL\n",
        'deploy/env-cambios' => "LOG_LEVEL=warning\n",
    ]);

    $deploy = dispatcherRun($this->fx, "desplegar {$sha}", $env);
    $output = $deploy->getOutput();

    expect($deploy->getExitCode())->toBe(0, $output.$deploy->getErrorOutput())
        ->and(file_get_contents("{$app}/.env"))->toBe("APP_NAME=Demo\nLOG_LEVEL=warning\nFAKE_SECRET=not-a-secret\n")
        ->and(file_get_contents("{$app}/storage/app/deploy/env.previous"))->toBe($dotenv)
        ->and($output)->toContain('LOG_LEVEL: cambia')
        ->and($output.$deploy->getErrorOutput())->not->toContain('warning')
        ->and($output.$deploy->getErrorOutput())->not->toContain('not-a-secret')
        // After composer install, before migrate and optimize.
        ->and(strpos($output, 'Installing PHP dependencies'))->toBeLessThan(strpos($output, 'LOG_LEVEL: cambia'))
        ->and(strpos($output, 'LOG_LEVEL: cambia'))->toBeLessThan(strpos($output, 'Running database migrations'))
        // The check before HEAD moved ran the release's applier from a temp file, now gone.
        ->and($output)->toContain('Checking deploy/env-cambios')
        ->and(strpos($output, 'Checking deploy/env-cambios'))->toBeLessThan(strpos($output, 'Fast-forwarding'))
        ->and(array_values(array_diff(scandir($tmp) ?: [], ['.', '..'])))->toBe([]);

    $revert = dispatcherRun($this->fx, "revertir {$previous}", $env);

    expect($revert->getExitCode())->toBe(0, $revert->getOutput().$revert->getErrorOutput())
        ->and(dispatcherHead($this->fx))->toBe($previous)
        ->and(file_get_contents("{$app}/.env"))->toBe($dotenv)
        ->and(is_file("{$app}/storage/app/deploy/env.previous"))->toBeFalse();
});

it('drops a stale env.previous when a new release changes nothing in .env', function () {
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    dispatcherDeployScripts($this->fx);
    $env = ['DEPLOY_SCRIPT' => 'deploy/deploy.sh', 'COMPOSER_BIN' => $this->fx['php']];
    file_put_contents("{$app}/.env", "APP_NAME=Demo\n");
    @mkdir("{$app}/storage/app/deploy", 0777, true);
    file_put_contents("{$app}/storage/app/deploy/env.previous", "APP_NAME=Older\n");
    $previous = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "no env change\n"]);

    $deploy = dispatcherRun($this->fx, "desplegar {$sha}", $env);

    expect($deploy->getExitCode())->toBe(0, $deploy->getOutput().$deploy->getErrorOutput())
        ->and(is_file("{$app}/storage/app/deploy/env.previous"))->toBeFalse();

    // So reverting this release leaves .env alone instead of bringing back an older one.
    $revert = dispatcherRun($this->fx, "revertir {$previous}", $env);

    expect($revert->getExitCode())->toBe(0, $revert->getOutput().$revert->getErrorOutput())
        ->and(file_get_contents("{$app}/.env"))->toBe("APP_NAME=Demo\n");
});

it('refuses an invalid env-cambios in deploy.sh before HEAD moves', function (string $applier) {
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    $tmp = "{$this->fx['root']}/tmp";
    mkdir($tmp);
    $dotenv = "APP_NAME=Demo\nLOG_LEVEL=debug\n";
    file_put_contents("{$app}/.env", $dotenv);
    $files = [
        'deploy/env-permitidas' => "APP_NAME\nLOG_LEVEL\n",
        'deploy/env-cambios' => "LOG_LEVEL=warning\nAPP_DEBUG=true\n",
    ];

    if ($applier === 'target') {
        // HEAD's applier lets anything through: the target's own applier must decide.
        dispatcherDeployScripts($this->fx, ['deploy.sh']);
        dispatcherPush($this->fx['root'], ['deploy/aplicar-env.sh' => "exit 0\n"]);
        dispatcherGit($this->fx['root'], $app, 'pull', '--quiet', '--ff-only');
        $files['deploy/aplicar-env.sh'] = (string) file_get_contents(base_path('deploy/aplicar-env.sh'));
    } else {
        // The target ships no applier: the one on the server checks it.
        dispatcherDeployScripts($this->fx);
    }

    $before = dispatcherHead($this->fx);
    $sha = dispatcherPush($this->fx['root'], $files);

    $process = dispatcherRun($this->fx, "desplegar {$sha}", [
        'DEPLOY_SCRIPT' => 'deploy/deploy.sh',
        'COMPOSER_BIN' => $this->fx['php'],
        'TMPDIR' => $tmp,
    ]);
    $output = $process->getOutput().$process->getErrorOutput();

    expect($process->getExitCode())->toBe(65, $output)
        ->and($process->getErrorOutput())->toContain('env-cambios line 2 (APP_DEBUG): not in deploy/env-permitidas')
        ->and($process->getErrorOutput())->toContain("deploy/env-cambios of {$sha} refused")
        ->and($output)->not->toContain('Fast-forwarding')
        ->and($output)->not->toContain('warning')
        ->and(dispatcherHead($this->fx))->toBe($before)
        ->and(file_get_contents("{$app}/.env"))->toBe($dotenv)
        ->and(dispatcherMarker($this->fx, 'previous'))->toBeNull()
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBeNull()
        ->and(dispatcherMarker($this->fx, 'env.previous'))->toBeNull()
        ->and(dispatcherLog($this->fx))->not->toContain('install')
        ->and(dispatcherLog($this->fx))->not->toContain('migrate')
        // The target's applier runs from a temp file that is removed on exit.
        ->and(array_values(array_diff(scandir($tmp) ?: [], ['.', '..'])))->toBe([])
        ->and(is_dir("{$app}/storage/despachar.lock"))->toBeFalse();
})->with([
    'with the target\'s own applier' => ['target'],
    'with the applier on HEAD' => ['head'],
]);

it('restores the previous .env in a revert before composer install', function () {
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    dispatcherDeployScripts($this->fx);
    [$previous] = dispatcherRelease($this->fx, ['README.md' => "broken\n"]);
    $old = "APP_NAME=Demo\nLOG_LEVEL=debug\n";
    file_put_contents("{$app}/.env", "APP_NAME=Demo\nLOG_LEVEL=warning\n");
    file_put_contents("{$app}/storage/app/deploy/env.previous", $old);

    // composer install fails halfway through the revert: the old code must keep its old .env.
    $process = dispatcherRun($this->fx, "revertir {$previous}", [
        'DEPLOY_SCRIPT' => 'deploy/deploy.sh',
        'COMPOSER_BIN' => $this->fx['php'],
        'STUB_PHP_EXIT' => '1',
    ]);

    expect($process->getExitCode())->not->toBe(0)
        ->and(dispatcherHead($this->fx))->toBe($previous)
        ->and(file_get_contents("{$app}/.env"))->toBe($old)
        ->and(is_file("{$app}/storage/app/deploy/env.previous"))->toBeFalse()
        ->and(dispatcherLog($this->fx))->toContain('install')
        ->and(dispatcherLog($this->fx))->not->toContain('migrate');
});

it('finishes the deploy and brings the site back up when the client goes away', function (string $redirect) {
    // sshd hands deploy.sh the client's pipe: a dropped connection must not stop it halfway or
    // leave the site in maintenance mode.
    dispatcherRepos($this->fx);
    $app = $this->fx['app'];
    dispatcherDeployScripts($this->fx);
    // With vendor/ the deploy enters maintenance mode.
    mkdir("{$app}/vendor");
    file_put_contents("{$app}/vendor/autoload.php", "<?php\n");
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $script = [
        // The reader stops right after `artisan down`, like a client that went away.
        'reader gone after artisan down' => 'bash deploy/deploy.sh | sed -n "/artisan down/q"; echo "deploy exit: ${PIPESTATUS[0]}" >&2',
        'stdout closed' => 'bash deploy/deploy.sh >&-; echo "deploy exit: $?" >&2',
    ][$redirect];

    $process = new Process([$this->fx['bash'], '-c', $script], $app, [
        ...dispatcherGitEnv($this->fx['root']),
        'PHP' => $this->fx['php'],
        'COMPOSER_BIN' => $this->fx['php'],
        'STUB_LOG' => $this->fx['log'],
    ]);
    $process->setTimeout(60);
    $process->run();
    $calls = explode("\n", trim(dispatcherLog($this->fx)));
    $copy = (string) @file_get_contents("{$app}/storage/logs/deploy.log");

    expect($process->getErrorOutput())->toContain('deploy exit: 0')
        ->and($calls[0])->toBe('artisan down --retry=60')
        ->and($calls)->toContain('artisan migrate --force')
        ->and($calls)->toContain('artisan optimize')
        // The last thing it did: the site is up again.
        ->and(end($calls))->toBe('artisan up')
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        // A copy of the whole run, for when nobody saw it.
        ->and($copy)->toContain('=== deploy ')
        ->and($copy)->toContain('php stub: artisan down --retry=60')
        ->and($copy)->toContain('Running database migrations')
        ->and($copy)->toContain('php stub: artisan up')
        ->and($copy)->toContain('Deploy finished');
})->with([
    'reader gone after artisan down',
    'stdout closed',
]);

it('appends each run to the copy of its output', function () {
    dispatcherRepos($this->fx);
    dispatcherDeployScripts($this->fx);
    $env = ['DEPLOY_SCRIPT' => 'deploy/deploy.sh', 'COMPOSER_BIN' => $this->fx['php']];
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $deploy = dispatcherRun($this->fx, "desplegar {$sha}", $env);
    // The retry of a deploy that died halfway.
    unlink("{$this->fx['app']}/storage/app/deploy/deployed");
    $retry = dispatcherRun($this->fx, "desplegar {$sha}", $env);
    $copy = (string) file_get_contents("{$this->fx['app']}/storage/logs/deploy.log");

    expect($deploy->getExitCode())->toBe(0, $deploy->getErrorOutput())
        ->and($retry->getExitCode())->toBe(0, $retry->getErrorOutput())
        ->and(substr_count($copy, '=== deploy '))->toBe(2)
        ->and(substr_count($copy, 'Deploy finished'))->toBe(2)
        // The dispatcher's own lines stay on its stdout, for the workflow.
        ->and($deploy->getOutput())->toContain("deployed: {$sha}\n")
        ->and($copy)->not->toContain('deployed: ')
        // The copy went through named pipes, whose private folder is gone.
        ->and($deploy->getOutput())->not->toContain('no copy')
        ->and(glob("{$this->fx['app']}/storage/logs/deploy.log.pipes.*") ?: [])->toBe([]);
});

it('cuts the copy of its output to its last 2 MB once it passes 5 MB', function () {
    dispatcherRepos($this->fx);
    dispatcherDeployScripts($this->fx);
    $env = ['DEPLOY_SCRIPT' => 'deploy/deploy.sh', 'COMPOSER_BIN' => $this->fx['php']];
    $log = "{$this->fx['app']}/storage/logs/deploy.log";
    file_put_contents($log, "OLD_HEAD_7f3\n".str_repeat("old line\n", intdiv(6 * 1024 * 1024, 9))."OLD_TAIL_7f3\n");
    $sha = dispatcherPush($this->fx['root'], ['README.md' => "next\n"]);

    $deploy = dispatcherRun($this->fx, "desplegar {$sha}", $env);
    clearstatcache();
    $copy = (string) file_get_contents($log);

    expect($deploy->getExitCode())->toBe(0, $deploy->getErrorOutput())
        ->and(filesize($log))->toBeLessThan(3 * 1024 * 1024)
        ->and($copy)->not->toContain('OLD_HEAD_7f3')
        ->and($copy)->toContain('OLD_TAIL_7f3')
        ->and($copy)->toContain('Deploy finished')
        ->and(is_file("{$log}.tmp"))->toBeFalse();
});

it('deploys without a full copy of its output when the named pipes do not work', function (string $case) {
    // Deploy run 47192054169: the server's bash could not open /dev/fd for a process
    // substitution, and set -e ended the deploy before it began. The copy now goes through named
    // pipes; when they cannot be made (a mkfifo that fails) or one of them cannot be opened
    // (DEPLOY_TEST_BREAK_PIPES), the deploy goes on without that copy. CI run 47385799918: it
    // must never hang, and no tee (or bash child forked to become one) may outlive deploy.sh.
    $app = $this->fx['app'];
    [$process, $sha] = dispatcherDeployDirect($this->fx, $case);
    $calls = explode("\n", trim(dispatcherLog($this->fx)));
    $copy = (string) @file_get_contents("{$app}/storage/logs/deploy.log");

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and($process->getOutput())->toContain([
            'make' => 'Cannot make named pipes next to storage/logs/deploy.log: no copy of this output',
            'open' => 'Cannot send the output to storage/logs/deploy.log: no copy of this output',
            'err' => 'Cannot send stderr to storage/logs/deploy.log: only stdout is copied',
        ][$case])
        ->and($process->getOutput())->toContain('Deploy finished')
        ->and($process->getErrorOutput())->not->toContain('Terminated')
        // No tee, or bash child forked to become one, outlived deploy.sh.
        ->and($process->getErrorOutput())->toContain("left:\n")
        ->and($calls[0])->toBe('artisan down --retry=60')
        ->and(end($calls))->toBe('artisan up')
        ->and(dispatcherHead($this->fx))->toBe($sha)
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        // Only stderr's pipe failed: stdout is still copied.
        ->and(str_contains($copy, 'Deploy finished'))->toBe($case === 'err')
        // The pipes' private folder never stays behind.
        ->and(glob("{$app}/storage/logs/deploy.log.pipes.*") ?: [])->toBe([]);
})->with([
    'mkfifo fails' => ['make'],
    'stdout cannot open its pipe' => ['open'],
    'stderr cannot open its pipe' => ['err'],
]);

it('leaves no tee behind once a deploy that kept a copy of its output ends', function () {
    $app = $this->fx['app'];
    [$process, $sha] = dispatcherDeployDirect($this->fx, '');
    $copy = (string) @file_get_contents("{$app}/storage/logs/deploy.log");

    expect($process->getExitCode())->toBe(0, $process->getOutput().$process->getErrorOutput())
        ->and(dispatcherMarker($this->fx, 'deployed'))->toBe($sha)
        ->and($process->getOutput())->toContain('Deploy finished')
        ->and($process->getOutput())->not->toContain('no copy')
        // No tee outlived deploy.sh.
        ->and($process->getErrorOutput())->toContain("left:\n")
        ->and($copy)->toContain('Deploy finished')
        ->and(glob("{$app}/storage/logs/deploy.log.pipes.*") ?: [])->toBe([]);
});

it('starts the copy of its output before it sets the EXIT trap that brings the site back up', function () {
    // keep_output_copy clears the EXIT trap on its way out: called after `trap on_exit EXIT`,
    // a failure would leave the site in maintenance mode.
    $lines = file(base_path('deploy/deploy.sh'), FILE_IGNORE_NEW_LINES) ?: [];
    $call = array_keys(preg_grep('/^\s*keep_output_copy\s*$/', $lines) ?: []);
    $trap = array_keys(preg_grep('/^\s*trap\s+on_exit\s+EXIT\b/', $lines) ?: []);

    expect($call)->toHaveCount(1)
        ->and($trap)->toHaveCount(1)
        ->and($call[0])->toBeLessThan($trap[0]);
});

it('never redirects exec through a process substitution in the deploy scripts', function () {
    // `exec > >(…)` opens /dev/fd/N, which the server's bash could not (deploy run
    // 47192054169), and a failed `exec` redirection ends the script under set -e.
    $offending = [];

    foreach (glob(base_path('deploy/*.sh')) ?: [] as $script) {
        foreach (file($script) ?: [] as $number => $line) {
            if (preg_match('/(^|[;&|(!]|\bthen|\bdo|\bif)\s*exec\s/', $line) === 1
                && preg_match('/[<>]\(/', $line) === 1) {
                $offending[] = basename($script).':'.($number + 1).': '.trim($line);
            }
        }
    }

    expect($offending)->toBe([]);
});
