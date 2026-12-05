from os import environ, pathsep
from pathlib import Path
from subprocess import run
from sys import executable
from tempfile import TemporaryDirectory
from unittest import TestCase, main


ROOT = Path(__file__).resolve().parents[1]


class LiveImageGeneration(TestCase):
    def test_remote_generation_starts_browser_and_saves_image(self):
        prompt = environ.get("LIVE_IMAGE_PROMPT", "test")
        with TemporaryDirectory(prefix="live-image-generation-") as temp_dir:
            output_dir = Path(temp_dir) / "output"
            env = environ.copy()
            env["PYTHONPATH"] = pathsep.join(
                part
                for part in (str(ROOT / "my-libs"), env.get("PYTHONPATH", ""))
                if part
            )
            result = run(
                [
                    executable,
                    str(ROOT / "image_generator.py"),
                    "--prompt",
                    prompt,
                    "--amount",
                    "1",
                    "--timeout",
                    "300",
                    "--override",
                    "--i-know-what-i-am-doing",
                    "--disable-proxy-warning",
                    "--output-dir",
                    str(output_dir),
                    "--upscale",
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=360,
                check=False,
            )

            self.assertIn(result.returncode, {0, 1}, result.stderr)
            image_path = output_dir / "image.jpg"
            self.assertTrue(image_path.is_file(), result.stdout + result.stderr)
            image = image_path.read_bytes()
            self.assertGreater(len(image), 100, "Generated image file is empty or truncated.")
            image_signatures = (
                b"\xff\xd8\xff",
                b"\x89PNG\r\n\x1a\n",
                b"GIF87a",
                b"GIF89a",
                b"RIFF",
            )
            self.assertTrue(
                any(image.startswith(signature) for signature in image_signatures),
                f"Output does not look like a supported image: {image[:16]!r}",
            )


if __name__ == "__main__":
    main()
