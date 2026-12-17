import unittest
from pathlib import Path

from bot import BotError, validate_plan


class ValidatePlanTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path.cwd()

    def test_accepts_relative_file(self):
        plan = validate_plan(
            {"files": [{"path": "src/main.py", "content": "print('hello')"}]},
            self.workspace,
        )
        self.assertEqual(plan["files"][0]["path"], "src/main.py")

    def test_rejects_paths_outside_project(self):
        for path in ("../outside.py", ".git/config"):
            with self.subTest(path=path):
                with self.assertRaises(BotError):
                    validate_plan({"files": [{"path": path, "content": ""}]}, self.workspace)

    def test_rejects_invalid_windows_filename(self):
        with self.assertRaises(BotError):
            validate_plan(
                {"files": [{"path": "src/bad:name.py", "content": ""}]},
                self.workspace,
            )

    def test_rejects_duplicate_targets(self):
        with self.assertRaises(BotError):
            validate_plan(
                {
                    "files": [
                        {"path": "src/main.py", "content": "a"},
                        {"path": "src/main.py", "content": "b"},
                    ]
                },
                self.workspace,
            )

    def test_rejects_multiline_terminal_commands(self):
        with self.assertRaises(BotError):
            validate_plan(
                {
                    "files": [{"path": "main.py", "content": ""}],
                    "commands": ["python -m unittest\nRemove-Item -Recurse ."],
                },
                self.workspace,
            )


if __name__ == "__main__":
    unittest.main()
