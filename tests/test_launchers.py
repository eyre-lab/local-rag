"""Exercise Windows PowerShell 5.1 parsing and Ollama readiness without a server."""
import base64
import shutil
import subprocess
from pathlib import Path

import pytest

from app.index import ROOT

POWERSHELL = shutil.which('powershell.exe')
pytestmark = pytest.mark.skipif(not POWERSHELL, reason='Windows PowerShell 5.1 is not installed')


def run_ps(code):
    encoded = base64.b64encode(code.encode('utf-16le')).decode('ascii')
    return subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
                          capture_output=True, encoding='utf-8', errors='replace', timeout=15)


def quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


@pytest.mark.parametrize('script', ['start_ollama.ps1', 'start_chat.ps1'])
def test_actual_files_parse_under_windows_powershell_51(script):
    # ParseFile uses the host's real file encoding rules. ParseInput after a
    # UTF-8 read would have concealed the original no-BOM compatibility bug.
    code = "$errors=$null; $tokens=$null; [System.Management.Automation.Language.Parser]::ParseFile(" + quoted(ROOT/'scripts'/script) + ",[ref]$tokens,[ref]$errors) | Out-Null; if ($errors.Count) { throw ($errors | Out-String) }"
    result = run_ps(code)
    assert result.returncode == 0, result.stdout + result.stderr


def startup_copy(tmp_path):
    project = tmp_path/'中文 项目'
    (project/'scripts').mkdir(parents=True)
    (project/'.runtime/ollama').mkdir(parents=True)
    (project/'.runtime/ollama/ollama.exe').write_bytes(b'test placeholder, never executed')
    target = project/'scripts/start_ollama.ps1'
    shutil.copyfile(ROOT/'scripts/start_ollama.ps1', target)
    return project, target


def test_cold_start_waits_until_service_is_ready(tmp_path):
    project, script = startup_copy(tmp_path)
    code = r'''
$global:startupTestProbes = 0
$global:startupTestWaits = 0
function Invoke-RestMethod { $global:startupTestProbes++; if ($global:startupTestProbes -lt 3) { throw 'not ready' }; return @{version='fixed-test'} }
function Start-Process { param($FilePath,$ArgumentList,$WindowStyle,$WorkingDirectory,$RedirectStandardOutput,$RedirectStandardError,[switch]$PassThru); if($WindowStyle -ne 'Hidden'){throw 'visible process'}; [pscustomobject]@{Id=12345;HasExited=$false} }
function Start-Sleep { param($Milliseconds); $global:startupTestWaits++ }
''' + '& ' + quoted(script) + r'''
if ($global:startupTestProbes -ne 3 -or $global:startupTestWaits -ne 1) { throw 'Readiness was not awaited' }
'''
    result = run_ps(code)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (project/'runs/ollama.pid').read_text().strip() == '12345'


def test_failed_server_exits_early_with_a_diagnostic(tmp_path):
    _, script = startup_copy(tmp_path)
    code = r'''
function Invoke-RestMethod { throw 'not ready' }
function Start-Process { [pscustomobject]@{Id=12345;HasExited=$true} }
$caught=$false
try {
''' + '& ' + quoted(script) + r'''
} catch { if ($_.Exception.Message -notmatch 'exited during startup') { throw }; $caught=$true }
if (-not $caught) { throw 'Startup incorrectly succeeded' }
'''
    result = run_ps(code)
    assert result.returncode == 0, result.stdout + result.stderr
