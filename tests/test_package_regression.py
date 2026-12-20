"""Offline regression tests of the real ATLAS scripts on synthetic inputs."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
NAME = "atlas-ci-fixture"
VERSION = "1.1.0"
SKILLS = (
    "atlas-agentic", "atlas-architecture", "atlas-build-debug",
    "atlas-business", "atlas-core", "atlas-frontend", "atlas-quality",
    "atlas-security", "atlas-toolchain",
)
ADAPTERS = (
    "AGENTS.md", "CLAUDE.md", "GEMINI.md",
    ".github/copilot-instructions.md", "adapters/chatgpt/INSTRUCTIONS.md",
    "adapters/gemini/GEM_INSTRUCTIONS.md", "docs/PLATFORM_COMPATIBILITY.md",
)


class PackageRegressionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "scripts").mkdir()
        for name in ("validate_plugin.py", "package_plugin.py", "export_adapters.py"):
            shutil.copyfile(SCRIPTS / name, self.root / "scripts" / name)
        self.manifest = {
            "$schema": "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json",
            "name": NAME,
            "version": VERSION,
            "extensions": {"com.openai": {"interface": {
                "displayName": "Synthetic ATLAS fixture",
                "shortDescription": "Test only",
                "category": "Developer Tools",
            }}},
        }
        self.write_manifest()
        self.gemini = {"name": NAME, "version": VERSION, "contextFileName": "GEMINI.md"}
        self.write("gemini-extension.json", json.dumps(self.gemini))
        for name in SKILLS:
            self.write(f"skills/{name}/SKILL.md",
                       f"---\nname: {name}\ndescription: Synthetic test skill\n---\n")
        self.write("skills/atlas-core/references/example.md", "Synthetic reference\n")
        for path in ADAPTERS:
            self.write(path, "Synthetic adapter\n")
        self.write("private-fixture.txt", "Synthetic non-runtime marker\n")
        self.write("skills/atlas-core/__pycache__/fixture.pyc", "Synthetic cache marker\n")

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def write_manifest(self):
        self.write("plugin.json", json.dumps(self.manifest))

    def run_script(self, name):
        return subprocess.run(
            [sys.executable, str(self.root / "scripts" / name)],
            cwd=self.root, capture_output=True, text=True, timeout=15, check=False,
        )

    def assert_rejected(self, message):
        result = self.run_script("validate_plugin.py")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, result.stdout)
        self.assertNotIn("PASS:", result.stdout)

    def test_valid_manifest_and_nine_skills(self):
        result = self.run_script("validate_plugin.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("9 skills structurally checked", result.stdout)

    def test_invalid_json(self):
        self.write("plugin.json", "{")
        self.assert_rejected("invalid plugin.json")

    def test_wrong_schema(self):
        self.manifest["$schema"] = "invalid"
        self.write_manifest()
        self.assert_rejected("missing/wrong Agent Plugins 1.0 schema")

    def test_unsafe_plugin_name(self):
        self.manifest["name"] = "../outside"
        self.write_manifest()
        self.assert_rejected("invalid plugin name")

    def test_invalid_version(self):
        self.manifest["version"] = "not-a-version"
        self.write_manifest()
        self.assert_rejected("missing/invalid semver")

    def test_missing_skill(self):
        (self.root / "skills/atlas-core/SKILL.md").unlink()
        self.assert_rejected("expected nine skills, found 8")

    def test_missing_frontmatter(self):
        self.write("skills/atlas-core/SKILL.md", "No frontmatter\n")
        self.assert_rejected("missing frontmatter")

    def test_skill_folder_name_mismatch(self):
        self.write("skills/atlas-core/SKILL.md",
                   "---\nname: wrong-name\ndescription: Test\n---\n")
        self.assert_rejected("skill name must match folder")

    def test_missing_description(self):
        self.write("skills/atlas-core/SKILL.md", "---\nname: atlas-core\n---\n")
        self.assert_rejected("missing description")

    def test_missing_adapter(self):
        (self.root / "AGENTS.md").unlink()
        self.assert_rejected("missing adapter AGENTS.md")

    def test_gemini_version_mismatch(self):
        self.gemini["version"] = "9.9.9"
        self.write("gemini-extension.json", json.dumps(self.gemini))
        self.assert_rejected("gemini extension manifest mismatch")

    def test_invalid_package_does_not_build(self):
        (self.root / "skills/atlas-core/SKILL.md").unlink()
        result = self.run_script("package_plugin.py")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.root / "dist").exists())

    def test_runtime_archive_exact_members_and_contents(self):
        result = self.run_script("package_plugin.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        archive = self.root / "dist" / f"{NAME}-v{VERSION}.zip"
        expected = ["plugin.json", *(f"skills/{n}/SKILL.md" for n in SKILLS),
                    "skills/atlas-core/references/example.md"]
        with zipfile.ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            self.assertCountEqual(z.namelist(), [f"{NAME}/{p}" for p in expected])
            for path in expected:
                with self.subTest(path=path):
                    self.assertEqual(z.read(f"{NAME}/{path}"), (self.root / path).read_bytes())

    def test_claude_adapter_archives(self):
        result = self.run_script("export_adapters.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = self.root / "dist/claude-skills"
        self.assertCountEqual([p.name for p in output.glob("*.zip")],
                              [f"{n}.zip" for n in SKILLS])
        for name in SKILLS:
            with self.subTest(skill=name), zipfile.ZipFile(output / f"{name}.zip") as z:
                expected = [f"{name}/SKILL.md"]
                if name == "atlas-core":
                    expected.append(f"{name}/references/example.md")
                self.assertIsNone(z.testzip())
                self.assertCountEqual(z.namelist(), expected)
                for path in expected:
                    self.assertEqual(z.read(path), (self.root / "skills" / path).read_bytes())


    def make_external_link(self, path):
        # Only synthetic fixture data is used; the target is outside the project.
        external = tempfile.TemporaryDirectory()
        self.addCleanup(external.cleanup)
        source = self.root / path
        target = Path(external.name) / source.name
        is_dir = source.is_dir()
        shutil.move(str(source), str(target))
        source.symlink_to(target, target_is_directory=is_dir)
        self.assertTrue(source.is_symlink())
        self.assertFalse(target.resolve().is_relative_to(self.root.resolve()))

    def assert_symlink_rejected(self, script):
        self.assertFalse((self.root / "dist").exists())
        result = self.run_script(script)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FAIL: symlink in package source", result.stdout + result.stderr)
        self.assertFalse((self.root / "dist").exists())

    def test_package_rejects_linked_manifest(self):
        self.make_external_link("plugin.json")
        self.assert_symlink_rejected("package_plugin.py")

    def test_package_rejects_linked_skills_root(self):
        self.make_external_link("skills")
        self.assert_symlink_rejected("package_plugin.py")

    def test_package_rejects_linked_reference(self):
        self.make_external_link("skills/atlas-core/references/example.md")
        self.assert_symlink_rejected("package_plugin.py")

    def test_export_rejects_linked_skills_root(self):
        self.make_external_link("skills")
        self.assert_symlink_rejected("export_adapters.py")

    def test_export_rejects_linked_reference(self):
        self.make_external_link("skills/atlas-core/references/example.md")
        self.assert_symlink_rejected("export_adapters.py")


    def assert_linked_output_rejected(self, script, link_path, archive_path):
        external = tempfile.TemporaryDirectory()
        self.addCleanup(external.cleanup)
        link = self.root / link_path
        archive = self.root / archive_path
        target = Path(external.name) / "target"
        is_dir = link != archive
        external_archive = target / archive.relative_to(link) if is_dir else target
        external_archive.parent.mkdir(parents=True, exist_ok=True)
        marker = b"Synthetic external file; must not be overwritten"
        external_archive.write_bytes(marker)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=is_dir)

        result = self.run_script(script)
        self.assertTrue(external_archive.read_bytes() == marker,
                        "external output sentinel was overwritten")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("FAIL: symlink in package output", result.stdout + result.stderr)
        self.assertEqual(
            [p for p in Path(external.name).rglob("*") if p.is_file()],
            [external_archive],
        )

    def test_package_rejects_linked_output_directory(self):
        self.assert_linked_output_rejected(
            "package_plugin.py", "dist", f"dist/{NAME}-v{VERSION}.zip")

    def test_package_rejects_linked_output_archive(self):
        archive = f"dist/{NAME}-v{VERSION}.zip"
        self.assert_linked_output_rejected("package_plugin.py", archive, archive)

    def test_export_rejects_linked_dist_directory(self):
        self.assert_linked_output_rejected(
            "export_adapters.py", "dist", "dist/claude-skills/atlas-toolchain.zip")

    def test_export_rejects_linked_adapter_directory(self):
        self.assert_linked_output_rejected(
            "export_adapters.py", "dist/claude-skills", "dist/claude-skills/atlas-toolchain.zip")

    def test_export_rejects_linked_output_archive_before_writing_any(self):
        archive = "dist/claude-skills/atlas-toolchain.zip"
        self.assert_linked_output_rejected("export_adapters.py", archive, archive)
        self.assertEqual(list((self.root / "dist/claude-skills").glob("*.zip")),
                         [self.root / archive])


if __name__ == "__main__":
    unittest.main()
