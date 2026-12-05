#!/usr/bin/env python3
""""Upscale any givin picture which is below the size of 2048px, using the upscale_url website"""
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
from __future__ import annotations

from argparse import ArgumentParser
from math import isfinite
from sys import exit as bye, stdin
from subprocess import run as subprocess_run
from time import monotonic
from base64 import b64decode, b64encode
from os import getenv, makedirs, path

from colorama import init
from dotenv import load_dotenv
from playwright.sync_api import Browser

from fabs_lib import log, output, tmp_path
from fabs_lib_common import log_event, timed_input
from fabs_lib_playwright import (
    get_content_frame,
    proxy_check,
    remaining_timeout_ms,
    start_browser,
)


def parse_proxy(value: str) -> str | bool:
    if value.casefold() == "false":
        return False
    return value


def browse(
    camoufox: Browser,
    image: bytes,
    *,
    timeout: float | None,
    proxy_warning: bool,
    output_dir: str | None = None,
) -> tuple[bool, bytes | None]:
    raw = None
    deadline = monotonic() + timeout if timeout is not None else None

    try:
        log_event("Starting the browser...", level="INFO")
        browser = camoufox
        context = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = context.new_page()

        def refresh_default_timeout() -> None:
            default_timeout = remaining_timeout_ms(deadline)
            if default_timeout is not None:
                page.set_default_timeout(default_timeout)

        #-----IP address check-----#
        if proxy_warning:
            log_event("Checking for IP address errors", level="INFO")
            if not proxy_check(
                page,
                deadline=deadline,
                prompt="Should the upscaling be continued (y/N)? ",
                warning_level="WARNING",
            ):
                return False, raw

        #-----Switching sites-----#
        log_event("Navigating to the wanted website", level="INFO")
        navigation_timeout = remaining_timeout_ms(deadline)
        page.goto(
            getenv("upscale_url"),
            **({"timeout": navigation_timeout} if navigation_timeout is not None else {}),
        )

        #-----Uploading picture-----#
        log_event("Uploading the picture", level="INFO")
        refresh_default_timeout()
        iframe = get_content_frame(page.locator("iframe[data-tool='upscale']"))
        refresh_default_timeout()
        iframe.locator("label[for='file']").set_input_files({"name": f"image.jpg", "mimeType": "image/jpeg", "buffer": image})

        #-----Download file-----#
        download_timeout = remaining_timeout_ms(deadline)
        if download_timeout is None:
            download_timeout = 60000
        with page.expect_download(timeout=download_timeout) as download_info:
            iframe.locator("a[class='button downloadMain']").click(
                timeout=min(60000, download_timeout)
            )

        download = download_info.value
        file_path = download.path()

        #-----Read the download-----#
        with open(file_path, "rb") as f:
            raw = f.read()

        return True, raw

    except Exception as e:
        if output_dir:
            page.screenshot(path=f"{output_dir}/error_screenshot.png")
            log_event(f"A screenshot of the error has been saved to {output_dir}/error_screenshot.png", level="ERROR")
        log_event(f"The script encounterd an unexcpected error: \n{e}", level="ERROR")
        return False, raw


def run() -> None:
    load_dotenv()

    parser = ArgumentParser()
    parser.add_argument("-i", "--image", type=str, help="The image to upscale (Base64 or Path). If omitted, read Base64 from stdin.")
    parser.add_argument("--gui", action="store_true", help="If the browser should be started with a gui")
    parser.add_argument("-pr", "--proxy", type=parse_proxy, metavar="URL|false", default="http://localhost:666", help="Proxy server to use for the browser. Use 'false' to disable the proxy.")
    parser.add_argument("-pw", "--disable-proxy-warning", action="store_true", help="Disable the warning for a not working proxy configuration.")
    parser.add_argument("-t", "--timeout", type=float, default=None, help="Maximum time in seconds for the proxy check, browser navigation, upload, and download.")
    parser.add_argument("-v", "--preview", action="store_true", help="Display the upscaled image in the terminal using chafa.")

    output_type = parser.add_mutually_exclusive_group()
    output_type.add_argument("-o", "--output-dir", type=str, help="Where the final image should be saved, if not specified the name of the image file will be image.jpg. The standard path is within /tmp so the image will not be saved accros reboots.")
    output_type.add_argument("-b64", "--base64", action="store_true", help="Return the image as base64 instead of saving it to a path")
    args = parser.parse_args()

    if args.timeout is not None and (not isfinite(args.timeout) or args.timeout <= 0):
        parser.error("--timeout must be a positive finite number.")

    if args.preview and args.base64:
        log_event("Displaying the image will use chafa which uses stdout, this may corrupt the output if automatic systems try to read it.", level="WARNING")
        if (timed_input("Do you want to continue (y/N)? ", timeout=30) or "").casefold() not in {"y", "yes"}:
            log_event("Exiting script due to user choice.", level="INFO")
            bye(0)

    image_input = args.image if args.image is not None else stdin.read().strip()
    if not image_input:
        log_event("No image provided; pass --image or provide Base64 data on stdin.", level="INFO")
        bye(2)

    if path.exists(image_input):
        with open(image_input, "rb") as f:
            image_bytes = f.read()
    else:
        try:
            image_bytes = b64decode(image_input, validate=True)
        except Exception as e:
            log_event(f"the image input is neither a path nor a valid base64!", level="ERROR")
            bye(2)
 
    if not args.base64:
        if args.output_dir is None:
            image_path = path.join(tmp_path("upscale_pics"), "image.jpg")
            output_dir = path.dirname(image_path) or "."
        else:
            if args.output_dir.endswith(".jpg"):
                image_path = args.output_dir
            else:
                image_path = path.join(args.output_dir, "image.jpg")
            output_dir = path.dirname(image_path) or "."
        makedirs(output_dir, exist_ok=True)

    with start_browser(
        headless=not args.gui,
        proxy=args.proxy,
    ) as browser:
        data = browse(
            camoufox=browser,
            image=image_bytes,
            timeout=args.timeout,
            proxy_warning=bool(args.proxy) and not args.disable_proxy_warning,
            output_dir=output_dir if not args.base64 else None
        )
    if data[0]:
        if args.base64:
            output(b64encode(data[1]).decode("ascii"))
        else:
            if args.output_dir is None:
                image_path = path.join(tmp_path("upscale_pics"), "image.jpg")
            else:
                if args.output_dir.endswith(".jpg"):
                    image_path = args.output_dir
                else:
                    image_path = path.join(args.output_dir, "image.jpg")
            makedirs(path.dirname(image_path) or ".", exist_ok=True)
            with open(image_path, "wb") as f:
                f.write(data[1])
            log_event(f"Image saved in", end=" ", flush=True, level="SUCCESS")
            output(image_path, end="", flush=True)
            log(" !", flush=True)
        if args.preview:
            try:
                subprocess_run(["chafa", "-"], input=data[1], check=True)
            except Exception as e:
                log_event(f"Failed to render the image with chafa: {e}", level="ERROR")
        bye(0)
    else:
        bye(2)


if __name__ == "__main__":
    init()
    log_event("Initializing script...", level="INFO")
    try:
        run()
    except KeyboardInterrupt:
        log_event("Script interrupted by user; Exiting.", level="ERROR")
        bye(2)
    except Exception as e:
        log_event(f"Upscaling failed: {e}", level="ERROR")
        bye(2)