[CmdletBinding()]
param([switch] $WithMarket, [switch] $WithUI, [switch] $WithML)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create the project Python 3.11 virtual environment at .venv before checking the package.'
}

function Invoke-Checked([string] $executable, [string[]] $arguments) {
    & $executable @arguments
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

$tools = Join-Path $root '.tools'
$run = Join-Path $tools ('package-check-' + [guid]::NewGuid().ToString('N'))
$temp = Join-Path $run 'tmp'
$dist = Join-Path $run 'dist'
$smokeVenv = Join-Path $run 'venv'
$smokePython = Join-Path $smokeVenv 'Scripts\python.exe'
$probe = Join-Path $run 'verify_install.py'
$marketLock = Join-Path $root 'requirements-market.lock'
$marketWheels = Join-Path $tools 'm1-wheelhouse'
$uiLock = Join-Path $root 'requirements-ui.lock'
$uiWheels = Join-Path $tools 'm4-wheelhouse'
$mlLock = Join-Path $root 'requirements-ml.lock'
$mlWheels = Join-Path $tools 'm5-wheelhouse'

$oldTemp = $env:TEMP
$oldTmp = $env:TMP
$oldTmpDir = $env:TMPDIR
Push-Location -LiteralPath $root
try {
    New-Item -ItemType Directory -Path $tools -Force | Out-Null
    New-Item -ItemType Directory -Path $run | Out-Null
    New-Item -ItemType Directory -Path $temp | Out-Null
    $env:TEMP = $temp
    $env:TMP = $temp
    $env:TMPDIR = $temp

    Invoke-Checked $python @('-I', '-c', 'import sys; sys.exit(sys.version_info[:2] != (3, 11))')
    # The default build creates an sdist and then builds the wheel from it.
    Invoke-Checked $python @('-I', '-m', 'build', '--no-isolation', '--outdir', $dist)
    $wheels = @(Get-ChildItem -LiteralPath $dist -Filter '*.whl' -File)
    $sdists = @(Get-ChildItem -LiteralPath $dist -Filter '*.tar.gz' -File)
    if ($wheels.Count -ne 1 -or $sdists.Count -ne 1) {
        throw 'Expected exactly one wheel and one source distribution.'
    }
    $sourceProbe = Join-Path $run 'verify_source.py'
    @'
import sys
import tarfile

with tarfile.open(sys.argv[1]) as archive:
    members = {name.split("/", 1)[1] for name in archive.getnames() if "/" in name}
required = {
    "LICENSE", "README.md", "docs/README.md", ".github/workflows/ci.yml",
    "Start-QuantPilot.cmd", ".github/workflows/portable-release.yml",
    "scripts/create-shortcut.ps1", "scripts/build-portable.ps1", "scripts/portable_bundle.py",
    "docs/PERSONAL_POOL_SPEC.md", "docs/P1A_INTERVIEW_GUIDE.md",
    "docs/PORTFOLIO_ROTATION_SPEC.md", "docs/P1B_INTERVIEW_GUIDE.md",
    "tests/test_p1b_rotation_execution.py", "tests/test_p1b_ui.py",
    "docs/assets/demo-indicators.png", "docs/assets/demo-backtest.png",
    "requirements-dev.lock", "requirements-market.lock", "requirements-ui.lock", "scripts/check.ps1",
    "scripts/check-package.ps1", "scripts/smoke_market.py", "AGENTS.md",
    "scripts/benchmark_cache.py", "tests/test_cache_service.py",
    "scripts/benchmark_indicators.py", "tests/test_indicator_reference.py",
    "docs/INDICATOR_SPEC.md", "docs/M3_MATH_REFERENCE.md",
    "scripts/verify_ui_install.py", "scripts/run-ui.ps1", "docs/UI_DESIGN.md",
    "tests/test_akshare_normalization.py",
    "tests/fixtures/akshare_daily/synthetic_unadjusted.json",
    "tests/fixtures/akshare_daily/README.md",
    "requirements-ml.lock", "scripts/verify_research_install.py",
    "scripts/run_research_experiments.py", "docs/ML_RESEARCH_SPEC.md",
    "scripts/verify_backtest_install.py", "scripts/run_backtest_experiments.py",
    "docs/BACKTEST_SPEC.md", "tests/test_backtest_event_audit.py",
    "tests/backtest_cases.py",
    "scripts/verify_information_install.py", "docs/M7_EVENT_SPEC.md",
    "scripts/run_information_experiments.py",
    "scripts/verify_fusion_install.py", "scripts/run_fusion_experiments.py",
    "docs/M8_EXPERIMENT_SPEC.md", "tests/test_fusion_models.py", "tests/test_fusion_runner.py",
    "tests/test_information_integration.py", "tests/test_information_store.py",
    "scripts/verify_governance_install.py", "docs/M9_GOVERNANCE_SPEC.md",
    "tests/governance_cases.py", "tests/test_governance_adapters.py",
    "tests/test_governance_sources.py", "tests/test_governance_temporal.py",
}
assert required.issubset(members), required - members
assert not any(name.startswith((".tools/", ".venv/", "data/", "logs/")) for name in members)
assert not any(name.endswith((".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal", ".dpapi"))
               or name.rsplit("/", 1)[-1].split(".")[:2] == ["", "env"] for name in members)
print("Verified source distribution includes reproducible checks, locks and synthetic fixtures.")
'@ | Set-Content -LiteralPath $sourceProbe -Encoding UTF8
    Invoke-Checked $python @('-I', $sourceProbe, $sdists[0].FullName)

    Set-Location -LiteralPath $run
    Invoke-Checked $python @('-I', '-m', 'venv', $smokeVenv)
    Invoke-Checked $smokePython @(
        '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
        'install', '--no-index', '--no-deps', $wheels[0].FullName
    )

    @'
from datetime import date
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

import quantpilot
from quantpilot.data import DailyBarsRequest, DateRange, StockSymbol, SyntheticDailyBarsProvider
from quantpilot.data.providers.akshare import AkshareDailyBarsProvider
from quantpilot.errors import ProviderUnavailableError

assert not {"akshare", "pandas", "numpy"}.intersection(sys.modules), "Eager market dependency import"

dist = distribution("quantpilot")
package_path = Path(quantpilot.__file__).resolve()
site_packages = Path(sysconfig.get_path("purelib")).resolve()
assert sys.prefix != sys.base_prefix, "Expected a virtual environment"
assert site_packages.is_relative_to(Path(sys.prefix).resolve()), site_packages
assert package_path.is_relative_to(site_packages), package_path
assert package_path == dist.locate_file("quantpilot/__init__.py").resolve(), package_path
assert dist.version == quantpilot.__version__, (dist.version, quantpilot.__version__)
assert dist.metadata["License-Expression"] == "MIT"
assert "LICENSE" in dist.metadata.get_all("License-File", [])
assert any(f.as_posix().endswith(".dist-info/licenses/LICENSE") and dist.locate_file(f).is_file()
           for f in dist.files or ())
assert "quantpilot/py.typed" in {item.as_posix() for item in dist.files or ()}
assert (package_path.parent / "py.typed").is_file()

# Use only the standard library and packaged P1-A modules before installing UI extras.
from datetime import UTC, datetime
from tempfile import TemporaryDirectory
from quantpilot.indicators import atr, bollinger_bands, donchian_channel, roc
from quantpilot.backtest.rotation import run_rotation
from quantpilot.screener.personal_store import PersonalPoolStore
from quantpilot.screener.synthetic_universe import synthetic_universe

universe = synthetic_universe()
assert universe.is_synthetic and len(universe.members) == 20 and len(universe.benchmark.points) == 200
rotation = run_rotation(universe)
assert len(rotation.daily) == 200 and rotation.relative.two_sided_turnover > 0
assert rotation.daily[0].equity == rotation.daily[0].benchmark_equity
assert any(o.trade is not None for o in rotation.orders)
print("Verified installed standard-library rotation, opening fills and attribution.")
sample = universe.members[0].history
bars = tuple(row.bar for row in sample.rows)
prices = tuple(bar.close for bar in bars)
assert all(v is not None for v in (atr(bars)[14], bollinger_bands(prices)[0][19],
                                   donchian_channel(bars)[0][20], roc(prices)[20]))
with TemporaryDirectory() as temporary:
    store = PersonalPoolStore(Path(temporary) / "market.sqlite3")
    assert store.append(sample, "csv_import", datetime(2025, 1, 1, tzinfo=UTC)) == len(bars)
    assert store.read(sample.code) == sample
print("Verified installed synthetic universe, four standard-library indicators and SQLite round trip.")

request = DailyBarsRequest(StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5)))
result = SyntheticDailyBarsProvider().fetch_daily(request)
assert result.is_synthetic and len(result.bars) == 3, result
from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.models import CacheMode
from quantpilot.data.cache.service import CachedDailyBarsService
from quantpilot.data.cache.store import LocalDailyBarsCache

cache_root = Path.cwd() / "synthetic-wheel-cache"
identity = synthetic_identity(request)
service = CachedDailyBarsService(LocalDailyBarsCache(cache_root), SyntheticDailyBarsProvider())
published = service.get(identity, mode=CacheMode.REFRESH, allow_network=True)
replayed = CachedDailyBarsService(LocalDailyBarsCache(cache_root)).get(identity)
assert replayed.origin == "cache" and replayed.record == published.record
assert replayed.record.result.is_synthetic and replayed.quality.row_count == 3
from decimal import Decimal
from quantpilot.indicators.contracts import IndicatorRequest, IndicatorName, MAParameters
from quantpilot.indicators.engine import calculate
from quantpilot.indicator_service import calculate_cached

indicator_request = IndicatorRequest(IndicatorName.MA, MAParameters(2))
indicator = calculate(result, indicator_request)
assert indicator.series[0].values == (None, Decimal("10.30"), Decimal("10.40"))
assert indicator.input_metadata.provenance.revision is None
cached_indicator = calculate_cached(replayed.record, (indicator_request,))[0]
assert cached_indicator.series == indicator.series
assert cached_indicator.input_metadata.provenance.revision == published.record.revision
assert not {"akshare", "pandas", "numpy"}.intersection(sys.modules)
from quantpilot.analysis_view import build_view, demo_source
from quantpilot.ui.launcher import main as ui_main
demo_view = build_view(demo_source(), (indicator_request,))
assert demo_view.quality.row_count == 120 and demo_view.source.data.is_synthetic
assert not {"streamlit", "plotly", "pandas", "numpy"}.intersection(sys.modules)
assert ui_main([]) == 2, "Minimal installation must explain missing UI dependencies"
try:
    AkshareDailyBarsProvider(timeout=5).fetch_daily(request)
except ProviderUnavailableError:
    pass
else:
    raise AssertionError("Minimal installation must report the missing optional dependency")

cli_env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")}
console = Path(sys.executable).with_name("quantpilot.exe")
for command in ((sys.executable, "-I", "-m", "quantpilot"), (str(console),)):
    version = subprocess.check_output([*command, "--version"], text=True, env=cli_env).strip()
    assert version == f"QuantPilot {dist.version}", version
    report = json.loads(subprocess.check_output([*command, "doctor", "--json"], env=cli_env))
    assert report["ok"] is True and report["package_version"] == dist.version, report
    assert Path(report["python_executable"]).resolve() == Path(sys.executable).resolve(), report
    replay = json.loads(subprocess.check_output([
        *command, "cache-daily", "--provider", "synthetic", "--symbol", "600000.SH",
        "--start", "2024-01-02", "--end", "2024-01-05", "--cache-dir", str(cache_root),
    ], env=cli_env, timeout=20))
    assert replay["cache"]["origin"] == "cache" and replay["data"]["is_synthetic"] is True
    assert replay["cache"]["revision"] == published.record.revision
    indicators = json.loads(subprocess.check_output([
        *command, "indicators", "--symbol", "600000.SH", "--start", "2024-01-02",
        "--end", "2024-01-05", "--window", "2", "--period", "2",
    ], env=cli_env, timeout=20))
    assert len(indicators["results"]) == 4
    assert indicators["results"][0]["series"][0]["values"] == [None, "10.30", "10.40"]
    assert all(item["input_metadata"]["is_synthetic"] for item in indicators["results"])

print(f"Installed QuantPilot {dist.version} from {package_path}")
print(f"Verified py.typed, {len(result.bars)} synthetic bars, and both CLI entry points.")
print("Verified lazy provider import and isolated worker missing-dependency failure.")
print("Verified synthetic cache publication and offline replay through API and both installed CLIs.")
print("Verified pure indicators, cache provenance bridge and both installed indicator CLI entries.")
'@ | Set-Content -LiteralPath $probe -Encoding UTF8

    Invoke-Checked $smokePython @('-I', $probe)
    Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_research_install.py'), '--without-ml')
    Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_backtest_install.py'), '--without-ml')
    Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_information_install.py'))
    Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_fusion_install.py'), '--without-ml')
    Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_governance_install.py'))
    if ($WithMarket) {
        Invoke-Checked $smokePython @(
            '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
            'install', '--no-index', '--find-links', $marketWheels,
            '--require-hashes', '-r', $marketLock
        )
        Invoke-Checked $smokePython @('-I', '-m', 'pip', 'check')
        $marketProbe = Join-Path $run 'verify_market.py'
        @'
from importlib.metadata import version
from pathlib import Path
import sysconfig

import akshare
from quantpilot.data.providers import _akshare_worker

assert akshare.__version__ == version("akshare") == "1.20.37"
assert callable(akshare.stock_zh_a_hist)
assert Path(_akshare_worker.__file__).resolve().is_relative_to(
    Path(sysconfig.get_path("purelib")).resolve()
)
print("Verified optional locked market installation, actual AKShare import/API, and packaged worker.")
print("No live market request was made by this packaging check.")
'@ | Set-Content -LiteralPath $marketProbe -Encoding UTF8
        Invoke-Checked $smokePython @('-I', $marketProbe)
    }
    if ($WithML) {
        Invoke-Checked $smokePython @(
            '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
            'install', '--no-index', '--find-links', $mlWheels,
            '--require-hashes', '-r', $mlLock
        )
        Invoke-Checked $smokePython @(
            '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check',
            'install', '--no-index', '--no-deps', ($wheels[0].FullName + '[ml]')
        )
        Invoke-Checked $smokePython @('-I', '-m', 'pip', 'check')
        Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_research_install.py'))
        Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_backtest_install.py'))
        Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_fusion_install.py'))
    }
    if ($WithUI) {
        Invoke-Checked $smokePython @(
            '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir',
            'install', '--no-index', '--find-links', $uiWheels,
            '--require-hashes', '-r', $uiLock
        )
        Invoke-Checked $smokePython @(
            '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check',
            'install', '--no-index', '--no-deps', ($wheels[0].FullName + '[ui]')
        )
        Invoke-Checked $smokePython @('-I', '-m', 'pip', 'check')
        Invoke-Checked $smokePython @('-I', (Join-Path $root 'scripts/verify_ui_install.py'))
    }
    Write-Output "Package check artifacts: $run"
} finally {
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
    $env:TMPDIR = $oldTmpDir
    Pop-Location
}
