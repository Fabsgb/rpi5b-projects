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
from base64 import b64encode
from contextlib import redirect_stderr, redirect_stdout
from importlib.util import module_from_spec, spec_from_loader
from importlib.machinery import SourceFileLoader
from io import StringIO
from os import environ, pathsep
from pathlib import Path
from runpy import run_path
from subprocess import run
from sys import executable, modules, path as sys_path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_IMAGE = b"local-health-check-image"


def load_script(filename: str, module_name: str):
    sys_path.insert(0, str(ROOT / "my-libs"))
    loader = SourceFileLoader(module_name, str(ROOT / filename))
    spec = spec_from_loader(module_name, loader)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {filename}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BrowserContext:
    def __init__(self, browser=None):
        self.browser = browser or self

    def __enter__(self):
        return self.browser

    def __exit__(self, *_args):
        return False


class FakeOption:
    def __init__(self, options):
        self.options = options

    def wait_for(self):
        return None

    def locator(self, _selector):
        return self

    def count(self):
        return len(self.options)

    def evaluate_all(self, _script):
        return self.options


class ImageWorkflowChecks(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = load_script("image_generator.py", "image_generator_workflow")
        cls.upscaler = load_script("upscale_image.py", "upscale_image_workflow")
        cls.info_script = load_script("get_image_infos.py", "get_image_infos_workflow")
        cls.api = load_script("image_api.py", "image_api_workflow")

    def test_dynamic_option_matching_handles_dimensions_and_no_match(self):
        from fabs_lib_common import match_choice

        shapes = [
            "Portrait(512x768px)",
            "Square(512x512px)",
            "Landscape(768x512px)",
        ]
        self.assertEqual(match_choice("square", shapes), "Square(512x512px)")
        with self.assertRaises(ValueError):
            match_choice("completely unknown", shapes)

    def _run_generator(
        self,
        root: Path,
        args: list[str],
        images: list[bytes],
        upscale_side_effect=None,
        expected_exit_code=0,
    ):
        module = self.generator
        temp_user = root.name.removeprefix("image_")
        image_output = []
        deadline = module.monotonic() + 120
        upscale_patch = (
            patch.object(module, "upscale_image", side_effect=upscale_side_effect)
            if upscale_side_effect is not None
            else patch.object(module, "upscale_image", return_value=b"upscaled-image")
        )

        def fake_browse(_browser, **kwargs):
            callback = kwargs["on_image_ready"]
            if callback is not None:
                for image in images:
                    callback(image, deadline)
            return bool(images), images, deadline

        with (
            patch.object(module, "getuser", return_value=temp_user),
            patch.object(module, "chmod"),
            patch.object(module, "start_browser", return_value=BrowserContext()) as start,
            patch.object(module, "browse", side_effect=fake_browse) as browse,
            upscale_patch as upscale,
            patch.object(module, "subprocess_run") as preview,
            patch.object(module, "timed_input", return_value="yes"),
            patch.object(module, "output", side_effect=lambda value, **_kwargs: image_output.append(value)),
            patch("sys.argv", ["image_generator.py", *args]),
            redirect_stdout(StringIO()),
            redirect_stderr(StringIO()),
        ):
            with self.assertRaises(SystemExit) as exit_info:
                module.run()

        self.assertEqual(exit_info.exception.code, expected_exit_code)
        return SimpleNamespace(
            exit_code=exit_info.exception.code,
            start=start,
            browse=browse,
            upscale=upscale,
            preview=preview,
            outputs=image_output,
        )

    def test_image_generator_writes_images_and_info_with_upscale_preview_toggles(self):
        with TemporaryDirectory(prefix="image_health_") as temp_root:
            root = Path(temp_root)
            (root / "styles.txt").write_text("['Photo', 'Sketch']")
            (root / "shapes.txt").write_text("['Square', 'Portrait']")
            (root / "numbers.txt").write_text("['1', '2']")
            disk_dir = root / "disk"
            first = self._run_generator(
                root,
                [
                    "--prompt", "test",
                    "--negative-prompt", "test",
                    "--shape", "Square",
                    "--style", "Photo",
                    "--amount", "1",
                    "--timeout", "n+u+2",
                    "--info-file",
                    "--i-know-what-i-am-doing",
                    "--output-dir", str(disk_dir),
                ],
                [FIXTURE_IMAGE],
            )
            image_path = disk_dir / "image.jpg"
            self.assertEqual(image_path.read_bytes(), FIXTURE_IMAGE)
            self.assertEqual(first.outputs, [str(image_path)])
            self.assertIn("Prompt: test", (disk_dir / "info.txt").read_text())
            self.assertTrue(first.start.call_args.kwargs["headless"])
            self.assertTrue(first.browse.call_args.kwargs["proxy_warning"])
            self.assertTrue(first.browse.call_args.kwargs["select_dropdowns"])
            self.assertEqual(first.browse.call_args.kwargs["default_style"], "Photo")
            self.assertEqual(first.browse.call_args.kwargs["default_shape"], "Square")
            self.assertIsNone(first.browse.call_args.kwargs["on_image_ready"])
            self.assertFalse(first.preview.called)

            upscale_dir = root / "upscaled"
            second = self._run_generator(
                root,
                [
                    "--prompt", "test",
                    "--shape", "square",
                    "--style", "test",
                    "--amount", "2",
                    "--timeout", "n+u+1",
                    "--upscale-timeout", "1",
                    "--upscale",
                    "--upscale-retry", "1",
                    "--preview",
                    "--gui",
                    "--override",
                    "--i-know-what-i-am-doing",
                    "--proxy", "false",
                    "--disable-proxy-warning",
                    "--output-dir", str(upscale_dir),
                ],
                [FIXTURE_IMAGE, b"second-image"],
                [RuntimeError("retry test"), b"upscaled-image", b"upscaled-image"],
            )
            self.assertEqual((upscale_dir / "image_1.jpg").read_bytes(), b"upscaled-image")
            self.assertEqual((upscale_dir / "image_2.jpg").read_bytes(), b"upscaled-image")
            self.assertFalse(second.start.call_args.kwargs["headless"])
            self.assertFalse(second.start.call_args.kwargs["proxy"])
            self.assertFalse(second.browse.call_args.kwargs["proxy_warning"])
            self.assertTrue(second.preview.called)
            self.assertEqual(second.upscale.call_count, 3)

            base64_result = self._run_generator(
                root,
                [
                    "--prompt", "test",
                    "--timeout", "5",
                    "--override",
                    "--i-know-what-i-am-doing",
                    "--base-64",
                ],
                [FIXTURE_IMAGE],
            )
            self.assertEqual(
                base64_result.outputs, [b64encode(FIXTURE_IMAGE).decode("ascii")]
            )

    def test_image_generator_returns_partial_and_fatal_exit_codes(self):
        with TemporaryDirectory(prefix="image_health_") as temp_root:
            root = Path(temp_root)
            partial_generation_dir = root / "partial-generation"
            partial_generation = self._run_generator(
                root,
                [
                    "--prompt", "test",
                    "--amount", "2",
                    "--timeout", "5",
                    "--override",
                    "--i-know-what-i-am-doing",
                    "--output-dir", str(partial_generation_dir),
                ],
                [FIXTURE_IMAGE],
                expected_exit_code=1,
            )
            self.assertEqual(partial_generation.exit_code, 1)
            self.assertEqual(
                (partial_generation_dir / "image_1.jpg").read_bytes(),
                FIXTURE_IMAGE,
            )
            self.assertFalse((partial_generation_dir / "image_2.jpg").exists())

            partial_upscale_dir = root / "partial-upscale"
            partial_upscale = self._run_generator(
                root,
                [
                    "--prompt", "test",
                    "--amount", "2",
                    "--timeout", "10",
                    "--upscale",
                    "--upscale-retry", "0",
                    "--override",
                    "--i-know-what-i-am-doing",
                    "--output-dir", str(partial_upscale_dir),
                ],
                [FIXTURE_IMAGE, b"second-image"],
                [b"upscaled-image", RuntimeError("upscale failed")],
                expected_exit_code=1,
            )
            self.assertEqual(partial_upscale.exit_code, 1)
            self.assertEqual(
                (partial_upscale_dir / "image_1.jpg").read_bytes(),
                b"upscaled-image",
            )
            self.assertEqual(
                (partial_upscale_dir / "image_2.jpg").read_bytes(),
                b"second-image",
            )

            total_failure = self._run_generator(
                root,
                [
                    "--prompt", "test",
                    "--amount", "2",
                    "--timeout", "5",
                    "--override",
                    "--i-know-what-i-am-doing",
                    "--output-dir", str(root / "failed"),
                ],
                [],
                expected_exit_code=2,
            )
            self.assertEqual(total_failure.exit_code, 2)

    def test_image_generator_list_uses_dynamic_option_files(self):
        with TemporaryDirectory(prefix="image_") as temp_root:
            root = Path(temp_root)
            user = root.name.removeprefix("image_")
            (root / "styles.txt").write_text("['Photo', 'Sketch']")
            (root / "shapes.txt").write_text("['Square', 'Portrait']")
            (root / "numbers.txt").write_text("['1', '2']")
            with (
                patch.object(self.generator, "getuser", return_value=user),
                patch.object(self.generator, "chmod"),
                patch.object(self.generator, "log_event") as log_event,
                patch.object(self.generator, "timed_input", return_value="yes"),
                patch(
                    "sys.argv",
                    [
                        "image_generator.py",
                        "--prompt", "test",
                        "--list",
                    ],
                ),
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
            ):
                with self.assertRaises(SystemExit) as exit_info:
                    self.generator.run()
            self.assertEqual(exit_info.exception.code, 0)
            logged_options = " ".join(str(call.args[0]) for call in log_event.call_args_list)
            self.assertIn("Photo", logged_options)
            self.assertIn("Square", logged_options)
            self.assertIn("'2'", logged_options)

    def test_image_generator_reports_missing_dynamic_options_before_validating_arguments(self):
        with TemporaryDirectory(prefix="image_") as temp_root:
            user = Path(temp_root).name.removeprefix("image_")
            stderr = StringIO()
            with (
                patch.object(self.generator, "getuser", return_value=user),
                patch.object(self.generator, "timed_input", return_value="yes"),
                patch.object(self.generator, "start_browser") as start_browser,
                patch(
                    "sys.argv",
                    [
                        "image_generator.py",
                        "--prompt", "test",
                        "--shape", "Square",
                        "--style", "Photo",
                        "--amount", "2",
                    ],
                ),
                redirect_stderr(stderr),
            ):
                with self.assertRaises(SystemExit) as exit_info:
                    self.generator.run()

            self.assertEqual(exit_info.exception.code, 2)
            self.assertIn("Dynamic options are missing or empty", stderr.getvalue())
            self.assertNotIn("Number not in []", stderr.getvalue())
            start_browser.assert_not_called()

    def _assert_generator_upscaler_command_is_accepted(self, gui: bool):
        module = self.generator
        encoded_image = b64encode(b"upscaled-image").decode("ascii")
        with (
            patch.object(module, "remaining_time", return_value=10),
            patch.object(
                module,
                "subprocess_run",
                return_value=SimpleNamespace(stdout=encoded_image),
            ) as subprocess_run,
        ):
            module.upscale_image(
                b"image",
                gui=gui,
                deadline=100,
                upscale_timeout=5,
            )

        command = subprocess_run.call_args.args[0]
        env = environ.copy()
        env["PYTHONPATH"] = pathsep.join(
            part
            for part in (str(ROOT / "my-libs"), env.get("PYTHONPATH", ""))
            if part
        )
        result = run(
            [executable, *command],
            cwd=ROOT,
            env=env,
            input="",
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("No image provided", result.stderr)
        self.assertNotIn("unrecognized arguments", result.stderr)

    def test_generator_upscaler_command_without_gui_is_accepted_by_cli(self):
        self._assert_generator_upscaler_command_is_accepted(gui=False)

    def test_generator_upscaler_command_with_gui_is_accepted_by_cli(self):
        self._assert_generator_upscaler_command_is_accepted(gui=True)

    def test_upscale_script_saves_file_and_base64_with_preview_on_and_off(self):
        module = self.upscaler
        with TemporaryDirectory() as temp_root:
            root = Path(temp_root)
            input_path = root / "input.jpg"
            input_path.write_bytes(FIXTURE_IMAGE)
            output_dir = root / "output"
            with (
                patch.object(module, "start_browser", return_value=BrowserContext()) as start,
                patch.object(module, "browse", return_value=(True, b"upscaled-image")) as browse,
                patch.object(module, "subprocess_run") as preview,
                patch("sys.argv", [
                    "upscale_image.py",
                    "--image", str(input_path),
                    "--gui",
                    "--proxy", "false",
                    "--disable-proxy-warning",
                    "--timeout", "5",
                    "--preview",
                    "--output-dir", str(output_dir),
                ]),
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
            ):
                with self.assertRaises(SystemExit) as exit_info:
                    module.run()
            self.assertEqual(exit_info.exception.code, 0)
            self.assertEqual((output_dir / "image.jpg").read_bytes(), b"upscaled-image")
            self.assertFalse(start.call_args.kwargs["headless"])
            self.assertFalse(start.call_args.kwargs["proxy"])
            self.assertEqual(browse.call_args.kwargs["image"], FIXTURE_IMAGE)
            self.assertFalse(browse.call_args.kwargs["proxy_warning"])
            self.assertTrue(preview.called)

            encoded = b64encode(FIXTURE_IMAGE).decode("ascii")
            returned = []
            with (
                patch.object(module, "start_browser", return_value=BrowserContext()) as start,
                patch.object(module, "browse", return_value=(True, FIXTURE_IMAGE)) as browse,
                patch.object(module, "subprocess_run") as preview,
                patch.object(module, "timed_input", return_value="yes"),
                patch.object(module, "output", side_effect=returned.append),
                patch.object(module, "stdin", StringIO(encoded)),
                patch("sys.argv", [
                    "upscale_image.py",
                    "--timeout", "5",
                    "--preview",
                    "--base64",
                ]),
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
            ):
                with self.assertRaises(SystemExit) as exit_info:
                    module.run()
            self.assertEqual(exit_info.exception.code, 0)
            self.assertEqual(returned, [encoded])
            self.assertTrue(start.call_args.kwargs["headless"])
            self.assertTrue(start.call_args.kwargs["proxy"])
            self.assertTrue(browse.call_args.kwargs["proxy_warning"])
            self.assertTrue(preview.called)

    def test_upscale_script_default_output_dir_is_initialized(self):
        module = self.upscaler
        with TemporaryDirectory() as temp_root:
            root = Path(temp_root)
            input_path = root / "input.jpg"
            input_path.write_bytes(FIXTURE_IMAGE)
            output_parent = root / "upscale_pics"
            with (
                patch.object(module, "tmp_path", return_value=str(output_parent)),
                patch.object(module, "start_browser", return_value=BrowserContext()),
                patch.object(module, "browse", return_value=(True, b"upscaled-image")) as browse,
                patch("sys.argv", [
                    "upscale_image.py",
                    "--image", str(input_path),
                    "--proxy", "false",
                    "--disable-proxy-warning",
                ]),
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
            ):
                with self.assertRaises(SystemExit) as exit_info:
                    module.run()
            self.assertEqual(exit_info.exception.code, 0)
            self.assertEqual((output_parent / "image.jpg").read_bytes(), b"upscaled-image")
            self.assertEqual(browse.call_args.kwargs["output_dir"], str(output_parent))

    def test_get_image_infos_full_run_writes_styles_shapes_and_amounts(self):
        module = self.info_script
        options = {
            "select[data-name='artStyle']": ["Photo", "Sketch"],
            "select[data-name='shape']": ["Square", "Portrait"],
            "select[data-name='numImages']": ["1", "2"],
        }

        class FakeFrame:
            def locator(self, selector):
                return FakeOption(options[selector])

        class FakePage:
            def goto(self, _url):
                return None

            def frame_locator(self, _selector):
                return FakeFrame()

        class FakeBrowser:
            def new_page(self):
                return FakePage()

        with TemporaryDirectory() as temp_root:
            module.tmp_path = temp_root
            with patch.object(module, "prepare_image_site"):
                module.run(FakeBrowser())
            self.assertEqual(
                (Path(temp_root) / "styles.txt").read_text(), str(options["select[data-name='artStyle']"])
            )
            self.assertEqual(
                (Path(temp_root) / "shapes.txt").read_text(), str(options["select[data-name='shape']"])
            )
            self.assertEqual(
                (Path(temp_root) / "numbers.txt").read_text(), str(options["select[data-name='numImages']"])
            )

    def test_image_info_entrypoint_toggles_headless_and_gui(self):
        helper_browser = modules["fabs_lib_playwright"]
        helper_generation = modules["fabs_lib_image_generation"]

        class FakeFrame:
            def locator(self, _selector):
                return FakeOption(["First", "Second"])

        class FakePage:
            def goto(self, _url):
                return None

            def frame_locator(self, _selector):
                return FakeFrame()

        class FakeBrowser:
            def new_page(self):
                return FakePage()

        for gui, expected_headless in ((False, True), (True, False)):
            with TemporaryDirectory(prefix="image_health_") as temp_root:
                root = Path(temp_root)
                user = root.name.removeprefix("image_")
                with (
                    patch("getpass.getuser", return_value=user),
                    patch.object(
                        helper_browser,
                        "start_browser",
                        return_value=BrowserContext(FakeBrowser()),
                    ) as start,
                    patch.object(helper_generation, "prepare_image_site"),
                    patch("os.system"),
                    patch.dict(environ, {"gen_url": "https://example.invalid"}),
                    patch(
                        "sys.argv",
                        ["get_image_infos.py"] + (["--gui"] if gui else []),
                    ),
                    redirect_stdout(StringIO()),
                    redirect_stderr(StringIO()),
                ):
                    run_path(str(ROOT / "get_image_infos.py"), run_name="__main__")
                self.assertEqual(start.call_args.kwargs["headless"], expected_headless)
                self.assertTrue((root / "styles.txt").is_file())

    def test_image_api_endpoint_routes_single_and_multiple_image_runs(self):
        client = TestClient(self.api.app)
        one_image = SimpleNamespace(
            returncode=0,
            stderr="",
            stdout=b64encode(FIXTURE_IMAGE).decode("ascii") + "\n",
        )
        with patch.object(self.api.subprocess, "run", return_value=one_image) as run:
            response = client.get(
                "/generate",
                params={
                    "prompt": "test",
                    "negative_prompt": "test",
                    "shape": "square",
                    "style": "test",
                    "amount": 1,
                    "timeout": 5,
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.content, FIXTURE_IMAGE)
        command = run.call_args.args[0]
        self.assertIn("--negative-prompt", command)
        self.assertIn("--shape", command)
        self.assertIn("--style", command)
        self.assertIn("--upscale", command)

        two_images = SimpleNamespace(
            returncode=0,
            stderr="",
            stdout="\n".join(
                b64encode(image).decode("ascii")
                for image in (FIXTURE_IMAGE, b"second-image")
            ),
        )
        with patch.object(self.api.subprocess, "run", return_value=two_images):
            response = client.get(
                "/generate",
                params={"prompt": "test", "amount": 2, "timeout": 5},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["images"],
            [
                b64encode(FIXTURE_IMAGE).decode("ascii"),
                b64encode(b"second-image").decode("ascii"),
            ],
        )

        partial_image = SimpleNamespace(
            returncode=1,
            stderr="One upscale failed.",
            stdout=b64encode(FIXTURE_IMAGE).decode("ascii") + "\n",
        )
        with patch.object(self.api.subprocess, "run", return_value=partial_image):
            response = client.get(
                "/generate",
                params={"prompt": "test", "amount": 2, "timeout": 5},
            )
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.content, FIXTURE_IMAGE)


if __name__ == "__main__":
    main()
