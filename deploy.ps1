# Install or update the BoxDeck plugin on the receiver, then restart the Enigma2 GUI.
# Usage: .\deploy.ps1            (logs in with your SSH key if the box has it, else asks for the root password; see sshrun.py)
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
$src = Join-Path $here 'plugin\BoxDeck'
$dst = '/usr/lib/enigma2/python/Plugins/Extensions/BoxDeck'
$puts = @()
foreach ($f in 'plugin.py', 'core.py', 'web.py', 'worker.py', 'watch.py', 'watchlog.py', 'export.py', 'softcam.py', 'qr.py', 'plugins.py', 'feed.py', 'ipk.py', 'uploads.py', 'xtream.py', 'viewers.py', 'signallog.py', 'usage.py', 'remote.py', 'auth.py', 'acme.py', 'sshkeys.py', 'certs.py', 'slots.py', 'images.py', 'i18n.py', 'iptv.py', 'sources.py', 'lists.py', 'stalker.py', 'guide.py', 'return.sh', '__init__.py', 'web\index.html', 'web\login.html',
               'web\watch.html', 'web\remote.html', 'web\i18n.js', 'web\vendor\mpegts.js', 'web\vendor\mpegts.js.LICENSE', 'web\vendor\hls.js', 'web\vendor\hls.js.LICENSE', 'plugin.png') {
    $remote = "/tmp/boxdeck-upload/" + ($f -replace '\\', '/')
    $puts += @('--put', (Join-Path $src $f), $remote)
}
# The icons (tools/make_icons.py makes them): every file of the folder
foreach ($f in Get-ChildItem (Join-Path $src 'web\icons') -File) {
    $puts += @('--put', $f.FullName, "/tmp/boxdeck-upload/web/icons/$($f.Name)")
}
# The languages (tools/i18n.py checks them)
foreach ($f in Get-ChildItem (Join-Path $src 'lang') -File) {
    $puts += @('--put', $f.FullName, "/tmp/boxdeck-upload/lang/$($f.Name)")
}
$puts += @('--put', (Join-Path $here 'tools\syntax_check.py'), '/tmp/boxdeck-syntax_check.py')
$restart =if ($NoRestart) { 'echo restart skipped' } else { 'init 4; while pidof enigma2 >/dev/null; do sleep 1; done; init 3; echo GUI restarted' }
$cmd = "set -e; rm -rf $dst.new; mkdir -p $dst.new/web/vendor $dst.new/web/icons $dst.new/lang; cp -r /tmp/boxdeck-upload/* $dst.new/; " +
       "python3 /tmp/boxdeck-syntax_check.py $dst.new/plugin.py $dst.new/core.py $dst.new/web.py $dst.new/worker.py $dst.new/watch.py $dst.new/watchlog.py $dst.new/export.py $dst.new/softcam.py $dst.new/qr.py $dst.new/plugins.py $dst.new/feed.py $dst.new/ipk.py $dst.new/uploads.py $dst.new/xtream.py $dst.new/viewers.py $dst.new/signallog.py $dst.new/usage.py $dst.new/remote.py $dst.new/auth.py $dst.new/acme.py $dst.new/sshkeys.py $dst.new/certs.py $dst.new/slots.py $dst.new/images.py $dst.new/i18n.py $dst.new/iptv.py $dst.new/sources.py $dst.new/lists.py $dst.new/stalker.py $dst.new/guide.py; " +
       "rm -rf $dst; mv $dst.new $dst; rm -rf /tmp/boxdeck-upload /tmp/boxdeck-syntax_check.py; echo installed to $dst; $restart"
python (Join-Path $here 'sshrun.py') 'mkdir -p /tmp/boxdeck-upload/web/vendor /tmp/boxdeck-upload/web/icons /tmp/boxdeck-upload/lang'
python (Join-Path $here 'sshrun.py') @puts $cmd
