idf_component_register(SRCS "h2.c" INCLUDE_DIRS "include"
    REQUIRES hlut esp_driver_spi esp_driver_gpio
    PRIV_REQUIRES esp_rom esp_timer)
target_compile_features(${COMPONENT_LIB} PRIVATE c_std_11)
