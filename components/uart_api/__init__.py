import os
from esphome import pins
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import uart
from esphome.components.esp32 import add_idf_sdkconfig_option
from esphome.const import CONF_ID, CONF_RX_BUFFER_SIZE, CONF_UART_ID, CONF_USE_ADDRESS
from esphome.core import CORE
import esphome.final_validate as fv

DEPENDENCIES = ["api", "uart"]
MULTI_CONF = False

uart_api_ns = cg.esphome_ns.namespace("uart_api")
UARTAPIBridge = uart_api_ns.class_("UARTAPIBridge", cg.Component, uart.UARTDevice)

CONF_API_PORT = "api_port"
CONF_OTA_PORT = "ota_port"
CONF_RX_BUFFER_SIZE = "rx_buffer_size"
CONF_DEBUG_ECHO = "debug_echo"
CONF_STATUS_PIN = "status_pin"

# Make the ESPHome CLI/dashboard use uart_api's use_address. The core only looks
# at wifi, ethernet, modem and openthread, so patch CORE.address at import time.
_orig_core_address = type(CORE).address.fget


def _patched_core_address(self):
    config = self.config or {}
    bridge = config.get("uart_api")
    if isinstance(bridge, dict) and (use_address := bridge.get(CONF_USE_ADDRESS)):
        return use_address
    return _orig_core_address(self)


if not getattr(type(CORE), "_uart_api_address_patched", False):
    type(CORE).address = property(_patched_core_address, type(CORE).address.fset)
    type(CORE)._uart_api_address_patched = True

# Hold one full 8 KB OTA upload block while flash erase blocks the CPU.
MIN_UART_RX_BUFFER_SIZE = 8192

CONFIG_SCHEMA = (
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(UARTAPIBridge),
            cv.Optional(CONF_API_PORT, default=6053): cv.port,
            cv.Optional(CONF_OTA_PORT, default=3232): cv.port,
            cv.Optional(CONF_RX_BUFFER_SIZE, default=256): cv.int_range(min=64, max=2048),
            cv.Optional(CONF_DEBUG_ECHO, default=False): cv.boolean,
            cv.Optional(CONF_USE_ADDRESS, default=f"{CORE.name}.local"): cv.string,
            cv.Optional(CONF_STATUS_PIN): pins.gpio_output_pin_schema,
        }
    )
    .extend(uart.UART_DEVICE_SCHEMA)
    .extend(cv.COMPONENT_SCHEMA)
)

def final_validate(config):
    """Check that the referenced UART RX buffer is large enough for OTA."""
    full_config = fv.full_config.get()
    for uart_conf in full_config.get("uart", []):
        if uart_conf[CONF_ID] == config[CONF_UART_ID]:
            size = uart_conf[CONF_RX_BUFFER_SIZE]
            if size < MIN_UART_RX_BUFFER_SIZE:
                raise cv.Invalid(
                    f"uart_api requires UART '{config[CONF_UART_ID]}' to have "
                    f"rx_buffer_size of at least {MIN_UART_RX_BUFFER_SIZE} bytes "
                    f"(currently {size} bytes); OTA can lose bytes during flash erase. "
                    f"Set 'rx_buffer_size: {MIN_UART_RX_BUFFER_SIZE}' on the UART bus.",
                    path=[CONF_UART_ID],
                )
            break


FINAL_VALIDATE_SCHEMA = final_validate

STUB_HEADER = """\
#pragma once
#include "esphome/core/component.h"
#include "esphome/components/network/ip_address.h"
namespace esphome {
namespace ethernet {
class EthernetComponent : public Component {
 public:
  void setup() override {}
  bool is_connected() { return true; }
  bool is_disabled() { return false; }
  bool is_enabled() { return true; }
  void enable() {}
  void disable() {}
  const char *get_use_address() { return nullptr; }
  network::IPAddresses get_ip_addresses() { return {}; }
};
extern EthernetComponent *global_eth_component;
}
}
"""

def _patch_copy_src_tree():
    """Monkey-patch writer.copy_src_tree to write our stub after sources are copied."""
    from esphome import writer

    original = writer.copy_src_tree

    def patched():
        original()
        stub_dir = CORE.relative_src_path("esphome", "components", "ethernet")
        stub_path = os.path.join(stub_dir, "ethernet_component.h")
        os.makedirs(stub_dir, exist_ok=True)
        with open(stub_path, "w") as f:
            f.write(STUB_HEADER)

    writer.copy_src_tree = patched


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    await uart.register_uart_device(var, config)
    cg.add(var.set_api_port(config[CONF_API_PORT]))
    cg.add(var.set_ota_port(config[CONF_OTA_PORT]))
    cg.add(var.set_rx_buffer_size(config[CONF_RX_BUFFER_SIZE]))
    cg.add(var.set_debug_echo(config[CONF_DEBUG_ECHO]))
    cg.add_build_flag("-DUSE_ETHERNET")

    # Keep receiving UART bytes while ESP32 OTA erases flash, so no bytes
    # are lost from the 8 KB upload block (needed since ESPHome 2026.9).
    if CORE.is_esp32 and not CORE.using_arduino:
        add_idf_sdkconfig_option("CONFIG_UART_ISR_IN_IRAM", True)

    _patch_copy_src_tree()

    if CONF_STATUS_PIN in config:
        pin = await cg.gpio_pin_expression(config[CONF_STATUS_PIN])
        cg.add(var.set_status_pin(pin))
