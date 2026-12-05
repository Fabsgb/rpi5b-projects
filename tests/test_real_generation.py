from base64 import b64decode, b64encode
from io import BytesIO
from os import environ, pathsep
from pathlib import Path
from shutil import copyfile
from subprocess import run
from sys import executable
from tempfile import TemporaryDirectory, gettempdir
from unittest import TestCase, main
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


class RealGeneration(TestCase):

    def test_generation_with_real_env_and_proxy(self):
        env = environ.copy()
        env["PYTHONPATH"] = pathsep.join(
            part
            for part in (str(ROOT / "my-libs"), env.get("PYTHONPATH", ""))
            if part
        )
        for output_mode in ("base64", "file"):
            with self.subTest(output=output_mode):
                with TemporaryDirectory(
                    prefix="real-generation-"
                ) as temp_dir:
                    output_dir = Path(temp_dir) / "output"
                    command = [
                        executable,
                        str(ROOT / "image_generator.py"),
                        "--prompt",
                        "test",
                        "--negative-prompt",
                        "test",
                        "--amount",
                        "2",
                        "--timeout",
                        "300",
                        "--shape",
                        "square",
                        "--i-know-what-i-am-doing",
                    ]
                    if output_mode == "base64":
                        command.append("-b64")
                    else:
                        command.extend(
                            ["--info-file", "--output-dir", str(output_dir)]
                        )

                    result = run(
                        command,
                        cwd=ROOT,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=360,
                    )
                    self.assertEqual(
                        result.returncode,
                        0,
                        f"Generation failed:\n{result.stderr}",
                    )

                    if output_mode == "base64":
                        encoded_images = [
                            line.strip()
                            for line in result.stdout.splitlines()
                            if line.strip()
                        ]
                        self.assertGreaterEqual(
                            len(encoded_images),
                            1,
                            f"No Base64 images returned: {result.stdout}",
                        )
                        image_bytes = [
                            b64decode(image, validate=True)
                            for image in encoded_images
                        ]
                    else:
                        image_paths = [
                            Path(line.strip())
                            for line in result.stdout.splitlines()
                            if line.strip()
                        ]
                        self.assertGreaterEqual(
                            len(image_paths),
                            1,
                            f"No image paths returned: {result.stdout}",
                        )
                        self.assertEqual(
                            len({path.parent.resolve() for path in image_paths}),
                            1,
                            f"Images are in different folders: {image_paths}",
                        )
                        for image_path in image_paths:
                            self.assertTrue(image_path.is_file(), str(image_path))
                        image_bytes = [path.read_bytes() for path in image_paths]
                        self.assertTrue(
                            list(output_dir.glob("*.txt")),
                            f"No .txt info file found in {output_dir}",
                        )

                    for data in image_bytes:
                        with Image.open(BytesIO(data)) as img:
                            img.verify()
                        with Image.open(BytesIO(data)) as img:
                            img.load()
                            self.assertGreater(img.width, 0)
                            self.assertEqual(img.width, img.height)

    def test_generation_with_real_env_and_proxy_and_upscaling(self):
        env = environ.copy()
        env["PYTHONPATH"] = pathsep.join(
            part
            for part in (str(ROOT / "my-libs"), env.get("PYTHONPATH", ""))
            if part
        )
        for output_mode in ("base64", "file"):
            with self.subTest(output=output_mode):
                with TemporaryDirectory(
                    prefix="real-generation-upscale-"
                ) as temp_dir:
                    output_dir = Path(temp_dir) / "output"
                    command = [
                        executable,
                        str(ROOT / "image_generator.py"),
                        "--prompt",
                        "test",
                        "--negative-prompt",
                        "test",
                        "--amount",
                        "2",
                        "--timeout",
                        "300",
                        "--shape",
                        "square",
                        "--i-know-what-i-am-doing",
                        "--upscale",
                        "--upscale-timeout",
                        "150",
                    ]
                    if output_mode == "base64":
                        command.append("-b64")
                    else:
                        command.extend(
                            ["--info-file", "--output-dir", str(output_dir)]
                        )

                    result = run(
                        command,
                        cwd=ROOT,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=360,
                    )
                    self.assertEqual(
                        result.returncode,
                        0,
                        f"Generation with upscaling failed:\n{result.stderr}",
                    )

                    if output_mode == "base64":
                        encoded_images = [
                            line.strip()
                            for line in result.stdout.splitlines()
                            if line.strip()
                        ]
                        self.assertGreaterEqual(
                            len(encoded_images),
                            1,
                            f"No Base64 images returned: {result.stdout}",
                        )
                        image_bytes = [
                            b64decode(image, validate=True)
                            for image in encoded_images
                        ]
                    else:
                        image_paths = [
                            Path(line.strip())
                            for line in result.stdout.splitlines()
                            if line.strip()
                        ]
                        self.assertGreaterEqual(
                            len(image_paths),
                            1,
                            f"No image paths returned: {result.stdout}",
                        )
                        self.assertEqual(
                            len({path.parent.resolve() for path in image_paths}),
                            1,
                            f"Images are in different folders: {image_paths}",
                        )
                        for image_path in image_paths:
                            self.assertTrue(image_path.is_file(), str(image_path))
                        image_bytes = [path.read_bytes() for path in image_paths]
                        self.assertTrue(
                            list(output_dir.glob("*.txt")),
                            f"No .txt info file found in {output_dir}",
                        )

                    for data in image_bytes:
                        with Image.open(BytesIO(data)) as img:
                            img.verify()
                        with Image.open(BytesIO(data)) as img:
                            img.load()
                            self.assertGreater(img.width, 0)
                            self.assertEqual(img.width, img.height)

    def test_upscaling_with_env_and_proxy(self):
        env = environ.copy()
        env["PYTHONPATH"] = pathsep.join(
            part
            for part in (str(ROOT / "my-libs"), env.get("PYTHONPATH", ""))
            if part
        )
        source = BytesIO()
        Image.new("RGB", (16, 16), color="white").save(source, format="JPEG")
        encoded_source = b64encode(source.getvalue()).decode("ascii")

        screenshot_path = Path(
            environ.get(
                "UPSCALE_ERROR_SCREENSHOT",
                str(Path(gettempdir()) / "upscale-error-screenshot.png"),
            )
        )
        for output_mode in ("file", "base64"):
            with self.subTest(output=output_mode):
                with TemporaryDirectory(prefix="upscale-test-") as temp_dir:
                    temp_path = Path(temp_dir)
                    output_path = temp_path / "upscaled.jpg"
                    command = [
                        executable,
                        str(ROOT / "upscale_image.py"),
                        "--image",
                        encoded_source,
                        "--timeout",
                        "300",
                        "--disable-proxy-warning",
                    ]
                    if output_mode == "base64":
                        command.append("-b64")
                    else:
                        command.extend(["--output-dir", str(output_path)])

                    result = run(
                        command,
                        cwd=ROOT,
                        env=env,
                        capture_output=True,
                        text=True,
                        timeout=360,
                    )

                    screenshot = temp_path / "error_screenshot.png"
                    screenshot_note = ""
                    if (
                        output_mode == "file"
                        and result.returncode != 0
                        and screenshot.is_file()
                    ):
                        screenshot_path.parent.mkdir(
                            parents=True, exist_ok=True
                        )
                        copyfile(screenshot, screenshot_path)
                        screenshot_note = (
                            f"\nError screenshot saved to {screenshot_path}"
                        )

                    self.assertEqual(
                        result.returncode,
                        0,
                        f"Upscaling failed:\n{result.stderr}{screenshot_note}",
                    )

                    if output_mode == "base64":
                        try:
                            upscaled_image = b64decode(
                                result.stdout.strip(), validate=True
                            )
                        except Exception as exc:
                            self.fail(
                                f"Upscaling returned invalid Base64: {exc}\n"
                                f"{result.stderr}"
                            )
                    else:
                        self.assertEqual(
                            Path(result.stdout.strip()).resolve(),
                            output_path.resolve(),
                            f"Unexpected output path:\n{result.stdout}",
                        )
                        self.assertTrue(output_path.is_file())
                        upscaled_image = output_path.read_bytes()

                    self.assertGreater(
                        len(upscaled_image),
                        100,
                        "Upscaled image is empty or truncated",
                    )
                    with Image.open(BytesIO(upscaled_image)) as img:
                        img.verify()
                    with Image.open(BytesIO(upscaled_image)) as img:
                        img.load()
                        width, height = img.size
                        self.assertGreater(width, 0)
                        self.assertGreater(height, 0)
                        self.assertGreater(
                            max(width, height),
                            1,
                            "Upscaled image was not enlarged",
                        )


if __name__ == "__main__":
    main()