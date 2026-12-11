# Packaging and deploying a Python CLI and web UI for locked-down or air-gapped corporate networks

Research date: 2026-12-11. Version numbers are those shown in the sources on that date. Where a claim comes from general knowledge and not a fetched source, it is placed under Inferences or Gaps and labelled.

Repo facts used below come from reading the local tree on 2026-12-11, not from the web:
- There is no `pyproject.toml`. Dependencies are in `requirements.txt` (fastapi, uvicorn, pydantic, duckdb>=1.0,<2.0, pandas>=2.2,<3.0, httpx, jsonschema). `requirements.lock` is a `pip freeze` with no hashes. Its header says it was "Resolved ... (Python 3.14.10)", but the CI target is 3.12.
- The client uses `next` 15.5.29 and `react` 18.3.1. `next.config.mjs` has `redirects()` (`/` to `/jobs`). The routes are `/jobs`, `/jobs/new`, `/jobs/[jobId]` (a `"use client"` page that reads `useParams()`), and `/compare`.
- The API routes have no prefix: `/health`, `/models`, `/evaluation-jobs/...`. So `/evaluation-jobs` and the UI's `/jobs` do not collide.
- `client-app/lib/apiClient.ts`: `API_BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000")`. An empty string is falsy, so a same-origin build cannot be produced by setting the variable to `""`. See the MVP section.
- Outbound LLM calls use `httpx.Client(...)` in `runner/ollama_client.py` and `runner/openai_compatible_client.py`. DuckDB is used through `duckdb.connect(...)`. No `INSTALL`/`LOAD` of DuckDB extensions was found in `src/`.

## Python distribution: wheels with bundled UI, entry points, pipx/uv tool/uvx, zipapps, single binaries

### Takeaway
A normal wheel that contains the prebuilt UI as package data and exposes a `console_scripts` entry point is the simplest format with the widest support, and it is how Phoenix ships its UI. Install it with `pip`, `pipx`, or `uv tool install`. Single-file binaries (PyInstaller/Nuitka) remove the need for Python on the target, but they must be built per OS and architecture and bring size and startup trade-offs. Zipapps (shiv/pex) still need a Python on the target.

### Cited Findings
- Arize Phoenix builds with `hatchling.build`. `[tool.hatch.build.targets.wheel]` sets `packages = ["src/phoenix"]` and an `artifacts` list that includes `src/phoenix/server/static` (the built UI), `src/phoenix/db/migrations`, and a JSON manifest. The sdist target has the same artifacts. — [Phoenix pyproject.toml](https://github.com/Arize-ai/phoenix/blob/main/pyproject.toml)
- Phoenix's frontend is built with Vite/pnpm, and the output is collected into the package tree before the wheel is finalized. Wheels are checked with `check-wheel-contents` before upload. — [DeepWiki: Phoenix release management](https://deepwiki.com/Arize-ai/phoenix/6.4-release-management) (secondary source)
- Hatch `artifacts` are meant for files that VCS ignores, such as build outputs, and `exclude` does not apply to them. — [Hatch build config](https://hatch.pypa.io/1.9/config/build/)
- Pitfall: `artifacts` only picks up files that already exist. If the UI was not built, the wheel is produced silently without it. `force-include` fails the build when the path is missing. The IBM docling-pipelines PR switched to that for this reason. — [IBM/docling-pipelines PR #125](https://github.com/IBM/docling-pipelines/pull/125); see also [hatch issue #1946](https://github.com/pypa/hatch/issues/1946)
- Several arize-phoenix releases on PyPI were yanked with the reason "broken ui". The source does not state the cause. — [arize-phoenix on PyPI](https://pypi.org/project/arize-phoenix/20.20.0/)
- Phoenix issue #18075: the publish job failed `check-wheel-contents` W002 (duplicate files) because files in the wheel artifacts list were duplicated. This shows that wheel-content linting catches real packaging bugs. — [Phoenix issue #18075](https://github.com/Arize-ai/phoenix/issues/18075)
- `uvx` is an alias of `uv tool run`. It runs a tool in a temporary, cached environment. `uv tool install` creates a persistent, isolated venv, and its executables are symlinked (Unix) or copied (Windows) into a bin directory that must be on `PATH` (`uv tool update-shell`). uv recommends `uv tool install` when other programs need the tool, for example in Docker images. — [uv: Tools](https://docs.astral.sh/uv/concepts/tools/)
- From uv 0.8, uv's derived Docker images set `UV_TOOL_BIN_DIR=/usr/local/bin`, so `uv tool install` works for the default user. — [uv Docker guide](https://docs.astral.sh/uv/guides/integration/docker/)
- Single binaries, measured on a pandas script (runcell benchmark): Nuitka onefile 22.6 MB vs PyInstaller onefile 35.9 MB. Nuitka folder builds took 75 s vs 14 s, and the standalone folder was 100 MB vs 81 MB. The benchmark recommends Nuitka onefile when size matters and PyInstaller when build time matters. — [runcell.dev benchmark](https://www.runcell.dev/blog/pyinstaller-vs-nuitka-benchmark)
  - Conflicting data: a September 2026 test on a non-pandas app with PyInstaller 6.22.2 found PyInstaller onefile at 11.4 MiB vs Nuitka at 35.6 MiB. PyInstaller onefile started 4.2x slower than onedir because it unpacks to a temp directory on every launch. — [pistack.xyz comparison](https://www.pistack.xyz/posts/2026-09-10-python-executable-packaging-pyinstaller-nuitka-cxfreeze-comparison/)
  - An older guide puts pandas apps under PyInstaller at "70MB+". — [copyprogramming guide](https://copyprogramming.com/howto/reduce-pyinstaller-executable-size)
- For NumPy/pandas/SciPy, PyInstaller bundles the C extensions without changes. Nuitka often needs `--include-package` flags or plugins. — [Thought Parameters 2026](https://blog.thoughtparameters.com/post/nuitka_vs_pyinstaller_python_packaging/); [DataCamp](https://www.datacamp.com/tutorial/two-simple-methods-to-convert-a-python-file-to-an-exe-file)
- Current versions as of late November 2026: PyInstaller 6.22.3 (September 2026) and Nuitka 4.3.5 (November 2026). — [pistack.xyz](https://www.pistack.xyz/posts/2026-09-10-python-executable-packaging-pyinstaller-nuitka-cxfreeze-comparison/) (aggregated in search; treat as approximate)
- shiv and pex build zipapps, not standalone executables, so they need Python on the target machine. One project dismissed them for that reason. — [Kometa Quickstart issue #1332](https://github.com/Kometa-Team/Quickstart/issues/1332)

### Inferences
- For this project, a hatchling wheel that uses `force-include` (not `artifacts`) to place `client-app/out` at `llm_reliability_analytics/_ui` is the best fit: the build fails loudly if the UI is missing. At runtime, locate the files with `importlib.resources.files("llm_reliability_analytics") / "_ui"`. This works for a normal wheel install, which unpacks to the filesystem. StaticFiles needs a real directory, so a zipapp would need extraction (shiv extracts by default).
- Add a `[project.scripts]` entry such as `llm-reliability = "llm_reliability_analytics.cli:main"` whose `serve` subcommand runs `uvicorn.run(app, host="127.0.0.1", port=...)`. One process, one port.
- Ship a PyInstaller/Nuitka binary only if a customer cannot get any Python 3.12. Otherwise it multiplies the release matrix (Linux x86_64/arm64, macOS arm64, Windows x86_64) and still needs code signing on macOS and Windows.
- From general knowledge, not fetched this session: python-build-standalone is the relocatable CPython that uv uses for `uv python install`, so it can serve as a "bring your own interpreter" tarball inside an offline bundle. PEP 723 inline script metadata (`# /// script`) suits single-file helper scripts run with `uv run`, not a multi-module app with a bundled UI.

### Gaps
- No fetched source confirmed MLflow's or JupyterLab's wheel layout for the bundled UI. From memory, MLflow ships `mlflow/server/js/build` inside the wheel, and JupyterLab ships static assets via shared-data. Verify before citing.
- No size figures for pex or shiv with pandas and duckdb. Size will be dominated by the numpy, pandas, and duckdb wheels.
- No fetched source documents python-build-standalone or PEP 723 this session.

## Offline installs: wheelhouses, uv/pip offline flags, mirrors, native deps, hashed lockfiles

### Takeaway
Build one wheelhouse per target platform on a connected machine with `pip download --only-binary=:all: --platform ... --python-version 3.12`, ship it, and install with `pip install --no-index --find-links <dir> --require-hashes -r requirements.txt`. uv has equivalent flags (`--offline`, `--no-index`, `--find-links`, `--python-platform`). DuckDB and pandas ship binary wheels for the main platforms, but per-version gaps exist (for example, Linux arm64 glibc floors), so check each target triple.

### Cited Findings
- `pip download` resolves like `pip install` but saves the files. `--platform`, `--python-version`, `--implementation`, and `--abi` fetch for a different target, and "`--only-binary=:all:` or `--no-deps` is required when using any of these options". Specify all four when you specify any. The downloaded directory is then used with `pip install --find-links` for offline installs, as in `--no-index --find-links=/tmp/wheelhouse`. Docs version: pip 26.3.1. — [pip download](https://pip.pypa.io/en/stable/cli/pip_download/)
- uv flags: `--offline` ("Disable network access", env `UV_OFFLINE`; only cached and local files are used), `--no-index` (ignore the registry and use `--find-links`/direct URLs), `--find-links`/`-f` (env `UV_FIND_LINKS`), and `--default-index` (env `UV_DEFAULT_INDEX`). `--index-url` is deprecated in favour of `--default-index`. Also `--no-build` (`UV_NO_BUILD`) and `--python-platform`, which accepts targets such as `x86_64-manylinux_2_28`, `aarch64-apple-darwin`, and `x86_64-pc-windows-msvc`. — [uv CLI reference](https://docs.astral.sh/uv/reference/cli/)
- uv enforces `--only-binary :all:` for direct-URL dependencies too, unlike pip, except where the name cannot be inferred. — [uv pip compatibility](https://docs.astral.sh/uv/pip/compatibility/)
- `uv export` supports `--format requirements.txt`, `pylock.toml`, and `cyclonedx1.5`, with `--output-file`. CycloneDX export is a preview feature. — [uv export](https://docs.astral.sh/uv/concepts/projects/export/)
- In the uv Docker guide, `uv sync --locked` asserts that `uv.lock` is current, and `--frozen` skips that check. — [uv Docker guide](https://docs.astral.sh/uv/guides/integration/docker/)
- DuckDB wheels:
  - 1.4.0 Linux arm64 wheels are tagged `manylinux_2_27_aarch64.manylinux_2_28_aarch64`. — [duckdb 1.4.0 on PyPI](https://pypi.org/project/duckdb/1.4.0/)
  - A user reported that 1.4.3/1.4.4 have no `manylinux2014_aarch64` wheels, which blocks older-glibc arm64 hosts. — [duckdb-python issue #301](https://github.com/duckdb/duckdb-python/issues/301)
  - DuckDB 1.4.3 LTS (December 9, 2025) added beta Windows arm64 Python wheels for Python 3.11+. — [DuckDB 1.4.3 announcement](https://duckdb.org/2025/12/09/announcing-duckdb-143)
  - 2.0.1 dev builds (October 2026) list macOS universal2/x86-64/arm64, Linux glibc x86-64/arm64, and Windows x86-64/arm64 wheels, including cp312 abi3, and no musllinux. — [duckdb 2.0.1.dev on PyPI](https://pypi.org/project/duckdb/2.0.1.dev2610211350/)
  - Older 0.9.x/0.10.x releases shipped `musllinux_1_1_x86_64`. — [duckdb 0.10.1 on PyPI](https://pypi.org/project/duckdb/0.10.1/)
- DuckDB extensions are a separate network dependency. Plain `INSTALL httpfs;` pulls from the `core` repository, `http://extensions.duckdb.org`. Installed extensions are cached under `~/.duckdb/extensions/<duckdb_version>/<platform_name>/`. `custom_extension_repository` and `INSTALL x FROM '<url>'` change the source. In DuckDB 2.0, `extension_directory` is deprecated in favour of `extension_directories` (a list), which the docs call useful for air-gapped environments. Core extensions are also published as Python packages (`duckdb-core-ext-<name>`). — [DuckDB 2.0: Installing extensions](https://duckdb.org/docs/2.0/extensions/installing_extensions.html)
- Internal mirrors: no first-party docs for devpi, Artifactory, Nexus, or bandersnatch were fetched. See Gaps. uv's `--default-index`/`UV_DEFAULT_INDEX` and pip's `--index-url` are the knobs for pointing at one. — [uv CLI reference](https://docs.astral.sh/uv/reference/cli/)

### Inferences
- The project pins `duckdb>=1.0,<2.0`, but DuckDB 2.x exists by late 2026. Before freezing the wheelhouse, decide whether to stay on 1.4 LTS. Extension-directory settings also differ between 1.x and 2.0.
- The current `requirements.lock` was frozen on Python 3.14 and has no hashes. For an offline bundle targeting 3.12, regenerate it for 3.12 with hashes, for example `uv pip compile requirements.txt --python-version 3.12 --generate-hashes -o requirements.lock` or `pip-compile --generate-hashes`. Moving to `pyproject.toml` with `uv lock` plus `uv export --format requirements.txt` gives one lock for both the wheel and the offline bundle. Hashes per wheel per platform let `pip install --require-hashes` detect tampering in transit, which security reviewers value.
- The project uses no DuckDB extensions today, so it needs no extension download. Defensively, if JSON/Parquet functions are ever used, vendor the extension files into the bundle or install the `duckdb-core-ext-*` wheels, and disable autoinstall. (The exact autoinstall setting names were not confirmed this session.)
- Per-platform wheelhouse command pattern (connected build machine, one run per target):
  `pip download -r requirements.lock --only-binary=:all: --platform manylinux_2_28_x86_64 --python-version 3.12 --implementation cp --abi cp312 -d wheelhouse/linux-x86_64`
  Repeat for `macosx_11_0_arm64`, `win_amd64`, and `manylinux_2_28_aarch64`. Then add the project's own wheel (pure-Python, `py3-none-any`, because the UI is static files) to each folder.

### Gaps
- No primary docs fetched for devpi, Artifactory/Nexus PyPI proxies, or bandersnatch.
- Not confirmed whether DuckDB 1.4.x ships musllinux wheels. This matters only for Alpine images.
- Not confirmed this session: the exact `uv pip compile --generate-hashes` flag text and DuckDB's `autoinstall_known_extensions`/`autoload_known_extensions` settings. The uv and DuckDB pages fetched were truncated or did not cover them.

## Containers: save/load, slim or distroless, non-root, internal registries, SBOMs and signing

### Takeaway
For air-gapped sites, ship the image as a `docker save` tarball (plus its digest), the CycloneDX SBOM, and a cosign signature or attestation. The customer runs `docker load` and pushes the image to their Harbor or Artifactory registry. Build with uv in a multi-stage Dockerfile and copy only the `.venv` into a slim runtime image.

### Cited Findings
- uv Dockerfile patterns:
  - Copy the binary with `COPY --from=ghcr.io/astral-sh/uv:<pinned> /uv /uvx /bin/`, and pin the tag or digest.
  - Set `UV_COMPILE_BYTECODE=1`, `UV_LINK_MODE=copy`, and `UV_NO_DEV=1`.
  - Install dependencies first with `uv sync --frozen --no-install-project`, then `uv sync --locked`.
  - In a multi-stage build, run `uv sync --locked --no-editable` in the builder and `COPY --from=builder /app/.venv /app/.venv` in the final stage, then `CMD ["/app/.venv/bin/<script>"]`.
  - `ghcr.io/astral-sh/uv` itself is a distroless image that only holds the binaries.
  - The guide does not cover running as a non-root user.
  — [uv Docker guide](https://docs.astral.sh/uv/guides/integration/docker/)
- Air-gapped image transfer as practised for Open WebUI: `docker pull ...`, `docker save ... -o images/open-webui.tar`, then `docker load -i` on the isolated host. — [localaimaster air-gapped guide](https://localaimaster.com/blog/air-gapped-ai-deployment) (third-party)
- SBOM and signing workflow:
  - Generate with `syft <image> -o cyclonedx-json=sbom.cdx.json` and optionally scan with `grype sbom:sbom.cdx.json --fail-on high`.
  - Sign with `cosign sign <image>@<digest>`, attest with `cosign attest --type cyclonedx --predicate sbom.cdx.json <image>@<digest>`, and verify with `cosign verify-attestation --type cyclonedx`.
  - `--type cyclonedx` maps to the predicate type `https://cyclonedx.org/bom`.
  - `cosign attach sbom` is deprecated and was unsigned by default, so use attestations.
  - Key-based signing (`--key cosign.key` / `--key cosign.pub`) is the alternative to keyless OIDC.
  — [codingprotocols](https://codingprotocols.com/blog/sbom-container-syft-grype-attestations); [systemshardening](https://www.systemshardening.com/articles/cicd/sbom-generation-consumption/); [dev.to cosign SBOM attestation](https://dev.to/oleksandr_kuryzhev_42873f/cosign-sbom-attestation-for-every-image-in-ci-54b) (secondary sources; cite the Sigstore/Anchore docs in the final report if possible)
- Versions noted in one 2026 guide: Syft 1.57 and cosign v3.1.4. — [shattered.io SBOM tutorial](https://shattered.io/sbom-tutorial-syft-grype-cosign-12-steps-2026/) (secondary)
- `uv export --format cyclonedx1.5` can also emit a Python-dependency SBOM without an image (preview). — [uv export](https://docs.astral.sh/uv/concepts/projects/export/)

### Inferences
- For air-gapped customers, prefer key-based cosign signing over keyless. Keyless verification normally checks a transparency log and the Fulcio roots online, which an air-gapped verifier cannot reach. Ship `cosign.pub` with the release, and also publish the SBOM as a plain file next to the tarball.
- Suggested runtime base: `python:3.12-slim` (glibc, so manylinux wheels for duckdb, pandas, and numpy work) with `USER 10001`, a writable volume for the DuckDB file, and `EXPOSE 8000`. Avoid Alpine (musl), given the musllinux wheel uncertainty. Distroless Python images are possible, but harder to debug, and their Python version must match the copied `.venv`.
- Podman can `podman load -i` the same `docker save` tarball, and it runs rootless by default. This comes from general knowledge, not a fetched source.

### Gaps
- No fetched first-party docs for Harbor, Artifactory Docker registries, Podman rootless, or distroless Python images.
- No fetched first-party cosign doc on offline (`--offline`, `--insecure-ignore-tlog`) verification. Confirm before recommending exact flags.

## Serving a static SPA from FastAPI; Next.js `output: 'export'` constraints vs Vite

### Takeaway
FastAPI now has a first-class `app.frontend("/", directory=..., fallback=...)` that serves a static build with SPA fallback, and API path operations always take precedence. Older FastAPI versions need `StaticFiles(html=True)` plus a 404 to `index.html` subclass. Next.js static export works for this client, but `redirects()` must be removed, and the dynamic route `/jobs/[jobId]` needs either `generateStaticParams` or a rewrite to a query-string route.

### Cited Findings
- `app.frontend("/", directory="dist")` serves static build output. It "does not run server-side rendering".
  - `fallback` values:
    - `"auto"` (default): uses `404.html` if it exists, otherwise `index.html`.
    - `"index.html"`: client-side routing. Applies only to GET/HEAD requests that accept `text/html`.
    - `"404.html"`: serves that file with status 404.
    - `None`: a plain 404.
  - Missing JS, CSS, and images still return 404. POST/PUT to fallback-only paths return 404.
  - `check_dir="auto"` errors at startup when the directory is missing, except in development.
  - "FastAPI checks path operations first... If you also have a FastAPI path operation, the path operation wins."
  - Middleware and dependencies apply to frontend responses.
  — [FastAPI: Frontend](https://fastapi.tiangolo.com/tutorial/frontend/)
- The FastAPI docs page does not state when `app.frontend()` arrived or anything about cache headers. A blog post attributes it to FastAPI 0.138.0. The latest release on the release-notes page was 0.167.0 (2026-12-10). — [FastAPI release notes](https://fastapi.tiangolo.com/release-notes/); [umesh-malik blog](https://umesh-malik.com/blog/fastapi-spa-app-frontend-explained) (secondary, version unverified)
- `StaticFiles(html=True)` only serves `index.html` for directory requests, and a literal `404.html` at the root for misses. It does not fall back to `index.html` for unknown client routes. The usual fix subclasses `StaticFiles` and catches the 404 in `get_response`, mounted after the API routes. — [FastAPI issue #130](https://github.com/fastapi/fastapi/issues/130); [swedeb-api issue #334](https://github.com/humlab-swedeb/swedeb-api/issues/334)
- Next.js static export (docs updated 2026-12-02): enable it with `output: 'export'`. The `out/` directory holds the HTML, CSS, and JS. `trailingSlash: true` emits `/me/index.html` instead of `/me.html`.
  - Unsupported: dynamic routes with `dynamicParams: true` or without `generateStaticParams()`, Route Handlers that rely on Request, cookies, rewrites, redirects, headers, proxy, ISR, image optimization with the default loader, draft mode, server actions, and intercepting routes.
  - Cache Components and Partial Prefetching must be disabled.
  - Client components are prerendered at build time, so `window` and `localStorage` must be accessed inside `useEffect`.
  - For `/blog/[id]`, the export emits one HTML file per param (`/out/blog/post-1.html`), and the docs show nginx `try_files $uri $uri.html $uri/ =404`.
  - Since v14.0.0, `next export` is removed in favour of `output: 'export'`.
  — [Next.js static exports guide](https://nextjs.org/docs/app/guides/static-exports)
- Next.js `next/image` with static export needs `images.loader: 'custom'` (or the unoptimized setting). — [Next.js static exports guide](https://nextjs.org/docs/app/guides/static-exports)

### Inferences
- Changes this client would need for `output: 'export'`:
  1. Delete `redirects()` from `next.config.mjs` and serve `/` to `/jobs/` from FastAPI with a path operation, which wins over `app.frontend`: `@app.get("/", include_in_schema=False) def root(): return RedirectResponse("/jobs/")`. Alternatively, add an `app/page.tsx` client component that calls `router.replace("/jobs")`.
  2. `/jobs/[jobId]` cannot be enumerated at build time. The lowest-risk change is to make the detail page `/jobs/detail?id=<jobId>` (or `/job?id=`) using `useSearchParams()` inside a `<Suspense>` boundary. A placeholder `generateStaticParams` returning `[{ jobId: "_" }]` plus a FastAPI fallback that serves `jobs/_/index.html` for any `/jobs/<id>` might work, but whether `useParams()` then shows the real URL segment or the placeholder after hydration is unverified (see Gaps). Also, `generateStaticParams` cannot be exported from a `"use client"` file, so it would need a server `page.tsx` wrapper.
  3. Set `trailingSlash: true` so every route becomes `dir/index.html`, which both `app.frontend` and `StaticFiles(html=True)` resolve without extra rewrites.
  4. Make API calls same-origin. Change `apiClient.ts` to `process.env.NEXT_PUBLIC_API_BASE_URL ?? ""`, because `||` treats `""` as missing and falls back to `http://localhost:8000`. CORS middleware is then unnecessary in packaged mode.
  5. Optional hardening: move the API under `/api` so that an HTML GET to an unknown API path can never be answered by the SPA fallback. Today the prefixes `/evaluation-jobs` and `/jobs` are distinct, and path operations win anyway.
- Cache headers: Next's `/_next/static/*` files are content-hashed, so `Cache-Control: public, max-age=31536000, immutable` is safe for them, while `*.html` should be `no-cache`. `app.frontend` does not document cache headers, so add a small middleware keyed on the path prefix if you want this. For a local single-user tool this is optional.
- Vite+React SPA would avoid the Next export constraints entirely: no per-route HTML, a single `index.html` fallback, and runtime params in the router. But migrating is a larger change than the four edits above. Keep Next.js with export for the MVP.

### Gaps
- `useParams()` behaviour with a placeholder `generateStaticParams` under a server-side rewrite was not verified against a Next.js source.
- The `app.frontend()` introduction version is not confirmed from FastAPI's own release notes, which were truncated. Pin `fastapi>=<version that has frontend>` only after checking. Otherwise use the `StaticFiles` subclass, which works on the current pin `fastapi>=0.110`.

## Similar tools shipped this way, and their offline and telemetry behaviour

### Takeaway
Python LLM and ML tools (Phoenix, MLflow, Langflow, Open WebUI) ship the prebuilt JS UI inside the Python package or image and serve it from the same process. Their recurring enterprise friction is telemetry and startup network calls, not packaging. promptfoo (npm) shows the risk: opt-out flags that do not cover the web UI.

### Cited Findings
- Phoenix wheel bundles `src/phoenix/server/static` via hatch artifacts (see the first section). — [Phoenix pyproject.toml](https://github.com/Arize-ai/phoenix/blob/main/pyproject.toml)
- MLflow (open source) collects telemetry unless `MLFLOW_DISABLE_TELEMETRY=true` or `DO_NOT_TRACK=true` is set. Organizations can also block `mlflow-telemetry.io`. From 3.8.0, UI interaction telemetry is also collected, and the same env vars disable it when set before starting the server. — [MLflow usage tracking](https://mlflow.org/docs/latest/community/usage-tracking/)
- MLflow bug: `DO_NOT_TRACK` was only honoured as `"true"`, not `"1"`. The PR fixing it was opened; the release is unclear. — [mlflow issue #27471](https://github.com/mlflow/mlflow/issues/27471); [PR #27472](https://github.com/mlflow/mlflow/pull/27472)
- MLflow bug: the UI telemetry banner still appeared with `MLFLOW_DISABLE_TELEMETRY=true` (fix linked October 2026). — [mlflow issue #26693](https://github.com/mlflow/mlflow/issues/26693)
- Langflow honours `DO_NOT_TRACK=True`. Older versions failed to start without internet because of a startup telemetry call. — [Langflow telemetry docs](https://docs.langflow.org/contributing-telemetry); [langflow issue #3477](https://github.com/langflow-ai/langflow/issues/3477)
- A later Langflow PR removed Scarf analytics entirely and kept `DO_NOT_TRACK`/`LANGFLOW_DO_NOT_TRACK` as no-ops. — [langflow PR #15583](https://github.com/langflow-ai/langflow/pull/15583)
- Open WebUI: `OFFLINE_MODE=true` sets `HF_HUB_OFFLINE=1`, disables the version check, hides search providers that hit catalog.openwebui.com, and forces the `*_AUTO_UPDATE` flags to false.
  - Models must be pre-cached first, or document upload fails later.
  - The hardening guide says offline mode only covers Open WebUI's own calls. A true air gap needs network isolation.
  — [Open WebUI offline mode](https://docs.openwebui.com/tutorials/maintenance/offline-mode/); [Open WebUI hardening](https://docs.openwebui.com/getting-started/advanced-topics/hardening/)
- promptfoo collects telemetry by default. `PROMPTFOO_DISABLE_TELEMETRY=1` turns it off, and the FAQ's offline set also includes `PROMPTFOO_DISABLE_UPDATE=1`, `PROMPTFOO_DISABLE_REMOTE_GENERATION=true`, and `PROMPTFOO_DISABLE_SHARING=1`. — [promptfoo telemetry](https://www.promptfoo.dev/docs/configuration/telemetry/); [promptfoo FAQ](https://www.promptfoo.dev/docs/faq/)
- promptfoo bug: `promptfoo view` still initializes PostHog and sends analytics to `a.promptfoo.app` with telemetry disabled. — [promptfoo issue #12746](https://github.com/promptfoo/promptfoo/issues/12746)
- A proposed `PROMPTFOO_NO_NETWORK` kill switch notes that air-gapped runs still try `r.promptfoo.app`. Merge status is unknown. — [promptfoo PR #11833](https://github.com/promptfoo/promptfoo/pull/11833)

### Inferences
- These are differentiation opportunities for this tool: no telemetry code at all (stronger than an opt-out), no startup network calls, no fonts or scripts loaded from CDNs in the exported UI, and a documented, testable "no egress except configured LLM endpoints" claim. Check the Next build for `next/font/google` usage, which downloads fonts at build time but self-hosts them, so the output stays offline-safe. The project's own clients only call the configured Ollama or OpenAI-compatible base URLs.

### Gaps
- Not fetched: how MLflow and JupyterLab physically bundle their UI in the wheel, or what Phoenix's telemetry env var is (from memory `PHOENIX_TELEMETRY_ENABLED`; unverified).

## Enterprise security review: telemetry, proxies, corporate CAs, Windows, licences

### Takeaway
Reviewers expect three things: no phone-home by default, correct behaviour behind an authenticating TLS-intercepting proxy (env proxies plus a corporate root CA), and an SBOM with licences. httpx already honours `HTTPS_PROXY`/`NO_PROXY` and `SSL_CERT_FILE`/`SSL_CERT_DIR` by default. Adding `truststore` lets it use the OS trust store, which is how pip handles corporate CAs since 24.2.

### Cited Findings
- httpx honours `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`, and `SSL_CERT_DIR` by default. `trust_env=False` disables this. — [httpx environment variables](https://www.python-httpx.org/environment_variables/)
- truststore 0.10.5 exposes the native trust store (macOS Security framework, Windows CryptoAPI, Linux OpenSSL) as an `ssl.SSLContext`. It requires Python 3.10 or later. `truststore.inject_into_ssl()` is for applications only ("must not be used by libraries"), and it must be called as early as possible. Libraries should pass `truststore.SSLContext(...)` directly. — [truststore docs](https://truststore.readthedocs.io/en/latest/)
- pip uses system certificates via truststore alongside certifi starting with pip 24.2. `--use-deprecated=legacy-certs` opts out. `--cert`/`PIP_CERT`, `REQUESTS_CA_BUNDLE`, or `CURL_CA_BUNDLE` select a custom bundle. — [pip HTTPS certificates](https://pip.pypa.io/en/stable/topics/https-certificates/)
- uv uses bundled Mozilla roots by default, and `--system-certs`/`UV_SYSTEM_CERTS` loads the platform store. The fetched reference showed `--system-certs`, not the older `--native-tls`. — [uv CLI reference](https://docs.astral.sh/uv/reference/cli/)
- `DO_NOT_TRACK` is a de facto convention, honoured, with bugs, by MLflow and Langflow (see the previous section). — [MLflow usage tracking](https://mlflow.org/docs/latest/community/usage-tracking/); [Langflow telemetry](https://docs.langflow.org/contributing-telemetry)

### Inferences
- Minimal code change: build one `ssl.SSLContext` at client construction, `ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)`, and pass `verify=ctx` to the two `httpx.Client(...)` calls. Keep `SSL_CERT_FILE` as the explicit override. This avoids `inject_into_ssl()` side effects and makes Windows and macOS corporate roots work with no customer configuration. Do not add a `--insecure` or `verify=False` switch; that simplification would cross the trust-boundary rule in AGENTS.md.
- Bind to `127.0.0.1` by default. Require an explicit `--host 0.0.0.0` to expose the server, and document that there is no auth in the MVP.
- Windows: everything in the dependency set has win_amd64 wheels (DuckDB is confirmed above). The CLI should avoid POSIX-only paths. Store data in a per-user app-data directory or under `--data-dir`, not the install directory.
- Licence scanning: the CycloneDX SBOM from syft or `uv export --format cyclonedx1.5` carries licence fields. The Next build's npm dependencies are bundled JS, so produce a separate npm SBOM or licence report for the UI (for example, `npx @cyclonedx/cyclonedx-npm`) because they ship inside the wheel. This tool was not verified this session.

### Gaps
- No fetched source on corporate expectations for licence-scan tooling (FOSSA, Black Duck, ORT) or on the `cyclonedx-npm` CLI.
- Not verified that httpx's default CA store is certifi in the currently installed version.

## Recommended MVP packaging approach and offline install procedure for this tool

### Takeaway
Ship one pure-Python wheel, `llm-reliability-analytics-<ver>-py3-none-any.whl`, that contains the Next.js static export, plus per-platform wheelhouses with a hashed lock, plus an optional `docker save` image with SBOM and cosign signature. One command (`llm-reliability serve`) starts uvicorn on one port and serves both the API and the UI.

### Cited Findings
- Wheel-with-bundled-UI precedent: Phoenix hatch artifacts. — [Phoenix pyproject.toml](https://github.com/Arize-ai/phoenix/blob/main/pyproject.toml)
- Fail-loud inclusion: `force-include` errors if the path is missing. — [docling-pipelines PR #125](https://github.com/IBM/docling-pipelines/pull/125)
- Serving with `app.frontend(..., fallback="index.html")`, where path operations win. — [FastAPI: Frontend](https://fastapi.tiangolo.com/tutorial/frontend/)
- Next export constraints (no redirects; dynamic routes need `generateStaticParams`). — [Next.js static exports](https://nextjs.org/docs/app/guides/static-exports)
- Offline pip and uv flags. — [pip download](https://pip.pypa.io/en/stable/cli/pip_download/); [uv CLI](https://docs.astral.sh/uv/reference/cli/)
- Image, SBOM, and signing commands. — [uv Docker guide](https://docs.astral.sh/uv/guides/integration/docker/); [codingprotocols](https://codingprotocols.com/blog/sbom-container-syft-grype-attestations)

### Inferences
The concrete plan below is synthesized from the findings above and has not been executed.

**Build (connected CI machine):**
1. Client: in `next.config.mjs`, set `output: 'export'` and `trailingSlash: true`, and remove `redirects()`. Rework `/jobs/[jobId]` (query-string route recommended). Fix `NEXT_PUBLIC_API_BASE_URL ?? ""`. Run `NEXT_PUBLIC_API_BASE_URL= npm ci && npm run build`, which produces `client-app/out/`.
2. Python: add `pyproject.toml`:
   - `[build-system] requires=["hatchling"]`
   - `[project] requires-python=">=3.12"`, with dependencies copied from `requirements.txt`
   - `[project.scripts] llm-reliability = "llm_reliability_analytics.cli:main"`
   - `[tool.hatch.build.targets.wheel.force-include] "client-app/out" = "llm_reliability_analytics/_ui"`
3. Server: if `_ui` exists (`importlib.resources.files(__package__) / "_ui"`), call `app.frontend("/", directory=str(ui_dir), fallback="index.html")`, or use the StaticFiles 404-fallback subclass on older FastAPI. Add a `GET /` redirect to `/jobs/` and default to `127.0.0.1:8000`.
4. Build and check: `uv build`, then `check-wheel-contents dist/*.whl` (or unzip and assert `_ui/index.html`). The runnable check: `pytest` test(s) that GET `/jobs/` (expect HTML) and `/health` (expect JSON) through `TestClient`.
5. Lock: `uv lock`, then `uv export --format requirements.txt --no-emit-project -o requirements.lock`. Check that this includes hashes; if not, use `uv pip compile --generate-hashes --python-version 3.12`.
6. Wheelhouse per target: `pip download -r requirements.lock --only-binary=:all: --platform <tag> --python-version 3.12 --implementation cp --abi cp312 -d wheelhouse/<target>` for `manylinux_2_28_x86_64`, `manylinux_2_28_aarch64`, `macosx_11_0_arm64`, and `win_amd64`. Copy the project wheel into each.
7. Bundle: `llm-reliability-<ver>-<target>.tar.gz` (or `.zip` for Windows) containing the wheelhouse, `requirements.lock`, `SHA256SUMS`, the CycloneDX SBOM, licence notices (Python plus npm), and an `INSTALL.md`.
8. Image (optional): multi-stage uv Dockerfile on `python:3.12-slim`, running as a non-root `USER`. Then `syft` produces the SBOM, `cosign sign --key` and `cosign attest --type cyclonedx` sign and attest it, and `docker save -o llm-reliability-<ver>.tar`.

**Install (air-gapped host with Python 3.12):**
```
sha256sum -c SHA256SUMS
python3.12 -m venv /opt/llm-reliability && . /opt/llm-reliability/bin/activate   # Windows: py -3.12 -m venv ... ; .\Scripts\activate
pip install --no-index --find-links ./wheelhouse --require-hashes -r requirements.lock
pip install --no-index --find-links ./wheelhouse --no-deps llm_reliability_analytics-<ver>-py3-none-any.whl
llm-reliability serve --host 127.0.0.1 --port 8000 --data-dir /var/lib/llm-reliability
```
- With uv on the host: `uv venv -p 3.12 && uv pip install --offline --no-index --find-links ./wheelhouse -r requirements.lock` (or `uv tool install --offline --no-index --find-links ./wheelhouse llm-reliability-analytics`).
- If no Python 3.12 is available, bundle a python-build-standalone tarball (unverified this session), or use the container.
- Container route: `docker load -i llm-reliability-<ver>.tar`, then `cosign verify --key cosign.pub <image>` against the internal registry after `docker tag` and `docker push` to Harbor or Artifactory. Then `docker run -p 127.0.0.1:8000:8000 -v llm-data:/data <image>`.

**Ponytail-style simplifications to mark in code:**
- No auth and a localhost bind. Ceiling: single user. Upgrade path: reverse proxy with SSO.
- No cache-header tuning. Ceiling: re-downloads on a LAN, which is negligible. Upgrade path: middleware for `/_next/static`.
- No single-file binary. Ceiling: needs Python 3.12 or Docker. Upgrade path: PyInstaller onedir per OS.

### Gaps
- `uv tool install` offline flags were not confirmed on the `uv tool install` reference section, which was truncated. Verify `--offline`/`--find-links` support there before documenting it to customers.
- `uv export` default hash behaviour was not confirmed from the fetched page.
- The `useParams` placeholder approach is unverified; prefer the query-string route.
