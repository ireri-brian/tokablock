import tempfile
import unittest
from pathlib import Path

from bot import BotError, _read_output_tail, validate_plan


class ValidatePlanTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path.cwd()

    def test_accepts_relative_file(self):
        plan = validate_plan(
            {
                "files": [{"path": "src/main.py", "content": "print('hello')"}],
                "complete": False,
            },
            self.workspace,
        )
        self.assertEqual(plan["files"][0]["path"], "src/main.py")

    def test_rejects_paths_outside_project(self):
        for path in ("../outside.py", ".git/config"):
            with self.subTest(path=path):
                with self.assertRaises(BotError):
                    validate_plan(
                        {"files": [{"path": path, "content": ""}], "complete": False},
                        self.workspace,
                    )

    def test_rejects_invalid_windows_filename(self):
        with self.assertRaises(BotError):
            validate_plan(
                {"files": [{"path": "src/bad:name.py", "content": ""}], "complete": False},
                self.workspace,
            )

    def test_rejects_duplicate_targets(self):
        with self.assertRaises(BotError):
            validate_plan(
                {
                    "files": [
                        {"path": "src/main.py", "content": "a"},
                        {"path": "src/main.py", "content": "b"},
                    ],
                    "complete": False,
                },
                self.workspace,
            )

    def test_rejects_multiline_terminal_commands(self):
        with self.assertRaises(BotError):
            validate_plan(
                {
                    "files": [{"path": "main.py", "content": ""}],
                    "complete": False,
                    "commands": ["python -m unittest\nRemove-Item -Recurse ."],
                },
                self.workspace,
            )

    def test_rejects_non_allowlisted_commands(self):
        with self.assertRaises(BotError):
            validate_plan(
                {
                    "files": [{"path": "main.py", "content": ""}],
                    "complete": False,
                    "commands": ["Remove-Item -Recurse ."],
                },
                self.workspace,
            )

    def test_accepts_empty_files_only_for_completed_plan(self):
        plan = validate_plan({"files": [], "complete": True}, self.workspace)
        self.assertTrue(plan["complete"])

    def test_reads_powershell_utf16_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "output.log"
            path.write_bytes("Tests passed".encode("utf-16"))
            self.assertEqual(_read_output_tail(path), "Tests passed")


if __name__ == "__main__":
    unittest.main()
