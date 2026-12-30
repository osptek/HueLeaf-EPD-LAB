# Compile the optional adapter to catch API incompatibilities. The validator
# never calls it and has no board configuration or display permission.
idf_component_register(SRCS "usb_validator.c" PRIV_REQUIRES hlut hlut_h2 esp_timer esp_driver_usb_serial_jtag)
