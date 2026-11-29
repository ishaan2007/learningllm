# PowerShell version of start_provider_gateway.sh. Run from any folder:
#   .\start_provider_gateway.ps1
# Keys come from this terminal's environment, or else from your saved Windows user variables,
# so a terminal opened before you saved the keys still works.

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

foreach ($name in 'OPENAI_API_KEY', 'GEMINI_API_KEY') {
    if (-not [Environment]::GetEnvironmentVariable($name, 'Process')) {
        $saved = [Environment]::GetEnvironmentVariable($name, 'User')
        if ($saved) { [Environment]::SetEnvironmentVariable($name, $saved, 'Process') }
    }
}
if (-not $env:OPENAI_API_KEY -and -not $env:GEMINI_API_KEY) {
    Write-Error 'Set OPENAI_API_KEY and/or GEMINI_API_KEY before starting the gateway.'
}
if (-not $env:OPENAI_API_KEY) { Write-Warning "OPENAI_API_KEY not set; 'gpt' and 'auto' will fall back to Gemini." }
if (-not $env:GEMINI_API_KEY) { Write-Warning "GEMINI_API_KEY not set; 'gemini' will fall back to OpenAI." }

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { Write-Error "No venv found. Create it with: py -3.13 -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt" }

$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
# LiteLLM's startup banner has emoji; Windows' default console encoding can't print them.
$env:PYTHONUTF8 = '1'
# The server logs to stderr; with 'Stop', Windows PowerShell 5.1 would treat the first log line as a fatal error.
$ErrorActionPreference = 'Continue'
# DATABASE_URL is the RAG scripts' pgvector database. LiteLLM also reads it, as its OWN database for
# keys and spend tracking, and then crashes on startup because the Prisma client isn't installed.
# Hide it from the gateway only, and restore it afterwards so this terminal keeps it.
$savedDbUrl = $env:DATABASE_URL
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
try {
    # Local learning only: bind to loopback because authentication is not configured.
    & $python -c 'from litellm import run_server; run_server()' --config provider_gateway.yaml --host 127.0.0.1 --port 4000
} finally {
    if ($savedDbUrl) { $env:DATABASE_URL = $savedDbUrl }
}
