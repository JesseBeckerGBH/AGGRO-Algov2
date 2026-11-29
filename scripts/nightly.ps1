# Unattended AGGRO batch. Run by Windows Task Scheduler (see docs/testing/README.md).
# Env overrides (for testing): AGGRO_NIGHTLY_OUT, AGGRO_NIGHTLY_CONNECTOR, AGGRO_NIGHTLY_MISSIONS (comma list)
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo                       # .env (API keys) is read relative to the working directory
$out = if ($env:AGGRO_NIGHTLY_OUT) { $env:AGGRO_NIGHTLY_OUT } else { "C:\Users\Admin\aggro-nightly" }
$connector = if ($env:AGGRO_NIGHTLY_CONNECTOR) { $env:AGGRO_NIGHTLY_CONNECTOR } else { "brave" }
$missions = @(if ($env:AGGRO_NIGHTLY_MISSIONS) { $env:AGGRO_NIGHTLY_MISSIONS -split "," } else {
  @("missions\hubspot-vs-salesforce.yaml", "missions\dropbox-vs-google-workspace.yaml",
    "missions\klaviyo-vs-mailchimp.yaml", "missions\mural-vs-miro.yaml", "missions\ci-ramp-vs-brex.yaml") })
New-Item -ItemType Directory -Force $out | Out-Null
$env:PYTHONIOENCODING = "utf-8"
"=== $(Get-Date -Format s) nightly start ($connector, $($missions.Count) missions)" | Out-File -Append -Encoding utf8 "$out\nightly.log"
& "$repo\.venv\Scripts\python.exe" -m research_os.runner --missions $missions --connector $connector `
    --brief auto --cycles 1 --out-dir $out 2>&1 | Out-File -Append -Encoding utf8 "$out\nightly.log"
$code = $LASTEXITCODE
"=== $(Get-Date -Format s) nightly end exit=$code" | Out-File -Append -Encoding utf8 "$out\nightly.log"
exit $code
