idf_component_register(
    SRCS "main.c" "power.c" "charger.c" "session.c" "panel.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES hlut esp_driver_spi esp_driver_gpio esp_driver_i2c
                  esp_driver_usb_serial_jtag esp_timer esp_rom esp_app_format
                  vfs soc hal heap freertos)
target_compile_features(${COMPONENT_LIB} PRIVATE c_std_11)
