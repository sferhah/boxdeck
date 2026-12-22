# Install or update the TunerSetup plugin on the receiver, then restart the Enigma2 GUI.
# Usage: .\deploy.ps1            (asks for the root password unless $env:SSH_PASS is set)
param([switch]$NoRestart)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
# The test suite runs on this PC first (fakes stand in for the receiver): no deploy if it fails.
python (Join-Path $here 'tests\run.py')
if ($LASTEXITCODE -ne 0) { throw 'Tests failed: nothing deployed' }
# Then the type check (mypy.ini; install once with: python -m pip install --user mypy).
Push-Location $here
try { python -m mypy } finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw 'Type check failed (or mypy is not installed): nothing deployed' }
$src = Join-Path $here 'plugin\TunerSetup'
$dst = '/usr/lib/enigma2/python/Plugins/Extensions/TunerSetup'
$puts = @()
foreach ($f in 'plugin.py', 'core.py', 'web.py', 'worker.py', 'watch.py', 'export.py', 'softcam.py', 'qr.py', 'plugins.py', 'xtream.py', 'signallog.py', 'remote.py', '__init__.py', 'web\index.html',
               'web\watch.html', 'web\remote.html', 'web\vendor\mpegts.js', 'web\vendor\mpegts.js.LICENSE') {
    $remote = "/tmp/tunersetup-upload/" + ($f -replace '\\', '/')
    $puts += @('--put', (Join-Path $src $f), $remote)
}
$puts += @('--put', (Join-Path $here 'tools\syntax_check.py'), '/tmp/tunersetup-syntax_check.py')
$restart =if ($NoRestart) { 'echo restart skipped' } else { 'init 4; while pidof enigma2 >/dev/null; do sleep 1; done; init 3; echo GUI restarted' }
$cmd = "set -e; rm -rf $dst.new; mkdir -p $dst.new/web/vendor; cp -r /tmp/tunersetup-upload/* $dst.new/; " +
       "python3 /tmp/tunersetup-syntax_check.py $dst.new/plugin.py $dst.new/core.py $dst.new/web.py $dst.new/worker.py $dst.new/watch.py $dst.new/export.py $dst.new/softcam.py $dst.new/qr.py $dst.new/plugins.py $dst.new/xtream.py $dst.new/signallog.py $dst.new/remote.py; " +
       "rm -rf $dst; mv $dst.new $dst; rm -rf /tmp/tunersetup-upload /tmp/tunersetup-syntax_check.py; echo installed to $dst; $restart"
python (Join-Path $here 'sshrun.py') 'mkdir -p /tmp/tunersetup-upload/web/vendor'
python (Join-Path $here 'sshrun.py') @puts $cmd
