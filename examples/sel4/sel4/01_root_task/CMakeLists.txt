cmake_minimum_required(VERSION 3.16.0)
include(${CMAKE_CURRENT_LIST_DIR}/../../common/root-task.cmake)
project(root_task C ASM)
sel4_root_task_imports()

add_executable(root_task main.c)
target_link_libraries(root_task sel4runtime sel4 muslc sel4_autoconf)
sel4_root_task(root_task)
