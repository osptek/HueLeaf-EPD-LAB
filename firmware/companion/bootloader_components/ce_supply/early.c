/* SPDX-License-Identifier: MIT
 * For a new matching board build only. The application release never replaces
 * a running board's bootloader. An existing one must keep the E6 gate HIGH.
 */
#include "hal/gpio_ll.h"
#include "soc/gpio_struct.h"
#include "soc/io_mux_reg.h"

void bootloader_hooks_include(void) {}

void bootloader_before_init(void)
{
    /* Prepare the entire HIGH output before releasing a retained gate. */
    const unsigned gate = 2;
    gpio_ll_set_level(&GPIO, gate, 1);
    gpio_ll_od_disable(&GPIO, gate);
    gpio_ll_matrix_out_default(&GPIO, gate);
    gpio_ll_set_output_enable_ctrl(&GPIO, gate, false, false);
    GPIO.func_out_sel_cfg[gate].out_inv_sel = 0;
    gpio_ll_func_sel(&GPIO, gate, PIN_FUNC_GPIO);
    gpio_ll_pullup_en(&GPIO, gate);
    gpio_ll_pulldown_dis(&GPIO, gate);
    gpio_ll_input_enable(&GPIO, gate);
    gpio_ll_sleep_sel_dis(&GPIO, gate);
    gpio_ll_output_enable(&GPIO, gate);
    gpio_ll_hold_dis(&GPIO, gate);
    gpio_ll_hold_en(&GPIO, gate);
}
