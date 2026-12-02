import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("bash"), "bash is required")
class BuildCollectionTests(unittest.TestCase):
    def build(self, repo: Path) -> None:
        subprocess.run(["bash", str(repo / "scripts/build_collection.sh")], check=True, capture_output=True, text=True)

    def make_repo(self, folder: str) -> Path:
        repo = Path(folder)
        (repo / "scripts").mkdir()
        shutil.copy(ROOT / "scripts/build_collection.sh", repo / "scripts/build_collection.sh")
        (repo / "galaxy.yml").write_text("namespace: cisco\nname: aipod\nversion: 0.0.1\n")
        (repo / "plugins/module_utils").mkdir(parents=True)
        (repo / "shared").mkdir()
        (repo / "shared/__init__.py").write_text("")
        (repo / "schemas").mkdir()
        (repo / "schemas/nd-cluster.schema.json").write_text("{}")
        (repo / "playbooks/domains").mkdir(parents=True)
        (repo / "playbooks/deploy_aipod.yml").write_text("---\n")
        (repo / "playbooks/domains/compute.yml").write_text("---\n")
        (repo / "05-subsystem/automation/roles/example_role/tasks").mkdir(parents=True)
        return repo

    def test_rebuild_keeps_installed_collections_and_replaces_cisco_aipod(self):
        # ansible-galaxy installs into the first collections_path entry, build/collection, before the rebuild runs.
        with tempfile.TemporaryDirectory() as folder:
            repo = self.make_repo(folder)
            collections = repo / "build/collection/ansible_collections"
            (collections / "cisco/intersight").mkdir(parents=True)
            (collections / "cisco/intersight/galaxy.yml").write_text("installed")
            (collections / "community/general").mkdir(parents=True)
            (collections / "cisco/aipod/roles").mkdir(parents=True)
            (collections / "cisco/aipod/roles/removed_role").symlink_to(repo)
            self.build(repo)
            self.assertEqual((collections / "cisco/intersight/galaxy.yml").read_text(), "installed")
            self.assertTrue((collections / "community/general").is_dir())
            self.assertFalse((collections / "cisco/aipod/roles/removed_role").exists())
            self.assertTrue((collections / "cisco/aipod/roles/example_role").is_symlink())
            self.build(repo)
            self.assertEqual((collections / "cisco/intersight/galaxy.yml").read_text(), "installed")


if __name__ == "__main__":
    unittest.main()
