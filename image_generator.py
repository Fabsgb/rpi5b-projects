#!/usr/bin/env python3
"""Generate images and save or emit the resulting image data.

You can use { Option one | Option two } to randomly select between options.

Accepts generation prompts and options from the command line, collects the
generated images from the page, and can optionally upscale them before saving
JPEG files or writing Base64 data to stdout.
"""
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

from argparse import ArgumentParser, ArgumentTypeError
from ast import literal_eval
from base64 import b64decode, b64encode
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime as dt
from getpass import getuser
from math import isfinite
from os import chmod, makedirs, path, walk, listdir, remove, getenv
from platform import system as platform_system
import re
from secrets import token_urlsafe
from subprocess import run as subprocess_run, CalledProcessError, TimeoutExpired
from sys import exit as bye
from time import monotonic, sleep
from typing import Callable
from random import uniform
from dotenv import load_dotenv
from pathlib import Path

from colorama import init
from playwright.sync_api import Browser, BrowserContext, TimeoutError as PlaywrightTimeoutError
from sympy import Symbol, sympify

from fabs_lib import log, output
from fabs_lib_common import log_event, match_choice, timed_input
from fabs_lib_playwright import (
    OperationTimeoutError,
    get_content_frame,
    human_typing,
    proxy_check,
    remaining_time,
    remaining_timeout_ms,
    start_browser,
)
from fabs_lib_image_generation import prepare_image_site


def unix_sec() -> str:
    return dt.now().astimezone().strftime('%s')


def parse_proxy(value: str) -> str | bool:
    if value.casefold() == "false":
        return False
    return value


def match_number(wanted_number: str, numbers: list[str]) -> str:
    for number in numbers:
        if number == wanted_number:
            return number
    raise ArgumentTypeError("Number not in " + str(numbers))


def get_choice(wanted_choice: str, options: list[str]) -> str:
    """Try to match the option with an allowed one, if the match fails, the standard will be used."""
    if not options:
        raise ArgumentTypeError("No dynamic options are available.")
    try:
        return match_choice(wanted_choice, options)
    except ValueError:
        return options[0]


def raise_walk_error(error: OSError) -> None:
    raise error


def chmod_tree(directory: str, mode: int) -> None:
    """Apply a chmod mode to a directory and every entry beneath it."""
    for current_directory, directories, files in walk(directory, onerror=raise_walk_error):
        chmod(current_directory, mode)
        for entry in files:
            entry_path = path.join(current_directory, entry)
            if not path.islink(entry_path):
                chmod(entry_path, mode)


def upscale_image(
    image: bytes,
    *,
    gui: bool,
    deadline: float,
    upscale_timeout: float,
) -> bytes:
    """Send an image to /home/server/scripts/upscale_image.py for upscaling.

    Runs in a worker thread so image generation can continue while the
    external script runs. Returns the upscaled image bytes decoded from the
    script's Base64 output.

    Raises CalledProcessError if the script exits non-zero, TimeoutExpired if
    the per-image timeout expires, or OperationTimeoutError if the global
    deadline expires.
    """
    command = [path.join(Path(__file__).parent, "upscale_image.py"), "-b64"]
    if gui:
        command.append("--gui")
    global_remaining = remaining_time(deadline)
    timeout = min(upscale_timeout, global_remaining)
    try:
        result = subprocess_run(
            command,
            input=b64encode(image).decode("ascii"),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
    except TimeoutExpired as e:
        if global_remaining <= upscale_timeout:
            raise OperationTimeoutError("Global timeout reached while upscaling.") from e
        raise
    upscaled_image = b64decode(result.stdout.strip(), validate=True)
    if not upscaled_image:
        raise ValueError("Upscaler returned empty image data.")
    return upscaled_image


def browse(
    camoufox: Browser | BrowserContext,
    *,
    prompt: str,
    negative_prompt: str,
    shape: str | None,
    style: str | None,
    default_style: str | None,
    default_shape: str | None,
    amount: int,
    timeout: float,
    tmp_path: str,
    select_dropdowns: bool,
    on_image_ready: Callable[[bytes, float], None] | None = None,
    save_error_screenshots: bool = True,
    proxy_warning: bool = True
) -> tuple[bool, list[bytes], float]:
    """Generate images and return their raw bytes.

    `timeout` is the maximum total time, in seconds, for generation,
    upscaling, and writing the image files.

    `on_image_ready`, when provided, is called as soon as each image's bytes
    have been collected.

    `save_error_screenshots` controls whether browser errors are captured to
    the temporary directory.
    """
    deadline = monotonic() + timeout
    amount_int = int(amount)
    amount_str = str(amount)
    browser = camoufox
    images: list[bytes] = []
    error_occurred = False
    page = None
    target_url = getenv("gen_url")

    def record_error() -> None:
        nonlocal error_occurred
        error_occurred = True

    try:
        page = browser.new_page()
        if not target_url:
            raise RuntimeError("Missing gen_url in .env or environment.")

        if proxy_warning and not proxy_check(
            page,
            deadline=deadline,
            on_error=record_error,
        ):
            return False, images, deadline

        #-----Switching sites-----#
        page.goto(target_url, timeout=remaining_timeout_ms(deadline))

        #-----Passing age verification-----#
        prepare_image_site(page, deadline=deadline)
        log_event("Loading site...", level="INFO")

        #-----Finding the image generator-----#
        remaining_time(deadline)
        frame = get_content_frame(page.locator("#outputIframeEl"))

        #-----Closing existing dialogs-----#
        remaining_time(deadline)
        announcement_dialog = frame.locator("#popupAnnoucement[open]")

        def close_announcement_if_open() -> None:
            if not announcement_dialog.is_visible():
                return
            try:
                sleep(1 + uniform(0.5, 1))
                announcement_dialog.locator(
                    "button, .close, [aria-label='Close']"
                ).first.click(
                    force=True,
                    timeout=remaining_timeout_ms(deadline),
                )
                announcement_dialog.wait_for(
                    state="hidden",
                    timeout=min(remaining_timeout_ms(deadline), 2_000),
                )
            except PlaywrightTimeoutError:
                log_event(
                    "Announcement dialog remained open after its button was clicked; "
                    "trying its close() method.",
                    level="WARNING",
                )
                announcement_dialog.evaluate("el => el.close()")
                announcement_dialog.wait_for(
                    state="hidden",
                    timeout=min(remaining_timeout_ms(deadline), 2_000),
                )
            log_event("Confirmed the announcement dialog is closed.", level="INFO")

        try:
            announcement_dialog.wait_for(
                state="visible",
                timeout=min(remaining_timeout_ms(deadline), 15_000),
            )
        except PlaywrightTimeoutError:
            log_event("Announcement dialog did not appear; continuing.", level="INFO")
        else:
            close_announcement_if_open()

        #-----Filling in generation options-----#
        try:
            close_announcement_if_open()
            remaining_time(deadline)
            frame.locator('textarea[data-name="description"]').click(force=True)
            remaining_time(deadline)
            log_event("Filling in positive prompt...", level="INFO")
            human_typing(locator=frame.locator('textarea[data-name="description"]'), text=prompt)
            log_event("Filled in positive prompt.", level="INFO")
        except Exception as e:
            record_error()
            makedirs(tmp_path, exist_ok=True)
            with open(f"{tmp_path}/error_log_{unix_sec()}.txt", "a") as f:
                f.write(str(e))
            raise e

        try:
            if negative_prompt:
                close_announcement_if_open()
                remaining_time(deadline)
                frame.locator('textarea[data-name="negative"]').click()
                remaining_time(deadline)
                log_event("Filling in negative prompt...", level="INFO")
                human_typing(locator=frame.locator('textarea[data-name="negative"]'), text=negative_prompt)
                log_event("Filled in negative prompt.", level="INFO")
            else:
                log_event("No negative prompt provided; skipping.", level="INFO")
        except PlaywrightTimeoutError as e:
            record_error()
            log_event(f"Error while filling in negative prompt: {e}", level="ERROR")
            log_event("Skipping negative prompt.", level="INFO")

        if select_dropdowns and shape is not None and shape != default_shape:
            try:
                log_event(f"Selecting shape: {shape}", level="INFO")
                close_announcement_if_open()
                remaining_time(deadline)
                frame.locator('select[data-name="shape"]').click()
                remaining_time(deadline)
                frame.locator('select[data-name="shape"]').select_option(label=shape)
                log_event(f"Selected shape: {shape}", level="INFO")
            except PlaywrightTimeoutError as e:
                record_error()
                log_event(f"Error while selecting shape: {e}", level="ERROR")
                log_event("Using default shape.", level="ERROR")

        if select_dropdowns and style is not None and style != default_style:
            try:
                log_event(f"Selecting style: {style}", level="INFO")
                close_announcement_if_open()
                remaining_time(deadline)
                frame.locator('select[data-name="artStyle"]').click()
                remaining_time(deadline)
                frame.locator('select[data-name="artStyle"]').select_option(label=style)
                log_event(f"Selected style: {style}", level="INFO")
            except PlaywrightTimeoutError as e:
                record_error()
                log_event(f"Error while selecting style: {e}", level="ERROR")
                log_event("Using default style.", level="ERROR")

        if select_dropdowns and amount_str != "1":
            try:
                log_event(f"Selecting amount: {amount_str}", level="INFO")
                close_announcement_if_open()
                remaining_time(deadline)
                frame.locator('select[data-name="numImages"]').click()
                remaining_time(deadline)
                frame.locator('select[data-name="numImages"]').select_option(amount_str)
                log_event(f"Selected amount: {amount_int}", level="INFO")
            except PlaywrightTimeoutError as e:
                record_error()
                log_event(f"Error while selecting amount: {e}", level="ERROR")
                log_event("Using default amount.", level="ERROR")

        #-----Starting generation-----#
        close_announcement_if_open()
        remaining_time(deadline)
        frame.locator("#generateButtonEl").click()
        log_event("Starting generation and waiting for the image element(s) in DOM...", level="INFO")

        #-----Scrool to the bottom and to the top again to load all iframes-----#
        sleep(uniform(1.0, 1.5))
        log_event("Scrolling to the bottom of the page to load all iframes...", level="INFO")
        for _ in range(65):
            page.mouse.wheel(0, 110)
            sleep(uniform(0.1, 0.3))

        sleep(uniform(0.1, 0.5))
        log_event("Scrolling back to the top of the page...", level="INFO")
        for _ in range(65):
            page.mouse.wheel(0, -110)
            sleep(uniform(0.1, 0.3))

        try:
            content_guard_bypassed = False

            #-----Collecting generated images-----#
            for i in range(amount_int):
                try:
                    remaining_time(deadline)

                    image_iframe_locator = frame.locator("iframe.text-to-image-plugin-image-iframe").nth(i)
                    iframe_ctx = get_content_frame(image_iframe_locator)

                    generated_image_locator = iframe_ctx.locator("img").first
                    guard_locator = iframe_ctx.locator("#contentGuardEl").first

                    log_event(f"Waiting for image {i+1}/{amount_int} to become visible in DOM...", level="INFO")

                    img_ready = False
                    image_src = ""

                    # Poll until the image is ready or the batch deadline is reached.
                    while True:
                        remaining_time(deadline)
                        if not content_guard_bypassed and guard_locator.is_visible():
                            log_event(f"Content guard detected on image {i+1}! Attempting bypass...", level="INFO")
                            try:
                                gear_btn = iframe_ctx.locator("#contentGuardMessageEl button").first
                                remaining_time(deadline)
                                gear_btn.click()

                                select_el = iframe_ctx.locator("#contentGuardSettingsSelectEl").first
                                remaining_time(deadline)
                                select_el.select_option("315360000000")

                                checkbox = iframe_ctx.locator("#contentGuardOver18CheckboxEl").first
                                remaining_time(deadline)
                                checkbox.check()

                                save_btn = iframe_ctx.locator("#contentGuardSettingsEl button").first
                                remaining_time(deadline)
                                save_btn.click()

                                log_event("Content guard UI bypass successful.", level="INFO")
                                content_guard_bypassed = True
                            except Exception as e:
                                if isinstance(e, OperationTimeoutError):
                                    raise
                                record_error()
                                log_event(f"UI bypass failed ({e}), trying JS fallback...", level="WARNING")
                                try:
                                    remaining_time(deadline)
                                    iframe_ctx.evaluate('''() => {
                                        const select = document.getElementById("contentGuardSettingsSelectEl");
                                        const checkbox = document.getElementById("contentGuardOver18CheckboxEl");
                                        const msg = document.getElementById("contentGuardMessageEl");
                                        const settings = document.getElementById("contentGuardSettingsEl");

                                        if (select) select.value = "315360000000";
                                        if (checkbox) checkbox.checked = true;

                                        localStorage.okayToShowNsfwUntil = Date.now() + 315360000000;
                                        if (msg) msg.style.display = '';
                                        if (settings) settings.style.display = 'none';
                                        if (typeof updateContentGuardVisibility === 'function') updateContentGuardVisibility(true);
                                    }''')
                                    log_event("Content guard JS fallback successful.", level="INFO")
                                    content_guard_bypassed = True
                                except Exception as js_e:
                                    if isinstance(js_e, OperationTimeoutError):
                                        raise
                                    record_error()
                                    log_event(f"JS fallback failed: {js_e}", level="ERROR")

                        if generated_image_locator.is_visible():
                            current_src = generated_image_locator.get_attribute("src")
                            if current_src and current_src.startswith("data:image"):
                                image_src = current_src
                                img_ready = True
                                break

                        sleep(0.5)

                    if not img_ready:
                        record_error()
                        log_event(f"Timeout waiting for image {i+1} to be generated or guard blocked it.", level="ERROR")
                        continue

                    #-----Processing image data-----#
                    log_event(f"Processing image {i+1} data from src attribute...", level="INFO")
                    match = re.search(r'base64,([A-Za-z0-9+/=]+)', image_src)

                    if match:
                        remaining_time(deadline)
                        image_bytes = b64decode(match.group(1), validate=True)
                        images.append(image_bytes)
                        if on_image_ready is not None:
                            on_image_ready(image_bytes, deadline)
                        log_event(f"Image {i+1} data collected successfully.", level="SUCCESS")
                    else:
                        record_error()
                        log_event(f"Image {i+1} 'src' attribute contains data:image, but is not valid base64.", level="ERROR")

                except Exception as e:
                    if isinstance(e, OperationTimeoutError):
                        raise
                    record_error()
                    log_event(f"Error or timeout while processing image {i+1} in DOM: {e}", level="ERROR")

        except Exception as e:
            if isinstance(e, OperationTimeoutError):
                raise
            record_error()
            log_event(f"Error during extraction loop: {e}", level="ERROR")
    except OperationTimeoutError:
        record_error()
        pass
    except TimeoutError:
        record_error()
        if monotonic() < deadline:
            raise
    except PlaywrightTimeoutError:
        record_error()
        if monotonic() < deadline:
            raise
    except Exception:
        record_error()
        raise
    finally:
        if save_error_screenshots and error_occurred and page is not None:
            try:
                makedirs(tmp_path, exist_ok=True)
                page.screenshot(path=f"{tmp_path}/error_screenshot_{unix_sec()}.png", full_page=True)
            except Exception as e:
                log_event(f"Failed to capture error screenshot: {e}", level="ERROR")
        browser.close()
        if path.isdir(tmp_path):
            chmod_tree(tmp_path, 0o700)

    return bool(images), images, deadline


def run() -> None:
    try:
        if platform_system().casefold() == "linux":
            tmp_path = "/tmp/image_" + getuser()
        elif platform_system().casefold() == "windows":
            tmp_path = path.join(path.expandvars("%TEMP%"), "image_" + getuser())
        else:
            log_event(f"Unsupported platform: {platform_system()}", level="ERROR")
            bye(2)

        pre_parser = ArgumentParser(add_help=False)
        pre_parser.add_argument("-o", "--override", action="store_true")
        pre_parser.add_argument("--i-know-what-i-am-doing", action="store_true")
        pre_args, _ = pre_parser.parse_known_args()

        if not pre_args.i_know_what_i_am_doing:
            log_event("This script might generate sensitive or mature content which might not be suitable for all audiences.", level="WARNING")
            if (timed_input("Do you want to continue (y/N)? ", timeout=30) or "") not in {"yes", "YES", "Yes", "y"}:
                log_event("Exiting script due to user choice.", level="INFO")
                bye(0)

        styles: list[str] = []
        shapes: list[str] = []
        numbers: list[str] = []
        if not pre_args.override and path.exists(f"{tmp_path}/styles.txt"):
            log_event("Reading available styles...", level="INFO")
            with open(f"{tmp_path}/styles.txt", "r") as f:
                styles = literal_eval(f.read())
        elif not pre_args.override:
            log_event("The list of available styles is not available!", level="ERROR")

        if not pre_args.override and path.exists(f"{tmp_path}/shapes.txt"):
            log_event("Reading available shapes...", level="INFO")
            with open(f"{tmp_path}/shapes.txt", "r") as f:
                shapes = literal_eval(f.read())
        elif not pre_args.override:
            log_event("The list of available shapes is not available!", level="ERROR")

        if not pre_args.override and path.exists(f"{tmp_path}/numbers.txt"):
            log_event("Reading available generation amounts...", level="INFO")
            with open(f"{tmp_path}/numbers.txt", "r") as f:
                numbers = literal_eval(f.read())
        elif not pre_args.override:
            log_event("The list of available generation amounts is not available!", level="ERROR")

        parser = ArgumentParser(description="Automate image generation.")
        parser.add_argument("-p", "--prompt", type=str, required=True, help="The main prompt used to generate the image.")
        parser.add_argument("-np", "--negative-prompt", type=str, default="", help="Things which should not be inside the image.")
        parser.add_argument("-s", "--shape", type=str, default=None if pre_args.override else (shapes[0] if shapes else None), help="The shape of the image to generate.")
        parser.add_argument("-st", "--style", type=str, default=None if pre_args.override else (styles[0] if styles else None), help="The style of the image to generate.")
        parser.add_argument("-n", "--amount", type=int if pre_args.override else str, default=1 if pre_args.override else (numbers[0] if numbers else "1"), help="The amount of images to generate.")
        parser.add_argument("-t", "--timeout", type=str, default="60 + n * 60 + n * u * 30", help="Maximum total time, in seconds, from browse() starting through generation, optional upscaling, and writing the image files. Can be a plain number or an expression in terms of `n` (image count) and `u` (1 when upscaling, otherwise 0).")
        parser.add_argument("--upscale-timeout", type=float, default=None, help="Maximum time in seconds for each image's upscale attempt; on timeout, save that image at its original resolution and continue with the next image.")
        parser.add_argument("--gui", action="store_true", help="Run the script with a visible browser window (for debugging, do not use for production).")
        parser.add_argument("-l", "--list", action="store_true", help="List all available styles, shapes, and amounts, then exit.")
        parser.add_argument("-u", "--upscale", action="store_true", help="Send the image to bigger.pics and upscale it so that it longest side is 2048px.")
        parser.add_argument("-i", "--info-file", action="store_true", help="Write a text file with the generation parameters next to the generated image(s).")
        parser.add_argument("-v", "--preview", action="store_true", help="Display the generated image(s) in the terminal using chafa.")
        parser.add_argument("-o", "--override", action="store_true", help="Skip loading dynamic options and leave the shape, style, and amount dropdowns unchanged.")
        parser.add_argument("--i-know-what-i-am-doing", action="store_true", help="Bypass the warning about sensitive / mature content which might not be suitable for all audiences. Use this only if you understand the risks.")
        parser.add_argument("-pr", "--proxy", type=parse_proxy, metavar="URL|false", default="http://localhost:666", help="Proxy server to use for the browser. Can be a URL (e.g., http://localhost:666), or 'false' to disable the proxy, if not set it will use the default http://localhost:666.")
        parser.add_argument("-ur", "--upscale-retry", type=int, default=2, help="Number of times to retry upscaling an image if an attempt fails.")
        parser.add_argument("-pw", "--disable-proxy-warning", action="store_true", help="Disable the warning for a not working proxy configuration.")

        output_type = parser.add_mutually_exclusive_group()
        output_type.add_argument("-d", "--output-dir", type=str, help="Where the final image should be saved, if not specified the name of the image file will be image.jpg. The standard path is within /tmp so the image will not be saved across reboots.")
        output_type.add_argument("-b64", "--base-64", action="store_true", dest="base_64", help="Pass the final image as Base64 instead of saving it to a path.")
        args = parser.parse_args()

        if args.upscale_timeout is not None and not args.upscale:
            parser.error("--upscale-timeout is only supported if the images are being upscaled with --upscale.")
        if args.upscale_timeout is None:
            args.upscale_timeout = 30.0
        if args.upscale_retry < 0:
            parser.error("--upscale-retry must be zero or a positive integer.")

        if not args.override:
            if not styles or not shapes or not numbers:
                parser.error("Dynamic options are missing or empty; use --override to skip loading them.")
            args.shape = get_choice(args.shape, shapes)
            args.style = get_choice(args.style, styles)
            args.amount = match_number(args.amount, numbers)
        else:
            args.amount = str(args.amount)

        if args.info_file and args.base_64:
            parser.error("Cannot use --info-file and --base-64 together; info file is only written when saving to disk.")

        if args.preview and args.base_64:
            log_event("Displaying the image will use chafa which uses stdout, this may corrupt the output if automatic systems try to read it.", level="WARNING")
            if (timed_input("Do you want to continue (y/N)? ", timeout=30) or "").casefold() not in {"y", "yes"}:
                log_event("Exiting script due to user choice.", level="INFO")
                bye(0)

        if args.list:
            if args.override:
                parser.error("--list is unavailable with --override because the option files are not loaded.")
            log_event(f"Available styles: {styles}", level="INFO")
            log_event(f"Available shapes: {shapes}", level="INFO")
            log_event(f"Available amounts: {numbers}", level="INFO")
            bye(0)

        try:
            timeout_seconds = float(sympify(args.timeout).subs({Symbol("n"): args.amount, Symbol("u"): int(args.upscale)}))
        except Exception as e:
            log_event(f"Invalid --timeout expression '{args.timeout}': {e}", level="ERROR")
            bye(2)

        if timeout_seconds <= 0:
            log_event(f"Computed --timeout ({timeout_seconds}s) must be a positive number.", level="ERROR")
            bye(2)

        if not isfinite(args.upscale_timeout) or args.upscale_timeout <= 0:
            parser.error("--upscale-timeout must be a positive finite number.")

        log_event(f"Timeout = {timeout_seconds} s", level="INFO")

        base_output_dir = ""
        if not args.base_64:
            if not args.output_dir:
                output_dir = path.join(tmp_path, "images", f"{unix_sec()}_{token_urlsafe(8)}")
                while path.exists(output_dir):
                    output_dir = path.join(tmp_path, "images", f"{unix_sec()}_{token_urlsafe(8)}")
            else:
                output_dir = args.output_dir
            if not output_dir.endswith(".jpg"):
                output_dir = path.join(output_dir, "image.jpg")
            makedirs(path.dirname(output_dir), exist_ok=True)
            if not args.output_dir:
                chmod(tmp_path, 0o2700)
        else:
            output_dir = "None"


        if not args.base_64:
            base_output_dir = output_dir[:-4] if output_dir.endswith(".jpg") else output_dir


        upscaled_amount = 0
        upscale_failures = 0
        output_failures = 0
        operation_timed_out = False
        current_output_path = ""
        upscale_count = 0

        def write_image(image_number: int, image_bytes: bytes) -> None:
            nonlocal current_output_path
            if args.base_64:
                log_event(f"Returning image {image_number} as Base64 string.", level="SUCCESS")
                output(b64encode(image_bytes).decode("ascii"), flush=True)
            else:
                current_output_path = f"{base_output_dir}_{image_number}.jpg" if int(args.amount) > 1 else f"{base_output_dir}.jpg"
                with open(current_output_path, "wb") as f:
                    f.write(image_bytes)

                log_event(f"Image {image_number} saved successfully in", level="SUCCESS", flush=True, end=" ")
                output(current_output_path, flush=True, end="")
                log(" !", flush=True)

            if args.preview:
                if args.base_64:
                    try:
                        subprocess_run(["chafa", "-"], input=image_bytes, check=True)
                    except Exception as e:
                        log_event(f"Failed to render image {image_number} with chafa: {e}", level="ERROR")
                else:
                    try:
                        subprocess_run(["chafa", current_output_path], check=True)
                    except Exception as e:
                        log_event(f"Failed to render image {image_number} with chafa: {e}", level="ERROR")

        with ThreadPoolExecutor(max_workers=1) as upscale_executor:
            def upscale_with_retries(image_bytes: bytes, image_number: int, deadline: float) -> bytes:
                total_attempts = args.upscale_retry + 1
                for attempt in range(1, total_attempts + 1):
                    try:
                        return upscale_image(
                            image_bytes,
                            gui=args.gui,
                            deadline=deadline,
                            upscale_timeout=args.upscale_timeout,
                        )
                    except OperationTimeoutError:
                        raise
                    except Exception as e:
                        if attempt == total_attempts:
                            raise
                        log_event(
                            f"Upscaling image {image_number} failed on attempt "
                            f"{attempt}/{total_attempts}: {e}; retrying.",
                            level="WARNING",
                        )
                raise RuntimeError("Upscaling attempts ended without a result.")

            def start_upscaling(image_bytes: bytes, deadline: float) -> None:
                nonlocal upscale_count
                upscale_count += 1
                image_number = upscale_count
                log_event(f"Starting upscaling image {image_number} via bigger_pics...", level="INFO")
                future = upscale_executor.submit(
                    upscale_with_retries,
                    image_bytes,
                    image_number,
                    deadline=deadline,
                )

                def finish_upscaling(completed: Future[bytes]) -> None:
                    nonlocal operation_timed_out, upscaled_amount, upscale_failures, output_failures
                    try:
                        result_image = completed.result()
                        upscaled_amount += 1
                        log_event(f"Image {image_number} upscaled successfully.", level="SUCCESS")
                    except OperationTimeoutError:
                        upscale_failures += 1
                        if not operation_timed_out:
                            log_event(
                                f"Global timeout reached while upscaling image {image_number}; saving original resolution.",
                                level="ERROR",
                            )
                        operation_timed_out = True
                        result_image = image_bytes
                    except TimeoutExpired:
                        upscale_failures += 1
                        log_event(
                            f"Upscaling image {image_number} exceeded its {args.upscale_timeout:g}-second limit; saving original resolution.",
                            level="ERROR",
                        )
                        result_image = image_bytes
                    except CalledProcessError as e:
                        upscale_failures += 1
                        log_event(f"Upscaling image {image_number} failed (exit code {e.returncode}): {e.stderr.strip() if e.stderr else 'no stderr'}; using original resolution.", level="ERROR")
                        result_image = image_bytes
                    except Exception as e:
                        upscale_failures += 1
                        log_event(f"Unexpected error while upscaling image {image_number}: {e}; using original resolution.", level="ERROR")
                        result_image = image_bytes

                    try:
                        write_image(image_number, result_image)
                    except Exception as e:
                        output_failures += 1
                        log_event(
                            f"Failed to write image {image_number}: {e}",
                            level="ERROR",
                        )

                future.add_done_callback(finish_upscaling)
                
            log_event("Starting Browser...", level="INFO")
            with start_browser(
                headless=not args.gui,
                proxy=args.proxy,
            ) as camoufox:
                success, images, deadline = browse(
                    camoufox,
                    prompt=args.prompt,
                    negative_prompt=args.negative_prompt,
                    shape=args.shape,
                    style=args.style,
                    default_style=None if args.override else styles[0],
                    default_shape=None if args.override else shapes[0],
                    amount=int(args.amount),
                    timeout=timeout_seconds,
                    tmp_path=tmp_path,
                    select_dropdowns=not args.override,
                    on_image_ready=(lambda image_bytes, deadline: start_upscaling(image_bytes, deadline)) if args.upscale else None,
                    save_error_screenshots=not args.base_64,
                    proxy_warning=bool(args.proxy) and not args.disable_proxy_warning,
                )

        if success:
            operation_timed_out = operation_timed_out or monotonic() >= deadline
            if operation_timed_out:
                log_event("Global timeout reached; saving collected images.", level="ERROR")
            if output_failures:
                log_event("One or more generated images could not be written.", level="ERROR")
                bye(2)
            if not args.upscale:
                for index, image_bytes in enumerate(images, start=1):
                    write_image(index, image_bytes)

            if args.info_file:
                log_event("Writing info file...", level="INFO")
                split_output_dir = base_output_dir.rsplit("image", 1)
                with open("info.txt".join(split_output_dir), "w") as f:
                    f.write(f"Prompt: {args.prompt}\n")
                    f.write(f"Negative Prompt: {args.negative_prompt}\n")
                    f.write(f"Shape: {args.shape}\n")
                    f.write(f"Style: {args.style}\n")
                    f.write(f"Amount: {len(images)}/{args.amount}\n")
                    f.write(f"Upscaled: {args.upscale} {f'({upscaled_amount}/{args.amount})' if args.upscale else ''}")

            partial_success = (
                operation_timed_out
                or len(images) < int(args.amount)
                or upscale_failures > 0
            )
            if partial_success:
                if not args.output_dir and not args.base_64:
                    if listdir(tmp_path) == 0:
                        remove(tmp_path)
                bye(1)

            log_event("Finished image generation process; Exiting script.", level="SUCCESS")
            bye(0)
        else:
            log_event("Image generation failed; Exiting script.", level="ERROR")
            bye(2)



    except KeyboardInterrupt:
        log_event("Script interrupted by user; Exiting.", level="ERROR")
        bye(2)
    except Exception as e:
        log_event(f"Unexpected error: {e}", level="ERROR")
        bye(2)


if __name__ == "__main__":
    init()
    log_event("Initializing script...", level="INFO")
    load_dotenv()
    run()
