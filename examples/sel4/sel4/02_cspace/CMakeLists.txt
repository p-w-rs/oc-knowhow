cmake_minimum_required(VERSION 3.16.0)
include(${CMAKE_CURRENT_LIST_DIR}/../../common/root-task.cmake)
project(cspace C ASM)
sel4_root_task_imports()

add_executable(cspace main.c)
target_link_libraries(cspace sel4runtime sel4 muslc sel4_autoconf)
sel4_root_task(cspace)
