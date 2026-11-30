# Shared by the root-task examples' CMakeLists.txt, before project():
#   cmake_minimum_required(VERSION 3.16.0)
#   include(${CMAKE_CURRENT_LIST_DIR}/../../common/root-task.cmake)
#   project(hello C ASM)
#   sel4_root_task_imports()            kernel, ELF loader, libsel4, musl libc + sel4runtime
#   add_executable(hello main.c)
#   target_link_libraries(hello sel4runtime sel4 muslc sel4_autoconf)
#   sel4_root_task(hello)               the bootable image and the simulate script
# The cache preload (cmake -C common/settings.cmake) only keeps cache entries: the module path and the helper
# functions it loaded are gone when the project starts, so the settings are included again (as sel4test does).
include(${CMAKE_CURRENT_LIST_DIR}/settings.cmake)

macro(sel4_root_task_imports)
  find_package(seL4 REQUIRED)
  find_package(elfloader-tool REQUIRED)
  find_package(musllibc REQUIRED)
  find_package(sel4runtime REQUIRED)
  sel4_import_kernel()
  if(KernelArchARM OR KernelArchRiscV)
    ApplyData61ElfLoaderSettings(${KernelPlatform} ${KernelSel4Arch})
    # The ELF loader unpacks the kernel and the root task from a cpio archive.
    add_subdirectory(${SEL4_TREE}/projects/util_libs/libcpio libcpio)
  endif()
  elfloader_import_project()
  musllibc_setup_build_environment_with_sel4runtime()
  sel4_import_libsel4()
endmacro()

function(sel4_root_task name)
  # common/sel4_ex.h: the helpers the kernel-API examples share
  target_include_directories(${name} PRIVATE ${CMAKE_CURRENT_FUNCTION_LIST_DIR})
  include(rootserver)
  DeclareRootserver(${name})
  include(simulation)
  GenerateSimulateScript()
endfunction()
