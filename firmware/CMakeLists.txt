cmake_minimum_required(VERSION 3.16)
project(hlut_host C)

add_library(hlut STATIC
    components/hlut/program.c
    components/hlut/port.c
    components/hlut/e6.c
    components/hlut/link.c)
target_compile_features(hlut PUBLIC c_std_11)
target_include_directories(hlut PUBLIC components/hlut/include)
if(CMAKE_C_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(hlut PRIVATE -Wall -Wextra -Wpedantic -Wconversion -Wshadow)
endif()

add_executable(dw_check tools/dw_check.c)
target_link_libraries(dw_check PRIVATE hlut)
include(CTest)
if(BUILD_TESTING)
    add_executable(protocol_tests tests/test_protocol.c)
    target_link_libraries(protocol_tests PRIVATE hlut)
    add_test(NAME protocol_checks COMMAND protocol_tests)
    add_executable(native_tests tests/test_native.c)
    target_link_libraries(native_tests PRIVATE hlut)
    add_test(NAME native_checks COMMAND native_tests)
    set(CE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/companion")
    add_executable(ce_charger "${CE_DIR}/tests/charger_test.c" "${CE_DIR}/main/charger.c")
    add_executable(ce_panel "${CE_DIR}/tests/panel_check.c")
    add_executable(ce_session "${CE_DIR}/tests/session_mock.c" "${CE_DIR}/main/session.c")
    add_executable(ce_loopback "${CE_DIR}/tests/loopback.c" "${CE_DIR}/main/session.c")
    foreach(test_target ce_charger ce_panel ce_session ce_loopback)
        target_include_directories(${test_target} PRIVATE "${CE_DIR}/main")
        target_link_libraries(${test_target} PRIVATE hlut)
        if(CMAKE_C_COMPILER_ID MATCHES "Clang|GNU")
            target_compile_options(${test_target} PRIVATE -Wall -Wextra -Wpedantic -Wshadow -Wconversion)
        endif()
    endforeach()
    add_test(NAME companion_power COMMAND ce_charger)
    add_test(NAME companion_panel COMMAND ce_panel)
    add_test(NAME companion_usb COMMAND ce_session)
    find_package(Python3 3.9 COMPONENTS Interpreter QUIET)
    if(Python3_Interpreter_FOUND AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../Engine/dw.py")
        add_test(NAME image_code_masks
            COMMAND "${Python3_EXECUTABLE}" -I -B -X utf8
                "${CMAKE_CURRENT_SOURCE_DIR}/tools/image_codes.py")
        add_test(NAME engine_to_device
            COMMAND "${Python3_EXECUTABLE}" -I -B -X utf8
                "${CMAKE_CURRENT_SOURCE_DIR}/tests/check_compiler.py" "$<TARGET_FILE:dw_check>")
        execute_process(COMMAND "${Python3_EXECUTABLE}" -I -B -c "import PIL, numpy"
                        RESULT_VARIABLE ENGINE_DEPS OUTPUT_QUIET ERROR_QUIET)
        if(ENGINE_DEPS EQUAL 0 AND Python3_VERSION VERSION_GREATER_EQUAL 3.11)
            add_test(NAME companion_loopback
                COMMAND "${Python3_EXECUTABLE}" -I -B -X utf8
                    "${CE_DIR}/tests/loopback.py" "$<TARGET_FILE:ce_loopback>")
            add_test(NAME companion_transport
                COMMAND "${Python3_EXECUTABLE}" -I -B -X utf8
                    "${CE_DIR}/tests/session_host.py" "$<TARGET_FILE:ce_session>")
        endif()
    endif()
endif()
