<?php

use Dotenv\Dotenv;
use Symfony\Component\Process\ExecutableFinder;
use Symfony\Component\Process\InputStream;
use Symfony\Component\Process\Process;

/*
|--------------------------------------------------------------------------
| deploy/aplicar-env.sh and deploy/set-secret.sh
|--------------------------------------------------------------------------
|
| Each test copies both scripts into a throwaway project folder with its own
| deploy/env-permitidas and an invented .env (no real value ever appears
| here). PHP is a stub that logs what it was asked to run.
|
*/

const ENV_TEST_ALLOWLIST = "# Non-secret keys\nAPP_NAME\nAPP_TIMEZONE\nLOG_LEVEL\n\nBASES_SAP_FRANJAS_BLOQUEADAS # blocked slots\n";

const ENV_TEST_DOTENV = "# Demo app\nAPP_NAME=Demo\nFAKE_SECRET=not-a-secret\nLOG_LEVEL=debug\n";

/** Git for Windows' bash on Windows (never WSL), bash from PATH elsewhere. */
function envBash(): ?string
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
 * @return array{root: string, app: string, bash: string, php: string, log: string}
 */
function envFixture(string $bash): array
{
    $root = str_replace('\\', '/', sys_get_temp_dir()).'/env-'.bin2hex(random_bytes(6));
    mkdir("{$root}/app/deploy", 0777, true);

    foreach (['aplicar-env.sh', 'set-secret.sh'] as $script) {
        if (is_file(base_path("deploy/{$script}"))) {
            copy(base_path("deploy/{$script}"), "{$root}/app/deploy/{$script}");
        }
    }

    file_put_contents("{$root}/app/deploy/env-permitidas", ENV_TEST_ALLOWLIST);

    // Also notes whether the deploy lock is held while artisan runs (set-secret.sh must hold it),
    // and the pid it holds it under next to set-secret.sh's own ($PPID: artisan is its child).
    file_put_contents("{$root}/php-stub", <<<'BASH'
        #!/usr/bin/env bash
        printf '%s\n' "$*" >> "$STUB_LOG"
        if [ -d storage/despachar.lock ]; then
            printf 'lock held\n' >> "$STUB_LOG.lock"
            printf '%s %s\n' "$(cat storage/despachar.lock/pid 2>/dev/null)" "$PPID" >> "$STUB_LOG.owner"
        fi

        BASH);
    chmod("{$root}/php-stub", 0755);

    return [
        'root' => $root,
        'app' => "{$root}/app",
        'bash' => $bash,
        'php' => "{$root}/php-stub",
        'log' => "{$root}/stub.log",
    ];
}

/**
 * @param  array{root: string, app: string, bash: string, php: string, log: string}  $fx
 * @param  list<string>  $args
 */
function envRun(array $fx, array $args, string $input = ''): Process
{
    $process = new Process([$fx['bash'], ...$args], $fx['app'], [
        'PHP' => $fx['php'],
        'STUB_LOG' => $fx['log'],
    ]);
    $process->setInput($input);
    $process->setTimeout(60);
    $process->run();

    return $process;
}

/**
 * @param  array{root: string, app: string, bash: string, php: string, log: string}  $fx
 */
function envPut(array $fx, string $path, string $contents): void
{
    if (! is_dir(dirname("{$fx['app']}/{$path}"))) {
        mkdir(dirname("{$fx['app']}/{$path}"), 0777, true);
    }

    file_put_contents("{$fx['app']}/{$path}", $contents);
}

/**
 * @param  array{root: string, app: string, bash: string, php: string, log: string}  $fx
 */
function envGet(array $fx, string $path): ?string
{
    $file = "{$fx['app']}/{$path}";

    return is_file($file) ? (string) file_get_contents($file) : null;
}

/** Unix permission bits, or null on Windows, where NTFS has none to compare. */
function envMode(string $path): ?int
{
    clearstatcache();

    return PHP_OS_FAMILY === 'Windows' ? null : fileperms($path) & 0777;
}

/**
 * Every file left in the project root: a temp file the writer forgot shows up here.
 *
 * @param  array{root: string, app: string, bash: string, php: string, log: string}  $fx
 * @return list<string>
 */
function envRootFiles(array $fx): array
{
    return array_values(array_diff(scandir($fx['app']) ?: [], ['.', '..', 'deploy', 'storage']));
}

function envRemove(string $path): void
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
            envRemove("{$path}/{$entry}");
        }
    }

    rmdir($path);
}

/**
 * A bash process that keeps running until the test stops it, and its pid as bash sees it (Git
 * for Windows' bash has pids of its own). With $alive false, the pid of one that already exited.
 *
 * @param  array{root: string, app: string, bash: string, php: string, log: string}  $fx
 * @return array{0: ?Process, 1: string}
 */
function envOwner(array $fx, bool $alive): array
{
    if (! $alive) {
        $process = new Process([$fx['bash'], '-c', 'echo $$']);

        return [null, trim($process->mustRun()->getOutput())];
    }

    $process = new Process([$fx['bash'], '-c', 'echo $$; exec sleep 600']);
    $process->setTimeout(null);
    $process->start();
    $process->waitUntil(fn (string $type, string $output): bool => str_contains($output, "\n"));

    return [$process, trim($process->getOutput())];
}

/**
 * Leaves the deploy lock the way another run would: with its owner's pid (none for a lock left
 * by the code before the pid file), <age> seconds old, its pid file <pidAge> seconds old.
 *
 * @param  array{root: string, app: string, bash: string, php: string, log: string}  $fx
 */
function envLock(array $fx, ?string $pid, int $age = 0, int $pidAge = 0): string
{
    $lock = "{$fx['app']}/storage/despachar.lock";
    mkdir($lock, 0777, true);

    if ($pid !== null) {
        file_put_contents("{$lock}/pid", "{$pid}\n");

        if ($pidAge > 0) {
            touch("{$lock}/pid", time() - $pidAge);
        }
    }

    if ($age > 0) {
        touch($lock, time() - $age);
    }

    return $lock;
}

beforeEach(function () {
    $bash = envBash();

    if ($bash === null) {
        $this->markTestSkipped('The env tests need bash.');
    }

    $this->fx = envFixture($bash);
});

afterEach(function () {
    if (isset($this->sleeper)) {
        $this->sleeper->stop(0);
    }

    if (isset($this->fx)) {
        envRemove($this->fx['root']);
    }
});

describe('aplicar-env.sh', function () {
    it('applies the allowed changes and prints only key names', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'deploy/env-cambios', "# Wanted values\nLOG_LEVEL=warning\nAPP_TIMEZONE=America/Bogota\nAPP_NAME=Demo\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);
        $output = $process->getOutput().$process->getErrorOutput();

        expect($process->getExitCode())->toBe(0, $output)
            ->and($process->getOutput())->toBe("LOG_LEVEL: cambia\nAPP_TIMEZONE: cambia\nAPP_NAME: igual\n")
            ->and(envGet($this->fx, '.env'))->toBe("# Demo app\nAPP_NAME=Demo\nFAKE_SECRET=not-a-secret\nLOG_LEVEL=warning\nAPP_TIMEZONE=America/Bogota\n");

        foreach (['warning', 'Bogota', 'Demo', 'not-a-secret', 'debug'] as $value) {
            expect($output)->not->toContain($value);
        }
    });

    it('quotes a value only when it has a space', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'deploy/env-cambios', "APP_NAME=Bases de datos SAP\nBASES_SAP_FRANJAS_BLOQUEADAS=00:00,05:00,12:30\n");

        $first = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($first->getExitCode())->toBe(0, $first->getErrorOutput())
            ->and(envGet($this->fx, '.env'))->toBe("# Demo app\nAPP_NAME=\"Bases de datos SAP\"\nFAKE_SECRET=not-a-secret\nLOG_LEVEL=debug\nBASES_SAP_FRANJAS_BLOQUEADAS=00:00,05:00,12:30\n")
            ->and(Dotenv::parse((string) envGet($this->fx, '.env')))->toMatchArray([
                'APP_NAME' => 'Bases de datos SAP',
                'BASES_SAP_FRANJAS_BLOQUEADAS' => '00:00,05:00,12:30',
            ]);
    });

    it('changes nothing on a second run', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'deploy/env-cambios', "LOG_LEVEL=warning\nAPP_NAME=Bases de datos\n");

        envRun($this->fx, ['deploy/aplicar-env.sh'])->getExitCode();
        $after = envGet($this->fx, '.env');
        $previous = envGet($this->fx, 'storage/app/deploy/env.previous');

        $second = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($second->getExitCode())->toBe(0, $second->getErrorOutput())
            ->and($second->getOutput())->toBe("LOG_LEVEL: igual\nAPP_NAME: igual\n")
            ->and(envGet($this->fx, '.env'))->toBe($after)
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBe($previous)
            ->and($previous)->toBe(ENV_TEST_DOTENV);
    });

    it('treats a quoted value equal to the wanted one as unchanged', function () {
        $dotenv = "APP_NAME='Bases de datos'\nLOG_LEVEL=\"warning\"\n";
        envPut($this->fx, '.env', $dotenv);
        envPut($this->fx, 'deploy/env-cambios', "APP_NAME=Bases de datos\nLOG_LEVEL=warning\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toBe("APP_NAME: igual\nLOG_LEVEL: igual\n")
            ->and(envGet($this->fx, '.env'))->toBe($dotenv)
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBeNull();
    });

    it('treats an unquoted value followed by a comment as unchanged', function () {
        // dotenv reads an unquoted value up to the whitespace before #.
        $dotenv = "APP_NAME=Demo # set by hand\nLOG_LEVEL=warning\t# tab before\nAPP_TIMEZONE=UTC   #no space after\n";
        envPut($this->fx, '.env', $dotenv);
        envPut($this->fx, 'deploy/env-cambios', "APP_NAME=Demo\nLOG_LEVEL=warning\nAPP_TIMEZONE=UTC\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toBe("APP_NAME: igual\nLOG_LEVEL: igual\nAPP_TIMEZONE: igual\n")
            ->and(envGet($this->fx, '.env'))->toBe($dotenv)
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBeNull();
    });

    it('still rewrites a commented line whose value differs, or that is not a plain value with a comment', function (string $line) {
        envPut($this->fx, '.env', "{$line}\n");
        envPut($this->fx, 'deploy/env-cambios', "APP_NAME=Demo\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toBe("APP_NAME: cambia\n")
            ->and(envGet($this->fx, '.env'))->toBe("APP_NAME=Demo\n")
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBe("{$line}\n");
    })->with([
        'other value' => ['APP_NAME=Other # note'],
        'hash with no space before it' => ['APP_NAME=Demo#note'],
        'quoted value with a comment' => ['APP_NAME="Demo" # note'],
    ]);

    it('keeps every other line byte for byte', function () {
        // CRLF endings, a comment with trailing spaces, blank lines, `export`, spaces around
        // the equals sign and no newline at the end of the file.
        $dotenv = "APP_NAME=Demo\r\n# keep me  \r\n\r\nexport LOG_LEVEL=debug\r\nAPP_TIMEZONE = UTC\r\nFAKE_SECRET=not-a-secret";
        envPut($this->fx, '.env', $dotenv);
        envPut($this->fx, 'deploy/env-cambios', "LOG_LEVEL=warning\r\nAPP_TIMEZONE=America/Bogota\r\nBASES_SAP_FRANJAS_BLOQUEADAS=00:00\r\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and(envGet($this->fx, '.env'))->toBe(
                "APP_NAME=Demo\r\n# keep me  \r\n\r\nexport LOG_LEVEL=warning\r\nAPP_TIMEZONE = America/Bogota\r\nFAKE_SECRET=not-a-secret\r\nBASES_SAP_FRANJAS_BLOQUEADAS=00:00\r\n"
            );
    });

    it('saves the current .env to env.previous with mode 600 before changing it', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        chmod("{$this->fx['app']}/.env", 0640);
        envPut($this->fx, 'deploy/env-cambios', "LOG_LEVEL=warning\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);
        $previous = "{$this->fx['app']}/storage/app/deploy/env.previous";

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBe(ENV_TEST_DOTENV)
            ->and(envMode($previous))->toBeIn([null, 0600])
            // The rewritten .env keeps its own mode.
            ->and(envMode("{$this->fx['app']}/.env"))->toBeIn([null, 0640])
            ->and(envRootFiles($this->fx))->toBe(['.env']);
    });

    it('does nothing when env-cambios has no active line', function (?string $cambios) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        if ($cambios !== null) {
            envPut($this->fx, 'deploy/env-cambios', $cambios);
        }

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toBe("env-cambios: nothing to apply\n")
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBeNull()
            ->and(envRootFiles($this->fx))->toBe(['.env']);
    })->with([
        'only comments' => ["# LOG_LEVEL=warning\n\n   # indented\n"],
        'empty file' => [''],
        'missing file' => [null],
    ]);

    it('refuses an invalid env-cambios without touching .env', function (string $cambios, string $message) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'deploy/env-cambios', "# first line is a comment\nAPP_TIMEZONE=UTC\n".$cambios);

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);
        $output = $process->getOutput().$process->getErrorOutput();

        expect($process->getExitCode())->toBe(65)
            ->and($process->getOutput())->toBe('')
            ->and($process->getErrorOutput())->toContain($message)
            ->and($output)->not->toContain('zz-hidden')
            ->and($output)->not->toContain('UTC')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBeNull()
            ->and(envRootFiles($this->fx))->toBe(['.env']);
    })->with([
        'not in the allowlist' => ["APP_DEBUG=zz-hidden\n", 'env-cambios line 3 (APP_DEBUG): not in deploy/env-permitidas'],
        'lowercase key' => ["log_level=zz-hidden\n", 'env-cambios line 3: invalid key name'],
        'key with a leading space' => [" LOG_LEVEL=zz-hidden\n", 'env-cambios line 3: invalid key name'],
        'key starting with a digit' => ["1LOG=zz-hidden\n", 'env-cambios line 3: invalid key name'],
        'no equals sign' => ["LOG_LEVEL zz-hidden\n", 'env-cambios line 3: expected KEY=value'],
        'double quote' => ["LOG_LEVEL=\"zz-hidden\"\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'single quote' => ["LOG_LEVEL='zz-hidden'\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'dollar' => ["LOG_LEVEL=\$zz-hidden\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'backtick' => ["LOG_LEVEL=`zz-hidden`\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'hash' => ["LOG_LEVEL=zz-hidden # note\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'backslash' => ["LOG_LEVEL=zz-hidden\\n\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'tab' => ["LOG_LEVEL=zz\thidden\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'semicolon' => ["LOG_LEVEL=zz-hidden;id\n", 'env-cambios line 3 (LOG_LEVEL): value has characters that are not allowed'],
        'duplicate key' => ["LOG_LEVEL=warning\nLOG_LEVEL=zz-hidden\n", 'env-cambios line 4 (LOG_LEVEL): duplicate key'],
        'secret-looking name' => ["APP_KEY=zz-hidden\n", 'env-cambios line 3 (APP_KEY): looks like a secret'],
        'database credential' => ["DB_PASSWORD=zz-hidden\n", 'env-cambios line 3 (DB_PASSWORD): looks like a secret'],
    ]);

    it('refuses an allowlist entry that looks like a secret, even with no change for it', function (string $name) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'deploy/env-permitidas', ENV_TEST_ALLOWLIST.$name."\n");
        envPut($this->fx, 'deploy/env-cambios', "LOG_LEVEL=warning\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(65)
            ->and($process->getErrorOutput())->toContain("env-permitidas line 7 ({$name}): looks like a secret")
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV);
    })->with(['APP_KEY', 'FAKE_SECRET', 'DB_PASSWORD', 'DB_HOST', 'MAIL_USERNAME', 'GRAPH_TOKEN', 'SMTP_PASS']);

    it('refuses to apply changes without a .env', function () {
        envPut($this->fx, 'deploy/env-cambios', "LOG_LEVEL=warning\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($process->getExitCode())->toBe(66)
            ->and($process->getErrorOutput())->toContain('no .env')
            ->and(envRootFiles($this->fx))->toBe([]);
    });

    it('previews the changes of other files without writing anything', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'next/env-cambios', "LOG_LEVEL=warning\nAPP_NAME=Demo\nNEW_FLAG=on\n");
        envPut($this->fx, 'next/env-permitidas', "APP_NAME\nLOG_LEVEL\nNEW_FLAG\n");

        $process = envRun($this->fx, ['deploy/aplicar-env.sh', '--previsualizar', 'next/env-cambios', 'next/env-permitidas']);

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toBe("LOG_LEVEL: cambia\nAPP_NAME: igual\nNEW_FLAG: cambia\n")
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBeNull()
            ->and(envRootFiles($this->fx))->toBe(['.env', 'next']);
    });

    it('refuses unknown arguments', function (array $args) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/aplicar-env.sh', ...$args]);

        expect($process->getExitCode())->toBe(64)
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV);
    })->with([
        'unknown flag' => [['--force']],
        'preview without files' => [['--previsualizar']],
        'preview with one file' => [['--previsualizar', 'deploy/env-cambios']],
    ]);
});

describe('the repository files', function () {
    it('ships env-cambios with no active line, so a deploy changes nothing', function () {
        $active = array_filter(
            preg_split('/\R/', (string) file_get_contents(base_path('deploy/env-cambios'))) ?: [],
            fn (string $line): bool => trim($line) !== '' && ! str_starts_with(ltrim($line), '#'),
        );

        copy(base_path('deploy/env-cambios'), "{$this->fx['app']}/deploy/env-cambios");
        copy(base_path('deploy/env-permitidas'), "{$this->fx['app']}/deploy/env-permitidas");
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/aplicar-env.sh']);

        expect($active)->toBe([])
            ->and($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV);
    });

    it('allows only valid, non-secret key names in env-permitidas', function () {
        $names = [];

        foreach (preg_split('/\R/', (string) file_get_contents(base_path('deploy/env-permitidas'))) ?: [] as $line) {
            $name = trim((string) preg_replace('/#.*/', '', $line));

            if ($name !== '') {
                $names[] = $name;
            }
        }

        expect($names)->not->toBeEmpty()
            ->and(array_unique($names))->toBe($names);

        foreach ($names as $name) {
            expect($name)->toMatch('/^[A-Z][A-Z0-9_]*$/')
                ->not->toMatch('/KEY|SECRET|PASSWORD|PASS|TOKEN/')
                ->not->toMatch('/^(DB|MAIL)_/');
        }
    });
});

describe('set-secret.sh', function () {
    it('writes a secret typed twice and caches the config, without printing it', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new-value\nzz-new-value\n");
        $output = $process->getOutput().$process->getErrorOutput();

        expect($process->getExitCode())->toBe(0, $output)
            ->and($process->getOutput())->toContain("FAKE_SECRET: cambia\n")
            ->and($output)->not->toContain('zz-new-value')
            ->and($output)->not->toContain('not-a-secret')
            ->and(envGet($this->fx, '.env'))->toBe("# Demo app\nAPP_NAME=Demo\nFAKE_SECRET=zz-new-value\nLOG_LEVEL=debug\n")
            ->and((string) file_get_contents($this->fx['log']))->toBe("artisan config:cache\n")
            ->and(envRootFiles($this->fx))->toBe(['.env'])
            // The deploy lock was held for the writes and config:cache, and released at the end.
            ->and((string) @file_get_contents("{$this->fx['log']}.lock"))->toBe("lock held\n")
            ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();

        // Under its own pid, the same way the dispatcher holds it.
        [$recorded, $self] = explode(' ', trim((string) @file_get_contents("{$this->fx['log']}.owner"))) + ['', ''];

        expect($recorded)->toMatch('/^[1-9][0-9]*$/')
            ->and($recorded)->toBe($self);
    });

    it('refuses while a deploy holds the lock, before asking for the value', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        mkdir("{$this->fx['app']}/storage/despachar.lock", 0777, true);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new\nzz-new\n");

        expect($process->getExitCode())->toBe(75)
            ->and($process->getErrorOutput())->toContain('a deploy is running')
            ->and($process->getErrorOutput())->toContain('try again in a few minutes')
            ->and($process->getOutput().$process->getErrorOutput())->not->toContain('zz-new')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_file($this->fx['log']))->toBeFalse()
            // The refused run must not release a lock it does not own.
            ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeTrue();
    });

    it('writes nothing when another run took the lock over while it waited for the value', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        $pidFile = "{$this->fx['app']}/storage/despachar.lock/pid";
        $input = new InputStream;
        $process = new Process([$this->fx['bash'], 'deploy/set-secret.sh', 'FAKE_SECRET'], $this->fx['app'], [
            'PHP' => $this->fx['php'],
            'STUB_LOG' => $this->fx['log'],
        ]);
        $process->setInput($input);
        $process->setTimeout(60);
        $process->start();

        // Once it holds the lock it waits for the value: another run takes the lock over then.
        for ($tries = 0; $tries < 200 && preg_match('/^[1-9][0-9]*\n$/', (string) @file_get_contents($pidFile)) !== 1; $tries++) {
            usleep(50_000);
        }
        $owned = (string) @file_get_contents($pidFile);
        file_put_contents($pidFile, "999999\n");
        $input->write("zz-new\nzz-new\n");
        $input->close();
        $process->wait();

        expect($owned)->toMatch('/^[1-9][0-9]*\n$/')
            ->and($process->getExitCode())->toBe(75)
            ->and($process->getErrorOutput())->toContain('a deploy is running')
            ->and($process->getOutput().$process->getErrorOutput())->not->toContain('zz-new')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_file($this->fx['log']))->toBeFalse()
            ->and(envRootFiles($this->fx))->toBe(['.env'])
            // The lock is the other run's now: this one leaves it alone.
            ->and(envGet($this->fx, 'storage/despachar.lock/pid'))->toBe("999999\n");
    });

    it('takes over a deploy lock like the dispatcher: dead owner, pid file over 2 hours old, or no owner after 30 minutes', function (string $owner, int $age, int $pidAge) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        $pid = null;

        if ($owner === 'dead') {
            $pid = envOwner($this->fx, false)[1];
        } elseif ($owner === 'live') {
            [$this->sleeper, $pid] = envOwner($this->fx, true);
        }

        $lock = envLock($this->fx, $pid, $age, $pidAge);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new\nzz-new\n");

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getErrorOutput())->toContain('stale lock')
            ->and($process->getOutput())->toContain("FAKE_SECRET: cambia\n")
            ->and(is_dir($lock))->toBeFalse();
    })->with([
        'owner no longer running' => ['dead', 0, 0],
        'live pid, pid file three hours old' => ['live', 0, 3 * 60 * 60],
        'no owner, older than 30 minutes' => ['none', 31 * 60, 0],
    ]);

    it('respects a deploy lock like the dispatcher: live owner with a pid file under 2 hours old, or no owner for 30 minutes', function (string $owner, int $age, int $pidAge) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        $pid = null;

        if ($owner === 'live') {
            [$this->sleeper, $pid] = envOwner($this->fx, true);
        }

        $lock = envLock($this->fx, $pid, $age, $pidAge);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new\nzz-new\n");

        expect($process->getExitCode())->toBe(75)
            ->and($process->getErrorOutput())->toContain('a deploy is running')
            ->and($process->getErrorOutput())->not->toContain('stale lock')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_file($this->fx['log']))->toBeFalse()
            ->and(is_dir($lock))->toBeTrue()
            ->and(envGet($this->fx, 'storage/despachar.lock/pid'))->toBe($pid === null ? null : "{$pid}\n");
    })->with([
        'live owner, folder three hours old, pid file one hour old' => ['live', 3 * 60 * 60, 60 * 60],
        'no owner, younger than 30 minutes' => ['none', 29 * 60, 0],
    ]);

    it('removes a takeover mark left by a killed run, like the dispatcher', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        $lock = envLock($this->fx, envOwner($this->fx, false)[1]);
        mkdir("{$lock}/takeover");
        touch("{$lock}/takeover", time() - 6 * 60);

        $first = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new\nzz-new\n");

        expect($first->getExitCode())->toBe(75)
            ->and($first->getErrorOutput())->toContain('removing a stale takeover mark')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_dir("{$lock}/takeover"))->toBeFalse();

        $second = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new\nzz-new\n");

        expect($second->getExitCode())->toBe(0, $second->getErrorOutput())
            ->and($second->getOutput())->toContain("FAKE_SECRET: cambia\n")
            ->and(is_dir($lock))->toBeFalse();
    });

    it('appends a secret that is not in .env yet and keeps the mode of .env', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        chmod("{$this->fx['app']}/.env", 0600);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'ROBOT_HMAC_KEYS'], "zz-one\nzz-one\n");

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toContain("ROBOT_HMAC_KEYS: cambia\n")
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV."ROBOT_HMAC_KEYS=zz-one\n")
            ->and(envMode("{$this->fx['app']}/.env"))->toBeIn([null, 0600]);
    });

    it('writes values that dotenv reads back exactly', function (string $secret) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "{$secret}\n{$secret}\n");
        $output = $process->getOutput().$process->getErrorOutput();

        expect($process->getExitCode())->toBe(0, $output)
            ->and($output)->not->toContain($secret)
            ->and(Dotenv::parse((string) envGet($this->fx, '.env')))->toBe([
                'APP_NAME' => 'Demo',
                'FAKE_SECRET' => $secret,
                'LOG_LEVEL' => 'debug',
            ]);
    })->with([
        'plain' => ['zz.plain-value_1'],
        'spaces' => ['zz with spaces'],
        'hash and dollar' => ['zz#not-a-comment$HOME'],
        'double quote and backslash' => ['zz"quoted\\slash'],
        'single quote' => ["zz'single\"double\\back\$dollar"],
        'leading and trailing spaces' => ['  zz-padded  '],
        'accents' => ['zz-contraseña-ñandú'],
    ]);

    it('reports igual when the same secret is already set', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "not-a-secret\nnot-a-secret\n");

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and($process->getOutput())->toContain("FAKE_SECRET: igual\n")
            ->and($process->getOutput().$process->getErrorOutput())->not->toContain('not-a-secret')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV);
    });

    it('also writes the secret into env.previous, so a revert keeps it', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);
        envPut($this->fx, 'storage/app/deploy/env.previous', "APP_NAME=Old\nFAKE_SECRET=old-zz\n");
        chmod("{$this->fx['app']}/storage/app/deploy/env.previous", 0600);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-new\nzz-new\n");

        expect($process->getExitCode())->toBe(0, $process->getErrorOutput())
            ->and(envGet($this->fx, 'storage/app/deploy/env.previous'))->toBe("APP_NAME=Old\nFAKE_SECRET=zz-new\n")
            ->and(envMode("{$this->fx['app']}/storage/app/deploy/env.previous"))->toBeIn([null, 0600])
            ->and(array_values(array_diff(scandir("{$this->fx['app']}/storage/app/deploy") ?: [], ['.', '..'])))->toBe(['env.previous']);
    });

    it('refuses a bad value without touching .env', function (string $input, string $message) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], $input);
        $output = $process->getOutput().$process->getErrorOutput();

        expect($process->getExitCode())->toBe(65)
            ->and($process->getErrorOutput())->toContain($message)
            ->and($output)->not->toContain('zz-')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_file($this->fx['log']))->toBeFalse()
            ->and(envRootFiles($this->fx))->toBe(['.env'])
            ->and(is_dir("{$this->fx['app']}/storage/despachar.lock"))->toBeFalse();
    })->with([
        'two different values' => ["zz-one\nzz-two\n", 'the two values differ'],
        'empty value' => ["\n\n", 'empty value'],
        'no input' => ['', 'empty value'],
        'second value missing' => ["zz-one\n", 'the two values differ'],
        'control character' => ["zz-\x01bad\nzz-\x01bad\n", 'control characters'],
    ]);

    it('refuses an invalid key name before asking for the value', function (array $args) {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/set-secret.sh', ...$args], "zz-value\nzz-value\n");

        expect($process->getExitCode())->toBe(64)
            ->and($process->getOutput().$process->getErrorOutput())->not->toContain('zz-value')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_file($this->fx['log']))->toBeFalse();
    })->with([
        'no key' => [[]],
        'two keys' => [['FAKE_SECRET', 'OTHER']],
        'lowercase' => [['fake_secret']],
        'leading digit' => [['1SECRET']],
        'shell characters' => [['FAKE;id']],
        'equals sign' => [['FAKE_SECRET=zz-value']],
    ]);

    it('refuses a key that goes through env-cambios', function () {
        envPut($this->fx, '.env', ENV_TEST_DOTENV);

        $process = envRun($this->fx, ['deploy/set-secret.sh', 'LOG_LEVEL'], "zz-value\nzz-value\n");

        expect($process->getExitCode())->toBe(65)
            ->and($process->getErrorOutput())->toContain('LOG_LEVEL is in deploy/env-permitidas')
            ->and(envGet($this->fx, '.env'))->toBe(ENV_TEST_DOTENV)
            ->and(is_file($this->fx['log']))->toBeFalse();
    });

    it('refuses to run without a .env', function () {
        $process = envRun($this->fx, ['deploy/set-secret.sh', 'FAKE_SECRET'], "zz-value\nzz-value\n");

        expect($process->getExitCode())->toBe(66)
            ->and($process->getErrorOutput())->toContain('no .env')
            ->and(envRootFiles($this->fx))->toBe([]);
    });
});
