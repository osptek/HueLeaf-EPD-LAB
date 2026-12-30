idf_component_register(SRCS "program.c" "link.c" "port.c" "e6.c" INCLUDE_DIRS "include")
target_compile_features(${COMPONENT_LIB} PRIVATE c_std_11)
