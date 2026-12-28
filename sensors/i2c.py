"""Open Linux I²C connections for sensor drivers."""


def open_bus(bus: int):
    """Open an SMBus connection to the configured bus."""
    from smbus import SMBus

    return SMBus(bus)


def open_raw(bus: int, address: int):
    """Open the raw Linux I²C device and select the configured slave address."""
    import fcntl

    device = open(f"/dev/i2c-{bus}", "r+b", buffering=0)
    try:
        fcntl.ioctl(device, 0x0703, address)  # I2C_SLAVE
    except BaseException:
        device.close()
        raise
    return device
