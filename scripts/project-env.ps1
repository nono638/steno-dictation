# Sets the environment variables that keep uv, Python, and model caches inside
# this project folder. Dot-sourced by uv.ps1 and env.ps1; not meant to be run directly.
$ProjectRoot = Split-Path -Parent $PSScriptRoot

$env:UV_CACHE_DIR              = Join-Path $ProjectRoot ".cache\uv"
$env:UV_PYTHON_INSTALL_DIR     = Join-Path $ProjectRoot ".tools\python"
$env:UV_PYTHON_BIN_DIR         = Join-Path $ProjectRoot ".tools\python\bin"
$env:UV_TOOL_DIR               = Join-Path $ProjectRoot ".tools\uv-tools"
$env:UV_TOOL_BIN_DIR           = Join-Path $ProjectRoot ".tools\uv-tools\bin"
$env:UV_PYTHON_INSTALL_REGISTRY = "0"
$env:UV_MANAGED_PYTHON         = "1"
$env:UV_PROJECT_ENVIRONMENT    = Join-Path $ProjectRoot ".venv"

$env:HF_HOME                   = Join-Path $ProjectRoot ".cache\hf"
$env:TORCH_HOME                = Join-Path $ProjectRoot ".cache\torch"
$env:XDG_CACHE_HOME            = Join-Path $ProjectRoot ".cache"
$env:PIP_REQUIRE_VIRTUALENV    = "1"

$UvExe = Join-Path $ProjectRoot ".tools\uv\uv.exe"
