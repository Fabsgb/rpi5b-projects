# Copilot instructions for rpi5b-projects

## Project shape

This is a collection of standalone Python and shell automation scripts, not a packaged application. The main entrypoints are top-level executable files. `my-libs/` is a loose shared Python utility library imported directly with `PYTHONPATH=./my-libs`, not a formal package.

Each script owns its dependencies, CLI arguments, environment variables, and side effects. It is Linux/Raspberry Pi-oriented, and some scripts require Docker, root privileges, systemd, network access, Camoufox/Playwright, or external services.

## Build, test, and lint commands

There is no repo-wide build system, dependency manifest, linter configuration, or test runner configuration.

For a local environment matching CI, copy `.env.example` to `.env` and install the CI Python dependencies:

- Setup: `cp .env.example .env`
- Dependencies: `python3 -m pip install requests beautifulsoup4 python-dotenv colorama playwright camoufox fuzzy-match sympy fastapi httpx pyserial uvicorn pillow`
- Pyright: `npm install --global pyright`

Tests use the standard-library `unittest` framework. From the repository root:

- Run the complete local test suite: `PYTHONPATH=./my-libs python3 -m unittest tests.test_health_checks tests.test_image_workflows`
- Run one test module: `PYTHONPATH=./my-libs python3 -m unittest tests.test_health_checks`
- Run one test case: `PYTHONPATH=./my-libs python3 -m unittest tests.test_image_workflows.ImageWorkflowChecks.test_image_generator_writes_images_and_info_with_upscale_preview_toggles`
- Check shell syntax: `bash -n monitor_swap.sh update_time.sh && sh -n send_email.sh`
- Compile-check all Python sources: `python3 -m compileall -q .`

`tests/test_live_image_generation.py` launches the real browser workflow and external target. It is intentionally separate from the local suite and should run only after reviewing proxy, `.env`, and target configuration: `PYTHONPATH=./my-libs python3 -m unittest tests.test_live_image_generation`.
`tests/test_real_generation.py` is another live/integration test that expects a working browser, proxy, and real generation environment; do not include it in default mocked checks.

When dependencies are missing, add only the dependency required by the script being changed; there is no repo-wide lockfile or package manifest.

Use direct entrypoint help for CLI smoke checks:

- `PYTHONPATH=./my-libs python3 ./crawl.py --help`
- `PYTHONPATH=./my-libs python3 ./image_generator.py --help`
- `PYTHONPATH=./my-libs python3 ./upscale_image.py --help`
- `PYTHONPATH=./my-libs python3 ./get_image_infos.py --help`
- `PYTHONPATH=./my-libs python3 ./image_api.py --help`
- `PYTHONPATH=./my-libs python3 ./KA3005P-remote/app.py --help`
- `bash ./monitor_swap.sh --help`
- `sh ./send_email.sh --help`

## High-level architecture

- `crawl.py` is a self-contained crawler/report tool. It normalizes and queues URLs, reads `sitemap.xml` and optionally `robots.txt`, supports external-domain and path-discovery options, and can produce classic or Ollama-hybrid HTML analysis.
- `get_image_infos.py`, `image_generator.py`, and `upscale_image.py` form a browser automation pipeline. `get_image_infos.py` discovers dynamic style, shape, and amount options and stores them in temporary text files; `image_generator.py` reads or overrides those options and collects generated Base64 image data; `upscale_image.py` accepts a file path or stdin Base64 and uploads a JPEG to the configured upscaling site.
- `image_generator.py` may run `upscale_image.py` in worker threads for batch upscaling. It enforces a shared monotonic deadline for generation and upscaling and reports partial batch success rather than failing just because one image was missed.
- `image_api.py` is an unauthenticated FastAPI wrapper for `image_generator.py`. It shells out with `--base-64`, returns one JPEG directly or a JSON array of Base64 strings, and listens on `0.0.0.0:8000` when run directly.
- `crawl.py` has separate crawl, report, sitemap, robots, and optional Ollama analysis paths; preserve machine-readable report output and keep diagnostics on stderr.
- `KA3005P-remote/app.py` uses FastAPI plus `pyserial` to serve the Korad KA3005P web control panel from `index.html`. It is not an extension of the image workflow: a background sampler caches voltage, current, status, and history because browser requests should not directly poll the serial device.
- `auto_report_f2b_email.py` loads `.env`, performs external IP/registry and SMTP work, and should be changed with email/network side effects in mind.
- `my-libs/fabs_lib_playwright.py` owns the Camoufox/Playwright lifecycle, proxy checks, iframe/frame resolution, deadline helpers, and humanized typing. `fabs_lib_common.py` and `fabs_lib.py` provide logging, prompts, normalization, and temporary-path helpers.
- `monitor_swap.sh`, `update_time.sh`, `send_email.sh`, and `auto_report_f2b_email.py` are host/system workflows. They can read privileged state, change system time, start Docker, send email, or call external APIs.

## Key conventions specific to this repo

- Keep script entrypoints standalone and runnable from the repository root. Do not introduce a package layout or repo-wide dependency file unless a script-specific change genuinely requires it.
- Shared helper changes must remain compatible with direct imports such as `from fabs_lib_playwright import ...` plus `PYTHONPATH=./my-libs`.
- Preserve stdout for machine-readable data. Browser/status and error output belongs on stderr through the existing logging helpers.
- Browser automation uses `.env` values such as `gen_url` and `upscale_url`, plus environment values such as `SMTP_PASSWORD`. `.env` is local and ignored by Git; never print or commit credentials.
- `.env.example` is the secret-free CI template. It defines `SMTP_PASSWORD`, `domain`, `gen_url`, and `upscale_url`; live scripts require real values, while local tests should remain runnable with placeholder targets.
- Proxy behavior defaults to `http://localhost:666`. Preserve `--proxy false` and proxy-warning options when changing browser entrypoints.
- Browser deadlines use `remaining_time()` / `remaining_timeout_ms()` and `OperationTimeoutError`; do not replace them with unrelated fixed waits in image workflows.
- Dynamic image choices come from temporary `styles.txt`, `shapes.txt`, and `numbers.txt` files. Option lookup and `--override` behavior are meaningful parts of the CLI contract.
- Scripts with the repository's exit-code contract use `0` for complete success, `1` for usable partial success, and `2` for fatal or invalid-input failures. Preserve these meanings when changing process wrappers or API behavior.
- The local tests mock browser and subprocess behavior rather than depending on live sites. Keep that separation: add live behavior to `test_live_image_generation.py`, not to the default local suite.
- Use the Pyright language server for Python symbol navigation, references, type information, and diagnostics. `.github/lsp.json` configures it; the Copilot cloud-agent setup installs Pyright and the Python dependencies needed by the local test suite.
- Shell scripts expose testable environment overrides where present. In particular, `monitor_swap.sh` supports `MEMINFO_FILE`, `LOG_FILE`, `THRESHOLD`, `SLEEP_TIME`, and `MAX_CHECKS`.
- For `KA3005P-remote/app.py`, preserve its IP-network and Host-header guard, JSON-only POST requirement, `--read-only` write gate, software voltage/current limits, and serial command spacing. Use `--read-only` for status-only smoke tests or local review; only add control behavior with explicit hardware safety limits.
- `image_api.py` listens on `0.0.0.0:8000` without authentication and uses a checkout-specific `SCRIPT_PATH`; do not expose it to untrusted networks and check the path before running it.
- Read and respect the README safety disclaimer: only crawl or automate authorized systems. Review network exposure and destructive/system-changing behavior before running scripts.

## Relevant project docs

- `README.md` is the authoritative overview for the repo and includes important safety and execution notes.
- There are no additional contributing, Claude, Cursor, Codex, Windsurf, Aider, Cline, or project instruction files to incorporate.
