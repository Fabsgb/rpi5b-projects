# rpi5b-projects

Personal automation and utility scripts, primarily for Linux and Raspberry Pi (thats where i code them, compatibility not guaranted!) systems. Each script is independent and may have its own runtime requirements and configuration.

<details>
  <summary><b>DISCLAIMER</b></summary>

  ## ⚠️ Disclaimer & Liability Waiver

  > This repository and all scripts and contents contained herein are provided **strictly for educational, learning, and personal automation purposes only**.

  ### 📌 Important Notes

  * **No Warranty:** The code is provided *"as is"*, without warranty of any kind, express or implied, regarding its correctness, completeness, functionality, or timeliness.
  * **Full Personal Responsibility:** The use of these scripts is **entirely at your own risk**. You are solely responsible for how you deploy the code and what tools or platforms you interact with using it.
  * **Terms of Service (ToS):** Many platforms and websites have specific policies regarding automated access. It is your responsibility to ensure that your actions comply with any applicable terms.

  ### 🛡️ Limitation of Liability
  The authors or contributors of this repository assume **no liability whatsoever** for any direct or indirect damages, data loss, account bans, or other consequences arising from the use or operation of the scripts provided herein.
</details>

## Projects

| Path | Purpose |
| --- | --- |
| [`auto_report_f2b_email.py`](auto_report_f2b_email.py) | Looks up IP registration data and runs an email-report workflow for an IP address and log excerpt. |
| [`upscale_image.py`](upscale_image.py) | Upscales an image using browser automation, with configurable proxy, timeout, and terminal preview options. |
| [`crawl.py`](crawl.py) | Crawls a site, parses sitemaps, and can generate an HTML report with keyword or Ollama-assisted analysis. |
| [`get_image_infos.py`](get_image_infos.py) | Reads available image-generation styles, shapes, and image counts. |
| [`image_api.py`](image_api.py) | FastAPI endpoint that runs the image generator and returns generated image data. |
| [`monitor_swap.sh`](monitor_swap.sh) | Monitors Linux swap usage and logs readings above its configured threshold. |
| [`image_generator.py`](image_generator.py) | Automates image generation, with optional upscaling. |
| [`KA3005P-remote/app.py`](KA3005P-remote/app.py) | Serves a local web control panel for a Korad KA3005P bench power supply over USB serial. |
| [`send_email.sh`](send_email.sh) | Interactive shell script for sending an email directly to the recipient's mail server. |
| [`update_time.sh`](update_time.sh) | Sets the system timezone and enables time synchronization. |
| [`my-libs/`](my-libs/) | Shared Python helpers for logging, text normalization, temporary paths, and browser automation. |

## Running

- Run scripts individually from the repository root with the interpreter indicated by their shebang. For example, `python3 ./crawl.py --help` shows the crawler's options.
- There is no shared dependency manifest; Python dependencies vary by script. Use a virtual environment and install only the dependencies needed by the script you plan to run.
- The browser image scripts use Camoufox, connect through a proxy at `http://localhost:666`, and read the destination URL from `gen_url` in `scripts/.env`.
- `auto_report_f2b_email.py` reads `SMTP_PASSWORD` from the environment (or a local `.env` file). Keep credentials private; `.env` is ignored by Git.
- `image_api.py` currently uses a fixed `SCRIPT_PATH` that may need to be changed for your checkout. Running it directly listens on `0.0.0.0:8000` and provides no authentication; do not expose it to an untrusted network.
- `KA3005P-remote/app.py` serves a responsive control panel and cached voltage/current history for a Korad KA3005P. Start it with `PYTHONPATH=./my-libs python3 ./KA3005P-remote/app.py --read-only` for status-only access, or configure serial limits and allowed networks for control. It restricts clients and Host headers by default; `--allow-any` disables that protection and should not be used on an untrusted network.
- `monitor_swap.sh` runs continuously and writes to `/home/server/swap.log` by default. Review its settings and log permissions before starting it.
- `update_time.sh` requires root privileges and changes the host timezone and NTP setting.
- Scripts use exit code `0` for complete success, `1` for usable partial results (such as a partial image batch or any failed upscale), and `2` for fatal errors.

## Repos

The links to all of my mirrors / repos are:

- https://github.com/Fabsgb/rpi5b-projects (https://github.com/Fabsgb)

- https://codeberg.org/Fabsgb/rpi5b-projects (https://codeberg.org/Fabsgb)

## Safety

Only crawl or automate websites when you have permission, and follow their terms and access policies. The crawler includes path-discovery options; use them only on authorized targets. Review a script's configuration before running it, especially when it sends email, changes system settings, or starts a network service.

See [LICENSE](LICENSE) for licensing information.