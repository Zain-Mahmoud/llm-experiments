import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "tools" / "annotator.html"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class PageTests(unittest.TestCase):
    def test_the_page_script_is_valid_javascript(self):
        script = re.findall(r"<script>(.*?)</script>", PAGE.read_text(encoding="utf-8"), re.DOTALL)[-1]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "page.js"
            path.write_text(script, encoding="utf-8")
            result = subprocess.run([NODE, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(os.environ.get("JSDOM_DIR"), "set JSDOM_DIR to a folder whose node_modules has jsdom")
    def test_the_page_behaves(self):
        result = subprocess.run(
            [NODE, str(ROOT / "tests" / "js" / "page_check.cjs")], capture_output=True, text=True, env=os.environ
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
