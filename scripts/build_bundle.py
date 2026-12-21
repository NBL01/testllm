"""Build the offline install bundle for one platform (needs network, Node and uv; see "Offline bundle" in the runbook)."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from email.parser import Parser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGETS = {
    "linux-x86_64": ["manylinux_2_28_x86_64", "manylinux_2_27_x86_64", "manylinux_2_17_x86_64", "manylinux2014_x86_64"],
    "linux-aarch64": ["manylinux_2_28_aarch64", "manylinux_2_27_aarch64", "manylinux_2_17_aarch64", "manylinux2014_aarch64"],
    "macos-arm64": ["macosx_14_0_arm64", "macosx_12_0_arm64", "macosx_11_0_arm64", "macosx_11_0_universal2", "macosx_10_13_universal2"],
}
INSTALL = """Offline install (needs Python 3.12 and nothing from the network)

  sha256sum -c SHA256SUMS            # macOS: shasum -a 256 -c SHA256SUMS
  python3.12 -m venv venv
  venv/bin/python -m pip install --no-index --find-links wheelhouse --require-hashes -r requirements.txt
  venv/bin/python -m pip install --no-index --no-deps wheelhouse/llm_reliability_analytics-*.whl
  env LLM_RELIABILITY_DB_PATH="$PWD/reliability.duckdb" venv/bin/llmrel serve

Open http://127.0.0.1:8000/jobs/ and start with "First Steps". llmrel.example.yaml shows how to connect your own systems.
"""


def run(*command: str, env: dict[str, str] | None = None, **options) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=ROOT, check=True, env={**os.environ, **(env or {})}, **options)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def python_sbom(wheelhouse: Path) -> dict:
    components = []
    for wheel in sorted(wheelhouse.glob("*.whl")):
        with zipfile.ZipFile(wheel) as archive:
            name = next(item for item in archive.namelist() if item.endswith(".dist-info/METADATA"))
            meta = Parser().parsestr(archive.read(name).decode("utf-8"))
        component = {"type": "library", "name": meta["Name"], "version": meta["Version"],
                     "purl": f"pkg:pypi/{meta['Name'].lower().replace('_', '-')}@{meta['Version']}",
                     "hashes": [{"alg": "SHA-256", "content": sha256(wheel)}]}
        classifiers = [item.split(" :: ")[-1] for item in meta.get_all("Classifier", []) if item.startswith("License :: ")]
        licence = meta["License-Expression"] or ", ".join(classifiers) or (meta["License"] or "").split("\n")[0]
        if licence:
            component["licenses"] = [{"license": {"name": licence}}]
        components.append(component)
    return {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1, "components": components}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=TARGETS, default="linux-x86_64")
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)

    run("npm", "--prefix", "client-app", "run", "build", env={"NEXT_PUBLIC_API_BASE_URL": "", "NEXT_TELEMETRY_DISABLED": "1"})
    run("uv", "build", "--wheel", "--out-dir", str(args.out))
    wheel = max(args.out.glob("llm_reliability_analytics-*.whl"), key=lambda path: path.stat().st_mtime)
    bundle = args.out / f"llmrel-{wheel.name.split('-')[1]}-{args.target}"
    shutil.rmtree(bundle, ignore_errors=True)
    wheelhouse = bundle / "wheelhouse"
    wheelhouse.mkdir(parents=True)

    # Runtime packages only, at the versions pinned (and tested) in requirements.lock.
    run("uv", "pip", "compile", "pyproject.toml", "--universal", "--python-version", "3.12", "--generate-hashes", "--quiet",
        "--no-header", "--constraints", "requirements.lock", "--output-file", str(bundle / "requirements.txt"), stdout=subprocess.DEVNULL)
    platforms = [flag for tag in TARGETS[args.target] for flag in ("--platform", tag)]
    run(sys.executable, "-m", "pip", "download", "--quiet", "--only-binary=:all:", "--python-version", "3.12", "--implementation", "cp",
        "--abi", "cp312", "--abi", "abi3", "--abi", "none", *platforms, "--require-hashes", "-r", str(bundle / "requirements.txt"), "-d", str(wheelhouse))
    shutil.copy2(wheel, wheelhouse)

    (bundle / "sbom-python.cdx.json").write_text(json.dumps(python_sbom(wheelhouse), indent=2))
    npm = run("npm", "--prefix", "client-app", "sbom", "--omit=dev", "--package-lock-only", "--sbom-format=cyclonedx", stdout=subprocess.PIPE, text=True)
    (bundle / "sbom-ui.cdx.json").write_text(npm.stdout)
    shutil.copy2(ROOT / "docs/llmrel.example.yaml", bundle)
    shutil.copy2(ROOT / "docs/MVP_RUNBOOK.md", bundle / "RUNBOOK.md")
    (bundle / "INSTALL.txt").write_text(INSTALL)
    files = sorted(path for path in bundle.rglob("*") if path.is_file())
    (bundle / "SHA256SUMS").write_text("".join(f"{sha256(path)}  {path.relative_to(bundle)}\n" for path in files))
    archive = args.out / f"{bundle.name}.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        handle.add(bundle, arcname=bundle.name)
    print(f"{archive} ({archive.stat().st_size / 1e6:.0f} MB)\nsha256 {sha256(archive)}")


if __name__ == "__main__":
    main()
