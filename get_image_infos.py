#!/usr/bin/env python3
#
# Copyright (C) 2026  Fabsgb (https://github.com/Fabsgb, https://codeberg.org/Fabsgb)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
import time
from os import getenv, makedirs, system
from getpass import getuser
from argparse import ArgumentParser

from dotenv import load_dotenv
from colorama import init
from playwright.sync_api import Browser

from fabs_lib_common import log_event
from fabs_lib_image_generation import prepare_image_site
from fabs_lib_playwright import start_browser

def run(camoufox: Browser) -> None:
    global tmp_path

    target_url = getenv("gen_url")
    if not target_url:
        raise RuntimeError("Missing gen_url in .env or environment.")

    browser = camoufox
    page = browser.new_page()

    log_event("Loading site...", level="INFO")
    page.goto(target_url)
    log_event("Site loaded successfully.", level="SUCCESS")

    prepare_image_site(page)

    frame = page.frame_locator("#outputIframeEl")
    style = frame.locator("select[data-name='artStyle']")
    shape = frame.locator("select[data-name='shape']")
    numbers = frame.locator("select[data-name='numImages']")

    def get_info(option, name) -> None:
        log_event(f"Reading available {name} values...", level="INFO")
        option.wait_for()

        for _ in range(50):
            count = option.locator("option").count()
            if count > 1:
                break
            time.sleep(0.2)
        else:
            raise TimeoutError(f"{option}-Optionen wurden nicht rechtzeitig geladen")

        options = option.locator("option").evaluate_all(
            "elements => elements.map(e => e.text)"
        )
        log_event(f"Found {len(options)} available {name} values.", level="INFO")

        output_path = f"{tmp_path}/{name}.txt"
        with open(output_path, "w") as f:
            f.write(str(options))
        log_event(f"Saved {name} values to {output_path}.", level="SUCCESS")

    get_info(style, "styles")
    get_info(shape, "shapes")
    get_info(numbers, "numbers")

    log_event("Finished fetching image metadata; exiting script.", level="SUCCESS")


if __name__ == "__main__":
    init()
    log_event("Initializing script...", level="INFO")
    load_dotenv()

    tmp_path = "/tmp/image_" + getuser()
    makedirs(tmp_path, exist_ok=True)
    system(f"chmod 2700 {tmp_path}")

    argument_parser = ArgumentParser(description="Get the available styles, shapes, and numbers from the image generator.")
    argument_parser.add_argument("--gui", action="store_true", help="Run the script with a GUI (not headless).")
    args = argument_parser.parse_args()

    try:
        log_event("Starting browser...", level="INFO")
        with start_browser(headless=not args.gui) as camoufox:
            run(camoufox)
    except KeyboardInterrupt:
        log_event("Script interrupted by user; Exiting.", level="ERROR")
        raise SystemExit(2)
    except Exception as exc:
        log_event(f"Image info collection failed: {exc}", level="ERROR")
        raise SystemExit(2) from exc