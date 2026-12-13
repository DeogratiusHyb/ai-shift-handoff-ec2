"""Work around the `vllm-cpu` wheel's package name.

The CPU wheel installs the `vllm` Python package but registers its metadata as
`vllm-cpu`. vLLM calls importlib.metadata.version("vllm") in two places:
  * the CLI (`vllm --version`, `vllm serve`) -> PackageNotFoundError without it
  * platform detection, which picks the CPU backend only if that version
    string contains "cpu" -> "Failed to infer device type" otherwise
This adds a small `vllm-<version>+cpu.dist-info` alias in the venv so both
lookups succeed. It changes no vLLM code and is safe to re-run.
"""
import importlib.metadata as md
import pathlib
import shutil
import sysconfig

MARKER = "handoff-app-fix"
site = pathlib.Path(sysconfig.get_paths()["purelib"])

# Remove aliases written by earlier versions of this script (they lacked "+cpu").
for d in site.glob("vllm-*.dist-info"):
    installer = d / "INSTALLER"
    if installer.exists() and installer.read_text().strip() == MARKER:
        shutil.rmtree(d)

try:
    existing = md.version("vllm")
except md.PackageNotFoundError:
    existing = None

if existing and "cpu" in existing:
    print("vllm metadata OK:", existing)
    raise SystemExit(0)
if existing:
    print(f"WARNING: a real 'vllm' package ({existing}) is installed; not adding an alias.")
    raise SystemExit(0)

base = md.version("vllm-cpu")
version = base if "cpu" in base else f"{base}+cpu"
alias = site / f"vllm-{version}.dist-info"
alias.mkdir(exist_ok=True)
(alias / "METADATA").write_text(f"Metadata-Version: 2.1\nName: vllm\nVersion: {version}\n")
(alias / "INSTALLER").write_text(MARKER + "\n")
print(f"Created {alias.name}; importlib.metadata.version('vllm') -> {md.version('vllm')}")
