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
        # This test models the shared index's Conan contract without needing
        # that checkout or LLVM itself. The offline build uses the real recipe.
        fixture = cls.root / "clang-cpp-system"
        fixture.mkdir()
        (fixture / "conanfile.py").write_text(
            """from conan import ConanFile

class SystemLlvmFixture(ConanFile):
    name = "clang-cpp-system"
    settings = "os", "arch"
    options = {"development": [True, False], "runtime_tools": [True, False]}
    default_options = {"development": False, "runtime_tools": False}
    package_type = "shared-library"

    def _installed_version(self):
        release = "18.1.8" if self.version == "18" else "19.1.7"
        return self.conf.get("user.llvm:test_version", default=release)

    def package_id(self):
        self.info.conf.define("user.llvm:resolved_version", self._installed_version())

    def package_info(self):
        self.cpp_info.set_property("llvm_version", self._installed_version())
        # Model a stale cached recipe for the older release.
        if self.options.development and self.version != "18":
            self.cpp_info.set_property("llvm_cmake_dir", "/llvm-fixture/lib/cmake/llvm")
            self.cpp_info.set_property("clang_executable", "/llvm-fixture/bin/clang++")
            self.cpp_info.set_property("lld_executable", "/llvm-fixture/bin/ld.lld")
            self.cpp_info.set_property("openmp_root", "/openmp-fixture")
"""
        )
        for version in ("system", "18", "19"):
            subprocess.run(
                ["conan", "export", str(fixture), "--version", version],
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
                    if dep["ref"].startswith("clang-cpp-system/system#")}
        self.assertEqual(wrappers, {("host", "False"), ("build", "True")})

    def test_explicit_system_llvm_matches_default(self):
        default = self.graph()
        explicit = self.graph(llvm_version="system")
        self.assertIsNone(explicit["0"]["info_invalid"])
        self.assertEqual(explicit["0"]["package_id"], default["0"]["package_id"])
        self.assertEqual(explicit["0"]["dependencies"], default["0"]["dependencies"])

    def test_explicit_llvm_major(self):
        major = self.graph(llvm_version="19")
        self.assertTrue(any(dep["ref"].startswith("clang-cpp-system/19#")
                            for dep in major.values()))
        self.assertEqual(major["0"]["package_id"], self.graph(llvm_version="19.1.7")["0"]["package_id"])
        self.assertIn("Set llvm_version to an installed LLVM major",
                      self.graph(llvm_version="19.1", success=False))
        self.assertIn("LLVM 15 through 21", self.graph(llvm_version="14", success=False))

    def test_macos_uses_external_llvm(self):
        nodes = self.graph("-s:a", "os=Macos")
        self.assertIsNone(nodes["0"]["info_invalid"])
        wrappers = {(dep["context"], dep["options"]["development"]) for dep in nodes.values()
                    if dep["ref"].startswith("clang-cpp-system/system#")}
        self.assertEqual(wrappers, {("host", "False"), ("build", "True")})

    def test_runtime_tools_required_if_not_bundled(self):
        nodes = self.graph("-o", "&:package_llvm_tools=False")
        runtime = next(dep for dep in nodes.values()
                       if dep["ref"].startswith("clang-cpp-system/system#")
                       and dep["context"] == "host")
        self.assertEqual(runtime["options"]["runtime_tools"], "True")

    def test_package_identity(self):
        ids = {
            self.graph()["0"]["package_id"],
            self.graph(llvm_version="18")["0"]["package_id"],
            self.graph("-c:a", "user.llvm:test_version=19.1.8")["0"]["package_id"],
            self.graph("-o", "&:with_cuda=False")["0"]["package_id"],
            self.graph("-o", "&:package_llvm_tools=False")["0"]["package_id"],
        }
        self.assertEqual(len(ids), 5, "LLVM and payload variants must not share binaries")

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
        for options, llvm_version in (([], "system"),
                                      (["-o", "adaptivecpp/*:llvm_version=18"], "18"),
                                      (["-c:a", "user.llvm:test_version=19.1.8"], "system")):
            output = self.conan(*graph_args, *options)
            nodes = json.loads(output)["graph"]["nodes"]
            self.assertTrue(any(node["context"] == "build" and
                                node["ref"].startswith(f"clang-cpp-system/{llvm_version}#")
                                for node in nodes.values()))
            ids.add(nodes["0"]["package_id"])
        self.assertEqual(len(ids), 3, "Applications must track their LLVM/compiler package variant")

    def test_lockfile_preserves_explicit_llvm_major(self):
        lockfile = self.root / "llvm.lock"
        self.conan(
            "lock", "create", ".", "-pr:h", str(self.profile), "-pr:b", str(self.profile),
            "--no-remote", f"--lockfile-out={lockfile}", "-o", "&:llvm_version=18",
        )
        graph = self.graph(f"--lockfile={lockfile}", llvm_version="18")
        self.assertEqual(graph["0"]["package_id"], self.graph(llvm_version="18")["0"]["package_id"])

    def test_cross_build_rejected(self):
        self.assertTrue(self.graph("-s:h", "arch=armv8")["0"]["invalid_build"])

    def test_local_generation_without_remotes(self):
        output = self.root / "local"
        source = self.root / "local-source"
        source.mkdir()
        for filename in ("conanfile.py", "CMakeLists.txt"):
            shutil.copy(REPO / filename, source)
        install = (
            "install", ".", "-pr:h", str(self.profile), "-pr:b", str(self.profile),
            "--build=missing", "--no-remote", "-of", str(output),
        )
        self.assertIn("--update=clang-cpp-system", self.conan(
            *install, "-o", "&:llvm_version=18", cwd=source, success=False,
        ))
        self.assertIn("build and runtime LLVM selections must match", self.conan(
            *install, "-c:h", "user.llvm:test_version=19.1.8", cwd=source, success=False,
        ))
        self.assertIn("Set user.llvm:root", self.conan(
            *install, "-c", "user.adaptivecpp:llvm_dir=/different-sdk/lib/cmake/llvm",
            cwd=source, success=False,
        ))
        self.conan(
            *install, "-c", "user.adaptivecpp:llvm_dir=/llvm-fixture/lib/cmake/llvm", cwd=source,
        )
        generators = output / "build" / "conan" / "Release" / "generators"
        toolchain = (generators / "conan_toolchain.cmake").read_text()
        self.assertIn("set(ACPP_ALLOW_DOWNLOADS OFF", toolchain)
        self.assertIn("set(ACPP_EXPECTED_LLVM_VERSION \"19.1.7\"", toolchain)
        self.assertIn('set(LLVM_DIR "/llvm-fixture/lib/cmake/llvm"', toolchain)
        self.assertIn('set(CLANG_EXECUTABLE_PATH "/llvm-fixture/bin/clang++"', toolchain)
        self.assertIn('set(ACPP_LLD_PATH "/llvm-fixture/bin/ld.lld"', toolchain)
        self.assertIn('set(OpenMP_ROOT "/openmp-fixture"', toolchain)
        self.assertIn("set(ACPP_CUDA_DRIVER_ONLY ON", toolchain)
        self.assertIn("set(CPACK_PACKAGING_INSTALL_PREFIX \"/usr\"", toolchain)


if __name__ == "__main__":
    unittest.main(verbosity=2)
