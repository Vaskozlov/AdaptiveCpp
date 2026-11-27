AdaptiveCpp Windows LLVM SDK

This SDK contains LLVM with AdaptiveCpp linked into its compiler tools, the
AdaptiveCpp runtime, OpenMP, headers, CMake integration and JIT resources.
Run acpp --version to see the installed compiler release.

To compile applications, install Python 3 and the matching Visual Studio C++
Build Tools and Windows SDK. Use VS 2022 for the LLVM 19 SDK and VS 2026 for
the LLVM 21 SDK. Run builds in a Developer Command Prompt or PowerShell.
The Microsoft C++ runtime must be available when running compiled applications.
The installer does not download or install these prerequisites.

Add this SDK's bin directory to PATH, or use its full path. acpp.cmd invokes
Python from PATH; ACPP_PYTHON can name an explicit Python executable.

For CMake applications use Ninja, this SDK's bin/clang.exe as the C++ compiler,
find_package(AdaptiveCpp CONFIG REQUIRED), and add_sycl_to_target(TARGET app).
Set CMAKE_PREFIX_PATH to the SDK prefix when consuming the installer directly.
Conan consumers obtain the integration paths from the package automatically.

NVIDIA support uses the system driver's nvcuda.dll and embedded libdevice.
The CUDA toolkit is not needed. An absent NVIDIA driver leaves CPU support
available. Actual GPU execution requires a compatible NVIDIA GPU and driver.

Generic applications compile kernels at runtime. Preserve the installed
runtime plugins, bitcode, import libraries, and LLVM JIT tools when deploying.
The compiler tools and runtime must come from the same SDK/source version.

Licenses and NVIDIA notices are installed in licenses and share/licenses.
Documentation: https://adaptivecpp.github.io
