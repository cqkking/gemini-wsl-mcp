import tempfile
import unittest
from pathlib import Path

import server


class SafeModeSensitivePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_root = server.WORKSPACE_ROOT
        self._orig_unrestricted = server.UNRESTRICTED_MODE
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        server.WORKSPACE_ROOT = self.root
        server.UNRESTRICTED_MODE = False

        # Populate test workspace with normal + sensitive files
        (self.root / "app.py").write_text("TOKEN_HINT = 'public-code'\n", encoding="utf-8")
        (self.root / ".env").write_text("SECRET_MARKER=super-secret-env\n", encoding="utf-8")
        (self.root / ".env.local").write_text("SECRET_MARKER=local-env\n", encoding="utf-8")
        (self.root / ".env.example").write_text("SECRET_MARKER=example-template\n", encoding="utf-8")
        (self.root / ".ssh").mkdir()
        (self.root / ".ssh" / "id_rsa").write_text("SECRET_MARKER=ssh-key\n", encoding="utf-8")
        (self.root / ".aws").mkdir()
        (self.root / ".aws" / "credentials").write_text("SECRET_MARKER=aws-cred\n", encoding="utf-8")
        (self.root / "certs").mkdir()
        (self.root / "certs" / "tls.key").write_text("SECRET_MARKER=tls-key\n", encoding="utf-8")
        (self.root / "certs" / "ca.pem").write_text("SECRET_MARKER=ca-pem\n", encoding="utf-8")
        (self.root / "tokens.json").write_text('{"access_tokens": {}}\n', encoding="utf-8")

    def tearDown(self) -> None:
        server.WORKSPACE_ROOT = self._orig_root
        server.UNRESTRICTED_MODE = self._orig_unrestricted
        self._td.cleanup()

    def test_blocks_sensitive_paths_in_safe_mode(self) -> None:
        blocked = [
            ".env",
            ".env.local",
            ".ssh/id_rsa",
            ".aws/credentials",
            "certs/tls.key",
            "certs/ca.pem",
            "tokens.json",
        ]
        for rel in blocked:
            with self.subTest(rel=rel):
                with self.assertRaises(ValueError):
                    server._safe_path(rel)

    def test_blocks_workspace_escape_in_safe_mode(self) -> None:
        with self.assertRaises(ValueError):
            server._safe_path("../outside.txt")

    def test_allows_normal_and_env_templates_in_safe_mode(self) -> None:
        self.assertEqual(server._safe_path("app.py"), self.root / "app.py")
        self.assertEqual(server._safe_path(".env.example"), self.root / ".env.example")
        self.assertIn("example-template", server.read_file(".env.example"))

    def test_search_text_excludes_sensitive_files_in_safe_mode(self) -> None:
        out = server.search_text("SECRET_MARKER", ".")
        self.assertIn(".env.example", out)
        self.assertNotIn("super-secret-env", out)
        self.assertNotIn("local-env", out)
        self.assertNotIn("ssh-key", out)
        self.assertNotIn("aws-cred", out)
        self.assertNotIn("tls-key", out)
        self.assertNotIn("ca-pem", out)

    def test_unrestricted_mode_allows_sensitive_paths(self) -> None:
        server.UNRESTRICTED_MODE = True
        self.assertEqual(server._safe_path(".env"), self.root / ".env")
        self.assertEqual(server._safe_path(".ssh/id_rsa"), self.root / ".ssh" / "id_rsa")
        self.assertEqual(server._safe_path("certs/tls.key"), self.root / "certs" / "tls.key")


if __name__ == "__main__":
    unittest.main()
