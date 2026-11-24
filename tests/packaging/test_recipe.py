"""Exercise the real Conan CLI without remotes or a compiler installation.

Run with: python3 tests/packaging/test_recipe.py
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("conan"), "Conan 2 is required")
class RecipeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="acpp-conan-test-")
        cls.root = Path(cls.temp.name)
        cls.env = dict(os.environ, CONAN_HOME=str(cls.root / "cache"))
        cls.profile = cls.root / "profile"
        cls.profile.write_text(
            "[settings]\nos=Linux\narch=x86_64\ncompiler=clang\n"
            "compiler.version=19\ncompiler.libcxx=libstdc++11\n"
            "compiler.cppstd=17\nbuild_type=Release\n"
            "[conf]\ntools.cmake.cmaketoolchain:generator=Ninja\n"
            "tools.system.package_manager:mode=report\n"
        )
        for version in ("18.1.8", "19.1.7", "22.1.0"):
            subprocess.run(
                ["conan", "export", "recipes/clang-cpp-system", "--version", version],
                cwd=REPO, env=cls.env, text=True, capture_output=True, check=True,
            )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def conan(self, *args, cwd=REPO, success=True):
        result = subprocess.run(
            ["conan", *args], cwd=cwd, env=self.env,
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stderr

    def graph(self, *args, llvm_version=None, success=True):
        options = ["-o", f"&:llvm_version={llvm_version}"] if llvm_version else []
        result = self.conan(
            "graph", "info", ".", "-pr:h", str(self.profile), "-pr:b", str(self.profile),
            "--no-remote", "--format=json", *options, *args, success=success,
        )
        return json.loads(result)["graph"]["nodes"] if success else result

    def test_default_configuration(self):
        nodes = self.graph()
        node = nodes["0"]
        self.assertIsNone(node["info_invalid"])
        self.assertEqual(node["options"]["with_cuda"], "True")
        wrappers = {(dep["context"], dep["options"]["development"]) for dep in nodes.values()
                    if dep["ref"].startswith("clang-cpp-system/19.1.7#")}
        self.assertEqual(wrappers, {("host", "False"), ("build", "True")})

    def test_explicit_llvm_version_must_be_supported_and_exact(self):
        self.assertIn("exact installed LLVM release", self.graph(llvm_version="19", success=False))
        self.assertIn("exact installed LLVM release", self.graph(llvm_version="0", success=False))
        self.assertIn("LLVM 15 through 21", self.graph(llvm_version="14.0.6", success=False))
        self.assertIn("exact installed LLVM release", self.graph("-s:h", "os=Macos")["0"]["info_invalid"])

    def test_package_identity(self):
        self.assertEqual(self.graph()["0"]["package_id"],
                         self.graph(llvm_version="19.1.7")["0"]["package_id"])
        ids = {
            self.graph()["0"]["package_id"],
            self.graph(llvm_version="18.1.8")["0"]["package_id"],
            self.graph("-o", "&:with_cuda=False")["0"]["package_id"],
            self.graph("-o", "&:package_llvm_tools=False")["0"]["package_id"],
        }
        self.assertEqual(len(ids), 4, "LLVM and payload variants must not share binaries")

    def test_invalid_platform_and_cpp_standard(self):
        self.assertIn("native Linux and macOS", self.graph("-s:h", "os=Windows")["0"]["info_invalid"])
        self.assertTrue(self.graph("-s:h", "compiler.cppstd=14")["0"]["info_invalid"])

    def test_consumers_track_llvm_variant(self):
        self.conan("export", ".")
        reference = self.graph()["0"]["ref"]
        consumer = self.root / "consumer"
        consumer.mkdir()
        (consumer / "conanfile.py").write_text(
            "from conan import ConanFile\n"
            "class Application(ConanFile):\n"
            "    settings = 'os', 'arch', 'compiler', 'build_type'\n"
            "    package_type = 'application'\n"
            f"    requires = '{reference}'\n"
            "    def build_requirements(self):\n"
            "        self.tool_requires('clang-cpp-system/<host_version>', options={'development': True})\n"
        )
        graph_args = ("graph", "info", str(consumer), "-pr:h", str(self.profile),
                      "-pr:b", str(self.profile), "--no-remote", "--format=json")
        ids = set()
        for options, llvm_version in (([], "19.1.7"),
                                      (["-o", "adaptivecpp/*:llvm_version=18.1.8"], "18.1.8")):
            output = self.conan(*graph_args, *options)
            nodes = json.loads(output)["graph"]["nodes"]
            self.assertTrue(any(node["context"] == "build" and
                                node["ref"].startswith(f"clang-cpp-system/{llvm_version}#")
                                for node in nodes.values()))
            ids.add(nodes["0"]["package_id"])
        self.assertEqual(len(ids), 2, "Applications must track their LLVM/compiler package variant")

    def test_lockfile_selects_older_cached_llvm(self):
        lockfile = self.root / "llvm.lock"
        self.conan(
            "lock", "create", ".", "-pr:h", str(self.profile), "-pr:b", str(self.profile),
            "--no-remote", f"--lockfile-out={lockfile}", "-o", "&:llvm_version=18.1.8",
        )
        graph = self.graph(f"--lockfile={lockfile}")
        self.assertEqual(graph["0"]["package_id"], self.graph(llvm_version="18.1.8")["0"]["package_id"])

    def test_cross_build_rejected(self):
        self.assertTrue(self.graph("-s:h", "arch=armv8")["0"]["invalid_build"])

    def test_local_generation_without_remotes(self):
        output = self.root / "local"
        source = self.root / "local-source"
        source.mkdir()
        for filename in ("conanfile.py", "CMakeLists.txt"):
            shutil.copy(REPO / filename, source)
        self.conan(
            "install", ".", "-pr:h", str(self.profile), "-pr:b", str(self.profile),
            "--build=missing", "--no-remote", "-of", str(output),
            cwd=source,
        )
        generators = output / "build" / "conan" / "Release" / "generators"
        toolchain = (generators / "conan_toolchain.cmake").read_text()
        self.assertIn("set(ACPP_ALLOW_DOWNLOADS OFF", toolchain)
        self.assertIn("set(ACPP_EXPECTED_LLVM_VERSION \"19.1.7\"", toolchain)
        self.assertIn("set(ACPP_CUDA_DRIVER_ONLY ON", toolchain)
        self.assertIn("set(CPACK_PACKAGING_INSTALL_PREFIX \"/usr\"", toolchain)


if __name__ == "__main__":
    unittest.main(verbosity=2)
