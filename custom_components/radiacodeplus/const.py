"""Constants for the RadiaCodePlus integration."""

DOMAIN = "radiacodeplus"
MANUFACTURER = "RadiaCode"

# ---------------------------------------------------------------------------
# BLE GATT profile of all RadiaCode-10x devices (RC-100/101/102/103/106/110)
# ---------------------------------------------------------------------------
SERVICE_UUID = "e63215e5-7003-49d8-96b0-b024798fb901"
WRITE_UUID = "e63215e6-7003-49d8-96b0-b024798fb901"  # host -> device
NOTIFY_UUID = "e63215e7-7003-49d8-96b0-b024798fb901"  # device -> host (notify)

COMMAND_TIMEOUT = 10.0

# ---------------------------------------------------------------------------
# Config entry / option keys
# ---------------------------------------------------------------------------
CONF_ADDRESS = "address"
CONF_NAME = "name"
CONF_POLL_INTERVAL = "poll_interval"
CONF_SPECTRUM_INTERVAL = "spectrum_interval"
CONF_BATTERY_INTERVAL = "battery_interval"
CONF_DOSE_UNIT = "dose_unit"
CONF_SYNC_TIME = "sync_time"

DEFAULT_POLL_INTERVAL = 60
DEFAULT_SPECTRUM_INTERVAL = 30
DEFAULT_BATTERY_INTERVAL = 60

MIN_POLL_INTERVAL = 1
MAX_POLL_INTERVAL = 600
MIN_SPECTRUM_INTERVAL = 5
MAX_SPECTRUM_INTERVAL = 600
MIN_BATTERY_INTERVAL = 10
MAX_BATTERY_INTERVAL = 3600

# Cap for the exponential back-off of the poll interval after consecutive
# communication failures (repeated reconnect attempts can flood the BLE stack).
MAX_BACKOFF_INTERVAL = 600

DOSE_UNIT_USV = "µSv/h"
DOSE_UNIT_UR = "µR/h"
DOSE_UNIT_USV_TOTAL = "µSv"
DOSE_UNIT_UR_TOTAL = "µR"

# ---------------------------------------------------------------------------
# Protocol command ids (little-endian uint16 in the request header)
# ---------------------------------------------------------------------------
CMD_GET_STATUS = 0x0005
CMD_SET_EXCHANGE = 0x0007
CMD_GET_VERSION = 0x000A
CMD_GET_SERIAL = 0x000B
CMD_FW_SIGNATURE = 0x0101
CMD_RD_VIRT_SFR = 0x0824
CMD_WR_VIRT_SFR = 0x0825
CMD_RD_VIRT_STRING = 0x0826
CMD_WR_VIRT_STRING = 0x0827
CMD_RD_VIRT_SFR_BATCH = 0x082A
CMD_WR_VIRT_SFR_BATCH = 0x082B
CMD_SET_TIME = 0x0A04

EXCHANGE_MAGIC = b"\x01\xff\x12\xff"

# ---------------------------------------------------------------------------
# Virtual strings (read via RD_VIRT_STRING)
# ---------------------------------------------------------------------------
VS_CONFIGURATION = 0x0002
VS_FW_DESCRIPTOR = 0x0003
VS_SERIAL_NUMBER = 0x0008
VS_TEXT_MESSAGE = 0x000F
VS_MEM_SNAPSHOT = 0x00E0
VS_DATA_BUF = 0x0100
VS_SFR_FILE = 0x0101
VS_SPECTRUM = 0x0200
VS_ENERGY_CALIB = 0x0202
VS_SPEC_ACCUM = 0x0205
VS_SPEC_DIFF = 0x0206

# ---------------------------------------------------------------------------
# Virtual special function registers (modern firmware >= 4.8)
# ---------------------------------------------------------------------------
VSFR_DEVICE_ON = 0x0503
VSFR_DEVICE_TIME = 0x0504

VSFR_DR_LEV1_uR_h = 0x8000  # dose rate alarm level 1, µR/h
VSFR_DR_LEV2_uR_h = 0x8001  # dose rate alarm level 2, µR/h
VSFR_CR_LEV1_cp10s = 0x8008  # count rate alarm level 1, counts/10 s
VSFR_CR_LEV2_cp10s = 0x8009  # count rate alarm level 2, counts/10 s
VSFR_DOSE_RESET = 0x8007

VSFR_CHN_TO_keV_A0 = 0x8010
VSFR_CHN_TO_keV_A1 = 0x8011
VSFR_CHN_TO_keV_A2 = 0x8012
VSFR_CR_UNITS = 0x8013  # 0 = cps, 1 = cpm

VSFR_CPS = 0x8020  # counts per second (uint32)
VSFR_DR_uR_h = 0x8021  # dose rate in µR/h (uint32)
VSFR_DS_uR = 0x8022  # accumulated dose in µR (uint32)
VSFR_TEMP_degC = 0x8024  # temperature in °C (float)

# DEVICE_CTRL (0x0500) is a little-endian uint32 bitfield.  The flag value
# lives in the low bytes (verified against the working Arduino client and the
# hardware-verified ha-radiacode integration), so the register is read/written
# as a full uint32 and individual features are individual bits.
VSFR_DEVICE_CTRL = 0x0500  # device control flags (bitfield)
VSFR_SYS_STATUS = 0xFFFF000B  # system status (may contain battery/charging bits)

DEV_CTRL_PWR = 1 << 0
DEV_CTRL_SOUND = 1 << 2
DEV_CTRL_LIGHT = 1 << 3  # radiation / tx indicator LED
DEV_CTRL_VIBRO = 1 << 4
