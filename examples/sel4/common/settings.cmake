# Cache preload for the root-task examples (cmake -C common/settings.cmake, run by tools/sel4-cmake.sh): finds the
# pinned sources, selects the platform from PLATFORM/AARCH64/RISCV64 and configures a debug kernel for QEMU, the way
# sel4test's settings.cmake does. MCS=ON selects the MCS kernel (scheduling contexts).
cmake_minimum_required(VERSION 3.16.0)
if(NOT SEL4_TREE)
  get_filename_component(SEL4_TREE "${CMAKE_CURRENT_LIST_DIR}/../.tools/sel4-tree" ABSOLUTE)
endif()
set(SEL4_TREE "${SEL4_TREE}" CACHE PATH "the seL4 sources (tools/fetch-sel4-sources.sh)")
list(APPEND CMAKE_MODULE_PATH ${SEL4_TREE}/kernel ${SEL4_TREE}/tools/seL4/cmake-tool/helpers
     ${SEL4_TREE}/tools/seL4/elfloader-tool ${SEL4_TREE}/projects/musllibc ${SEL4_TREE}/projects/sel4runtime
     ${SEL4_TREE}/projects/util_libs ${SEL4_TREE}/projects/seL4_libs)
include(application_settings)

set(PLATFORM "qemu-arm-virt" CACHE STRING "seL4 platform")
correct_platform_strings()
find_package(seL4 REQUIRED)
sel4_configure_platform_settings()

set(SIMULATION ON CACHE BOOL "" FORCE)
ApplyCommonSimulationSettings(${KernelSel4Arch})
# Debug kernel: printing (seL4_DebugPutChar), assertions, thread names in fault reports.
ApplyCommonReleaseVerificationSettings(FALSE FALSE)
if(KernelSel4ArchAarch64)
  set(KernelArmTLSReg tpidru CACHE STRING "" FORCE)
endif()
set(KernelIsMCS ${MCS} CACHE BOOL "" FORCE)
