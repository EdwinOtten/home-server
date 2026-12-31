import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("backup-state.sh")


class RemoteAccessBackupTests(unittest.TestCase):
    def test_creates_verified_archive_with_caddy_and_tailscale_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_root = root / "state"
            backups = root / "backups"
            (state_root / "data").mkdir(parents=True)
            (state_root / "config").mkdir(parents=True)
            (state_root / "tailscale").mkdir(parents=True)
            backups.mkdir()
            (state_root / "data" / "cert.json").write_text("cert", encoding="utf-8")
            (state_root / "config" / "autosave.json").write_text("cfg", encoding="utf-8")
            (state_root / "tailscale" / "tailscaled.state").write_text("state", encoding="utf-8")

            subprocess.run(
                ["/bin/sh", str(SCRIPT)],
                check=True,
                env={
                    "PATH": "/usr/bin:/bin",
                    "STATE_ROOT": str(state_root),
                    "BACKUP_DIR": str(backups),
                },
                capture_output=True,
                text=True,
            )

            archives = sorted(backups.glob("remote-access-state-*.tar.gz"))
            self.assertEqual(len(archives), 1)

            with tarfile.open(archives[0], mode="r:gz") as archive:
                self.assertIn("data/cert.json", archive.getnames())
                self.assertIn("config/autosave.json", archive.getnames())
                self.assertIn("tailscale/tailscaled.state", archive.getnames())

    def test_keeps_only_four_latest_backups(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_root = root / "state"
            backups = root / "backups"
            (state_root / "data").mkdir(parents=True)
            (state_root / "config").mkdir(parents=True)
            (state_root / "tailscale").mkdir(parents=True)
            backups.mkdir()
            (state_root / "data" / "cert.json").write_text("cert", encoding="utf-8")
            (state_root / "config" / "autosave.json").write_text("cfg", encoding="utf-8")
            (state_root / "tailscale" / "tailscaled.state").write_text("state", encoding="utf-8")

            for stamp in ("20240101T000000Z", "20240102T000000Z", "20240103T000000Z", "20240104T000000Z"):
                (backups / f"remote-access-state-{stamp}.tar.gz").write_text("old", encoding="utf-8")

            subprocess.run(
                ["/bin/sh", str(SCRIPT)],
                check=True,
                env={
                    "PATH": "/usr/bin:/bin",
                    "STATE_ROOT": str(state_root),
                    "BACKUP_DIR": str(backups),
                },
                capture_output=True,
                text=True,
            )

            archives = sorted(backups.glob("remote-access-state-*.tar.gz"))
            self.assertEqual(len(archives), 4)


if __name__ == "__main__":
    unittest.main()
