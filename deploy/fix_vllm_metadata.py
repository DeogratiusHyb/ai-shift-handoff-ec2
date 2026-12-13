"""Work around the `vllm-cpu` wheel's package name.

The CPU wheel installs the `vllm` Python package but registers its metadata as
`vllm-cpu`. vLLM's CLI calls importlib.metadata.version("vllm"), which raises
PackageNotFoundError. This adds a tiny `vllm-<version>.dist-info` alias in the
venv so that lookup succeeds. It changes no code and is safe to re-run.
"""
import importlib.metadata as md
import pathlib
import sysconfig

try:
    print("vllm metadata already present:", md.version("vllm"))
    raise SystemExit(0)
except md.PackageNotFoundError:
    pass

version = md.version("vllm-cpu")
site = pathlib.Path(sysconfig.get_paths()["purelib"])
alias = site / f"vllm-{version}.dist-info"
alias.mkdir(exist_ok=True)
(alias / "METADATA").write_text(f"Metadata-Version: 2.1\nName: vllm\nVersion: {version}\n")
(alias / "INSTALLER").write_text("handoff-app-fix\n")
print(f"Created {alias}; importlib.metadata.version('vllm') -> {md.version('vllm')}")
