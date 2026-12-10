"""Data coordinator for Tesla Vehicle Command."""

from __future__ import annotations

import asyncio
import logging
import math
import ssl
from datetime import datetime, timedelta, timezone
from functools import partial
from statistics import median
from typing import Any, Callable

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    API_COMMAND,
    API_FLEET_TELEMETRY_CONFIG,
    API_WAKE_UP,
    COMMAND_BODIES,
    COMMANDS,
    CONF_BATTERY_MIN_SOC_SPANS,
    CONF_BATTERY_REFERENCE_CAPACITIES,
    CONF_TELEMETRY_HOSTNAME,
    CONF_TELEMETRY_INACTIVITY_MINUTES,
    CONF_TELEMETRY_PORT,
    DEFAULT_BATTERY_MIN_SOC_SPAN,
    CONF_TELEMETRY_REGISTRATION_REQUIRED_VINS,
    DEFAULT_TELEMETRY_INACTIVITY_MINUTES,
    DOMAIN,
    PROXY_HOST,
    PROXY_PORT,
    WAKE_TELEMETRY_TIMEOUT_SECONDS,
)
from .proxy_manager import ProxyManager

_LOGGER = logging.getLogger(__name__)

_FLEET_TELEMETRY_FIELDS = {
    # Charging
    "Soc": {"interval_seconds": 60},
    "BatteryLevel": {"interval_seconds": 60},
    "RatedRange": {"interval_seconds": 60},
    "EstBatteryRange": {"interval_seconds": 60},
    "IdealBatteryRange": {"interval_seconds": 60},
    "DetailedChargeState": {"interval_seconds": 60},
    "ChargeLimitSoc": {"interval_seconds": 300},
    "TimeToFullCharge": {"interval_seconds": 60},
    "ChargerVoltage": {"interval_seconds": 60, "minimum_delta": 1},
    "ChargeAmps": {"interval_seconds": 60},
    "ACChargingPower": {"interval_seconds": 60},
    "DCChargingPower": {"interval_seconds": 60},
    "ACChargingEnergyIn": {"interval_seconds": 60},
    "DCChargingEnergyIn": {"interval_seconds": 60},
    "ChargePortDoorOpen": {"interval_seconds": 60},
    "ChargeCurrentRequest": {"interval_seconds": 60},
    "ChargeCurrentRequestMax": {"interval_seconds": 60},
    "ChargeEnableRequest": {"interval_seconds": 60},
    "ChargePortLatch": {"interval_seconds": 60},
    "ChargeRateMilePerHour": {"interval_seconds": 60},
    "ChargerPhases": {"interval_seconds": 60},
    "ChargingCableType": {"interval_seconds": 60},
    "FastChargerPresent": {"interval_seconds": 60},
    "FastChargerType": {"interval_seconds": 60},
    "ScheduledChargingMode": {"interval_seconds": 300},
    "ScheduledChargingPending": {"interval_seconds": 300},
    "ScheduledChargingStartTime": {"interval_seconds": 300},
    "SuperchargerSessionTripPlanner": {"interval_seconds": 60},
    "NotEnoughPowerToHeat": {"interval_seconds": 60},
    "BatteryHeaterOn": {"interval_seconds": 60},
    "BMSState": {"interval_seconds": 60},
    "BmsFullchargecomplete": {"interval_seconds": 60},
    "DCDCEnable": {"interval_seconds": 60},
    "PackCurrent": {"interval_seconds": 60},
    "PackVoltage": {"interval_seconds": 60},
    "EnergyRemaining": {"interval_seconds": 60},
    "EstimatedHoursToChargeTermination": {"interval_seconds": 60},
    "LifetimeEnergyUsed": {"interval_seconds": 3600},
    "ModuleTempMax": {"interval_seconds": 60},
    "ModuleTempMin": {"interval_seconds": 60},
    "NumModuleTempMax": {"interval_seconds": 60},
    "NumModuleTempMin": {"interval_seconds": 60},
    "BrickVoltageMax": {"interval_seconds": 60},
    "BrickVoltageMin": {"interval_seconds": 60},
    "NumBrickVoltageMax": {"interval_seconds": 60},
    "NumBrickVoltageMin": {"interval_seconds": 60},
    "IsolationResistance": {"interval_seconds": 3600},
    "PowershareHoursLeft": {"interval_seconds": 60},
    "PowershareInstantaneousPowerKW": {"interval_seconds": 60},
    "PowershareStatus": {"interval_seconds": 60},
    "PowershareStopReason": {"interval_seconds": 60},
    "PowershareType": {"interval_seconds": 60},
    
    # Climate
    "InsideTemp": {"interval_seconds": 300},
    "OutsideTemp": {"interval_seconds": 300},
    "HvacLeftTemperatureRequest": {"interval_seconds": 300},
    "HvacRightTemperatureRequest": {"interval_seconds": 300},
    "HvacFanStatus": {"interval_seconds": 60},
    "HvacPower": {"interval_seconds": 60},
    "PreconditioningEnabled": {"interval_seconds": 60},
    "ClimateKeeperMode": {"interval_seconds": 300},
    "DefrostMode": {"interval_seconds": 60},
    "SeatHeaterLeft": {"interval_seconds": 60},
    "SeatHeaterRight": {"interval_seconds": 60},
    "SeatHeaterRearLeft": {"interval_seconds": 60},
    "SeatHeaterRearRight": {"interval_seconds": 60},
    "SeatHeaterRearCenter": {"interval_seconds": 60},
    "HvacSteeringWheelHeatLevel": {"interval_seconds": 60},
    "HvacACEnabled": {"interval_seconds": 60},
    "HvacAutoMode": {"interval_seconds": 60},
    "HvacFanSpeed": {"interval_seconds": 60},
    "HvacSteeringWheelHeatAuto": {"interval_seconds": 60},
    "RearDefrostEnabled": {"interval_seconds": 60},
    "RearDisplayHvacEnabled": {"interval_seconds": 60},
    "DefrostForPreconditioning": {"interval_seconds": 60},
    "CabinOverheatProtectionMode": {"interval_seconds": 300},
    "CabinOverheatProtectionTemperatureLimit": {"interval_seconds": 300},
    "WiperHeatEnabled": {"interval_seconds": 60},
    "ClimateSeatCoolingFrontLeft": {"interval_seconds": 60},
    "ClimateSeatCoolingFrontRight": {"interval_seconds": 60},
    "AutoSeatClimateLeft": {"interval_seconds": 60},
    "AutoSeatClimateRight": {"interval_seconds": 60},
    
    # Vehicle State
    "Locked": {"interval_seconds": 60},
    "SentryMode": {"interval_seconds": 300},
    "DoorState": {"interval_seconds": 60},
    "DriverSeatOccupied": {"interval_seconds": 60},
    "FdWindow": {"interval_seconds": 60},
    "FpWindow": {"interval_seconds": 60},
    "RdWindow": {"interval_seconds": 60},
    "RpWindow": {"interval_seconds": 60},
    "TpmsPressureFl": {"interval_seconds": 300},
    "TpmsPressureFr": {"interval_seconds": 300},
    "TpmsPressureRl": {"interval_seconds": 300},
    "TpmsPressureRr": {"interval_seconds": 300},
    "TpmsHardWarnings": {"interval_seconds": 300},
    "TpmsSoftWarnings": {"interval_seconds": 300},
    "TpmsLastSeenPressureTimeFl": {"interval_seconds": 300},
    "TpmsLastSeenPressureTimeFr": {"interval_seconds": 300},
    "TpmsLastSeenPressureTimeRl": {"interval_seconds": 300},
    "TpmsLastSeenPressureTimeRr": {"interval_seconds": 300},
    "ValetModeEnabled": {"interval_seconds": 60},
    "SpeedLimitMode": {"interval_seconds": 60},
    "CurrentLimitMph": {"interval_seconds": 60},
    "PinToDriveEnabled": {"interval_seconds": 60},
    "GuestModeEnabled": {"interval_seconds": 60},
    "GuestModeMobileAccessState": {"interval_seconds": 60},
    "ServiceMode": {"interval_seconds": 3600},
    "RemoteStartEnabled": {"interval_seconds": 60},
    "HomelinkDeviceCount": {"interval_seconds": 60},
    "HomelinkNearby": {"interval_seconds": 60},
    "PairedPhoneKeyAndKeyFobQty": {"interval_seconds": 3600},
    "DriverSeatBelt": {"interval_seconds": 60},
    "PassengerSeatBelt": {"interval_seconds": 60},
    "LightsHazardsActive": {"interval_seconds": 60},
    "LightsHighBeams": {"interval_seconds": 60},
    "LightsTurnSignal": {"interval_seconds": 60},
    "CenterDisplay": {"interval_seconds": 60},
    "TonneauOpenPercent": {"interval_seconds": 60},
    "TonneauPosition": {"interval_seconds": 60},
    "TonneauTentMode": {"interval_seconds": 60},
    "OffroadLightbarPresent": {"interval_seconds": 3600},
    "SunroofInstalled": {"interval_seconds": 3600},
    "RightHandDrive": {"interval_seconds": 3600},
    "EuropeVehicle": {"interval_seconds": 3600},
    "CarType": {"interval_seconds": 3600},
    "Trim": {"interval_seconds": 3600},
    "ExteriorColor": {"interval_seconds": 3600},
    "RoofColor": {"interval_seconds": 3600},
    "WheelType": {"interval_seconds": 3600},
    "EfficiencyPackage": {"interval_seconds": 3600},
    "RearSeatHeaters": {"interval_seconds": 3600},
    "ChargePort": {"interval_seconds": 3600},
    "SoftwareUpdateDownloadPercentComplete": {"interval_seconds": 60},
    "SoftwareUpdateExpectedDurationMinutes": {"interval_seconds": 60},
    "SoftwareUpdateInstallationPercentComplete": {"interval_seconds": 60},
    "SoftwareUpdateScheduledStartTime": {"interval_seconds": 60},
    "SoftwareUpdateVersion": {"interval_seconds": 60},
    "Version": {"interval_seconds": 3600},
    "VehicleName": {"interval_seconds": 3600},
    
    # Driving
    "Gear": {"interval_seconds": 2},
    "VehicleSpeed": {"interval_seconds": 2},
    "GpsHeading": {"interval_seconds": 2},
    "GpsState": {"interval_seconds": 2},
    "Location": {"interval_seconds": 2},
    "Odometer": {"interval_seconds": 300},
    "BrakePedal": {"interval_seconds": 2},
    "BrakePedalPos": {"interval_seconds": 2},
    "PedalPosition": {"interval_seconds": 2},
    "CruiseSetSpeed": {"interval_seconds": 2},
    "CruiseFollowDistance": {"interval_seconds": 2},
    "DriveRail": {"interval_seconds": 2},
    "LongitudinalAcceleration": {"interval_seconds": 2},
    "LateralAcceleration": {"interval_seconds": 2},
    "MilesSinceReset": {"interval_seconds": 3600},
    "SelfDrivingMilesSinceReset": {"interval_seconds": 3600, "minimum_delta": 1},
    "SpeedLimitWarning": {"interval_seconds": 60},
    "ForwardCollisionWarning": {"interval_seconds": 60},
    "LaneDepartureAvoidance": {"interval_seconds": 60},
    "EmergencyLaneDepartureAvoidance": {"interval_seconds": 60},
    "AutomaticBlindSpotCamera": {"interval_seconds": 60},
    "BlindSpotCollisionWarningChime": {"interval_seconds": 60},
    "AutomaticEmergencyBrakingOff": {"interval_seconds": 60},
    
    # Location/Navigation
    "DestinationLocation": {"interval_seconds": 60},
    "DestinationName": {"interval_seconds": 60},
    "OriginLocation": {"interval_seconds": 60},
    "RouteLine": {"interval_seconds": 60},
    "RouteTrafficMinutesDelay": {"interval_seconds": 60},
    "RouteLastUpdated": {"interval_seconds": 60},
    "MilesToArrival": {"interval_seconds": 60},
    "MinutesToArrival": {"interval_seconds": 60},
    "ExpectedEnergyPercentAtTripArrival": {"interval_seconds": 60},
    "LocatedAtFavorite": {"interval_seconds": 60},
    "LocatedAtHome": {"interval_seconds": 60},
    "LocatedAtWork": {"interval_seconds": 60},
    
    # Powertrain
    "DiStateF": {"interval_seconds": 60},
    "DiStateR": {"interval_seconds": 60},
    "DiStateREL": {"interval_seconds": 60},
    "DiStateRER": {"interval_seconds": 60},
    "DiAxleSpeedF": {"interval_seconds": 60},
    "DiAxleSpeedR": {"interval_seconds": 60},
    "DiAxleSpeedREL": {"interval_seconds": 60},
    "DiAxleSpeedRER": {"interval_seconds": 60},
    "DiMotorCurrentF": {"interval_seconds": 60},
    "DiMotorCurrentR": {"interval_seconds": 60},
    "DiMotorCurrentREL": {"interval_seconds": 60},
    "DiMotorCurrentRER": {"interval_seconds": 60},
    "DiTorqueActualF": {"interval_seconds": 60},
    "DiTorqueActualR": {"interval_seconds": 60},
    "DiTorqueActualREL": {"interval_seconds": 60},
    "DiTorqueActualRER": {"interval_seconds": 60},
    "DiTorquemotor": {"interval_seconds": 60},
    "DiSlaveTorqueCmd": {"interval_seconds": 60},
    "DiInverterTF": {"interval_seconds": 60},
    "DiInverterTR": {"interval_seconds": 60},
    "DiInverterTREL": {"interval_seconds": 60},
    "DiInverterTRER": {"interval_seconds": 60},
    "DiHeatsinkTF": {"interval_seconds": 60},
    "DiHeatsinkTR": {"interval_seconds": 60},
    "DiHeatsinkTREL": {"interval_seconds": 60},
    "DiHeatsinkTRER": {"interval_seconds": 60},
    "DiStatorTempF": {"interval_seconds": 60},
    "DiStatorTempR": {"interval_seconds": 60},
    "DiStatorTempREL": {"interval_seconds": 60},
    "DiStatorTempRER": {"interval_seconds": 60},
    "DiVBatF": {"interval_seconds": 60},
    "DiVBatR": {"interval_seconds": 60},
    "DiVBatREL": {"interval_seconds": 60},
    "DiVBatRER": {"interval_seconds": 60},
    "Hvil": {"interval_seconds": 60},
    
    # Safety/Service
    "TpmsPressureFl": {"interval_seconds": 300},
    "TpmsPressureFr": {"interval_seconds": 300},
    "TpmsPressureRl": {"interval_seconds": 300},
    "TpmsPressureRr": {"interval_seconds": 300},

    
    # User Preferences
    "Setting24HourTime": {"interval_seconds": 3600},
    "SettingChargeUnit": {"interval_seconds": 3600},
    "SettingDistanceUnit": {"interval_seconds": 3600},
    "SettingTemperatureUnit": {"interval_seconds": 3600},
    "SettingTirePressureUnit": {"interval_seconds": 3600},
}

_TELEMETRY_STORE_VERSION = 2
_COMMAND_STATE_CONFIRMATION_TIMEOUT = timedelta(seconds=30)
_BATTERY_CAPACITY_MIN_SOC_SPAN = DEFAULT_BATTERY_MIN_SOC_SPAN
_BATTERY_CAPACITY_MAX_SESSION_GAP = timedelta(hours=6)
_BATTERY_WINDOW_ANCHOR_MAX_AGE = timedelta(minutes=15)
_BATTERY_CAPACITY_MIN_KWH = 10.0
_BATTERY_CAPACITY_MAX_KWH = 200.0
_BATTERY_CAPACITY_MAX_ESTIMATES = 12
_BATTERY_CAPACITY_RECENT_WINDOW_COUNT = 5
_BATTERY_WINDOW_MAX_REGRESSION_SAMPLES = 500
_BATTERY_WINDOW_MIN_REGRESSION_SAMPLES = 3
_BATTERY_WINDOW_MIN_R_SQUARED = 0.95
_BATTERY_CAPACITY_SOC_EPSILON = 0.05
_BATTERY_CAPACITY_REVERSAL_TOLERANCE_PCT = 1.0
_BATTERY_CAPACITY_REVERSAL_STREAK_LIMIT = 2
_BATTERY_CAPACITY_OUTLIER_DEVIATION_PCT = 35.0
_BATTERY_CAPACITY_MAX_REJECTED = 12
_BATTERY_CAPACITY_MODEL_VERSION = 3
# Under load the brick spread grows from connection resistance, not from the
# cells, so the balance score only follows a snapshot from a rested pack:
# parked, not charging and below this current for at least this long.
_BALANCE_REST_MAX_CURRENT_A = 5.0
_BALANCE_REST_MIN_DURATION = timedelta(minutes=10)
_BATTERY_HIGH_SOC_MIN_PERCENT = 95.0
_BATTERY_HIGH_SOC_MAX_OBSERVATIONS = 12
_BATTERY_HIGH_SOC_WARNING_DEVIATION_PCT = 10.0
_BATTERY_SNAPSHOT_MAX_DAYS = 400
_BATTERY_TREND_STABILITY_MAD_PCT = 1.5
_BATTERY_INTERCEPT_STABILITY_MIN_COUNT = 9
_BATTERY_INTERCEPT_STABILITY_MAD_PCT = 1.5
_TELEMETRY_DIAGNOSTIC_COUNTER_MAX = 10_000
_BATTERY_HISTORY_LOOKBACK = timedelta(days=30)
_BATTERY_HISTORY_PAIR_TOLERANCE = timedelta(seconds=30)
_BATTERY_HISTORY_RETRY_INTERVAL = timedelta(days=1)
_COMMAND_STATE_SIGNALS = {
    ("charge_state", "charge_limit_soc"): "ChargeLimitSoc",
    ("charge_state", "charge_port_door_open"): "ChargePortDoorOpen",
    ("climate_state", "defrost_mode"): "DefrostMode",
    ("climate_state", "driver_temp_setting"): "HvacLeftTemperatureRequest",
    ("climate_state", "is_climate_on"): "HvacPower",
    ("climate_state", "passenger_temp_setting"): "HvacRightTemperatureRequest",
    ("climate_state", "seat_heater_left"): "SeatHeaterLeft",
    ("climate_state", "seat_heater_rear_left"): "SeatHeaterRearLeft",
    ("climate_state", "seat_heater_rear_right"): "SeatHeaterRearRight",
    ("climate_state", "seat_heater_right"): "SeatHeaterRight",
    ("climate_state", "steering_wheel_heater"): "HvacSteeringWheelHeatLevel",
    ("vehicle_state", "fd_window"): "FdWindow",
    ("vehicle_state", "fp_window"): "FpWindow",
    ("vehicle_state", "ft"): "DoorState.TrunkFront",
    ("vehicle_state", "locked"): "Locked",
    ("vehicle_state", "rd_window"): "RdWindow",
    ("vehicle_state", "rp_window"): "RpWindow",
    ("vehicle_state", "sentry_mode"): "SentryMode",
    ("vehicle_state", "valet_mode"): "ValetModeEnabled",
}

_OPTIONAL_CAPABILITY_GROUPS = {
    "powertrain_rel_rer": {
        "DiAxleSpeedREL", "DiAxleSpeedRER", "DiHeatsinkTREL", "DiHeatsinkTRER",
        "DiInverterTREL", "DiInverterTRER", "DiMotorCurrentREL", "DiMotorCurrentRER",
        "DiStateREL", "DiStateRER", "DiStatorTempREL", "DiStatorTempRER",
        "DiTorqueActualREL", "DiTorqueActualRER", "DiVBatREL", "DiVBatRER",
    },
    "powershare": {
        "PowershareHoursLeft", "PowershareInstantaneousPowerKW", "PowershareStatus",
        "PowershareStopReason", "PowershareType",
    },
    "rear_display_hvac": {"RearDisplayHvacEnabled"},
    "sunroof": {"SunroofInstalled"},
    "tonneau": {"TonneauOpenPercent", "TonneauPosition", "TonneauTentMode"},
}
_OPTIONAL_CAPABILITY_ABSENCE_SESSIONS = 2
_OPTIONAL_CAPABILITY_MINIMUM_FRAMES = 3


def options_changed(previous: Any, current: Any) -> bool:
    """Return whether config entry options differ from the ones in use."""
    if previous is None:
        return True
    return dict(previous) != dict(current or {})


def _stored_token_expiry(tokens: dict[str, Any]) -> float:
    """Return the stored access token expiry as a Unix time, or 0 if unknown."""
    try:
        return float(tokens.get("expires_at") or 0)
    except (TypeError, ValueError):
        return 0


class TeslaVehicleCommandCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Class to manage fetching Tesla vehicle data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        proxy_manager: ProxyManager,
    ) -> None:
        """Initialize."""
        self.entry = entry
        self.proxy_manager = proxy_manager
        self._vehicles = entry.data.get("vehicles", [])
        # Reuse the stored access token while it is valid, so a reload does not
        # force a token refresh (and another entry update) on the next command.
        tokens = entry.data.get("tokens") or {}
        self._access_token: str | None = tokens.get("access_token") or None
        self._token_expires_at: float = (
            _stored_token_expiry(tokens) if self._access_token else 0
        )
        self._telemetry_store = Store[dict[str, Any]](
            hass,
            _TELEMETRY_STORE_VERSION,
            f"{DOMAIN}.{entry.entry_id}.telemetry",
        )
        self._telemetry_receiver_available = False
        self._telemetry_receiver_diagnostics: dict[str, int] = {}
        self._telemetry_metadata: dict[str, dict[str, Any]] = {}
        self._telemetry_raw_signals: dict[str, dict[str, Any]] = {}
        self._balance_rest_since: dict[str, datetime] = {}
        self._capability_valid_signals: dict[str, set[str]] = {}
        self._capability_frame_counts: dict[str, int] = {}
        self._signal_capabilities: dict[str, dict[str, dict[str, Any]]] = {}
        self._capability_listener: (
            Callable[[str, set[str], set[str]], None] | None
        ) = None
        self._telemetry_events = {
            vehicle["vin"]: asyncio.Event() for vehicle in self._vehicles
        }
        self._telemetry_generations = {
            vehicle["vin"]: 0 for vehicle in self._vehicles
        }
        self._command_locks = {
            vehicle["vin"]: asyncio.Lock() for vehicle in self._vehicles
        }
        self._commands_in_progress: set[str] = set()
        self._vehicles_waking: set[str] = set()
        self._pending_command_states: dict[
            tuple[str, str, str], tuple[Any, datetime]
        ] = {}
        self._battery_capacity_models: dict[str, dict[str, Any]] = {}
        self._battery_history_import_in_progress = False
        self._sleep_timers: dict[str, asyncio.TimerHandle] = {}

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=None,
        )

    @property
    def vehicles(self) -> list[dict[str, Any]]:
        """Return configured vehicles."""
        return self._vehicles

    @property
    def access_token(self) -> str | None:
        """Return current access token."""
        return self._access_token

    def set_telemetry_receiver_available(self, available: bool) -> None:
        """Set whether the local Fleet Telemetry receiver is reachable."""
        self._telemetry_receiver_available = available

    def record_telemetry_receiver_error(self, category: str) -> None:
        """Count a bounded receiver error without storing message contents."""
        if category not in {
            "malformed_json",
            "missing_vin",
            "unmanaged_vin",
            "processing_error",
        }:
            raise ValueError("Unknown telemetry receiver error category")
        self._telemetry_receiver_diagnostics[category] = min(
            self._telemetry_receiver_diagnostics.get(category, 0) + 1,
            _TELEMETRY_DIAGNOSTIC_COUNTER_MAX,
        )
        self._telemetry_store.async_delay_save(self._telemetry_store_payload, 30)
        self.async_update_listeners()

    def get_telemetry_receiver_diagnostics(self) -> dict[str, int]:
        """Return receiver-wide bounded error counters."""
        return {
            category: self._telemetry_receiver_diagnostics.get(category, 0)
            for category in (
                "malformed_json",
                "missing_vin",
                "unmanaged_vin",
                "processing_error",
            )
        }

    def set_capability_listener(
        self, listener: Callable[[str, set[str], set[str]], None]
    ) -> None:
        """Set the callback used to apply optional entity capability decisions."""
        self._capability_listener = listener

    def get_capability_diagnostics(self, vin: str) -> dict[str, list[str]]:
        """Return explainable optional-feature capability states for one vehicle."""
        capabilities = self._signal_capabilities.get(vin, {})
        observed = self._capability_valid_signals.get(vin, set())
        supported: list[str] = []
        unsupported: list[str] = []
        not_yet_observed: list[str] = []
        for group_name, signals in _OPTIONAL_CAPABILITY_GROUPS.items():
            if capabilities.get(group_name, {}).get("auto_disabled"):
                unsupported.append(group_name)
            elif observed.intersection(signals):
                supported.append(group_name)
            else:
                not_yet_observed.append(group_name)
        return {
            "supported": sorted(supported),
            "unsupported": sorted(unsupported),
            "not_yet_observed": sorted(not_yet_observed),
        }

    def rescan_capabilities(self, vin: str) -> None:
        """Clear all persisted capability state and begin a new observation run."""
        capabilities = self._signal_capabilities.setdefault(vin, {})
        reenabled = {
            group_name
            for group_name, capability in capabilities.items()
            if capability.get("auto_disabled")
        }
        self._signal_capabilities[vin] = {}
        self._capability_valid_signals.pop(vin, None)
        self._capability_frame_counts.pop(vin, None)
        if reenabled and self._capability_listener:
            self._capability_listener(vin, set(), reenabled)
        self._telemetry_store.async_delay_save(self._telemetry_store_payload, 30)
        self.async_update_listeners()

    def record_telemetry_signal_values(
        self, vin: str, signals: dict[str, Any]
    ) -> None:
        """Track optional raw signals received during the current awake session."""
        valid = self._capability_valid_signals.setdefault(vin, set())
        self._capability_frame_counts[vin] = self._capability_frame_counts.get(vin, 0) + 1
        optional_signals = set().union(*_OPTIONAL_CAPABILITY_GROUPS.values())
        for signal_name, value in signals.items():
            if signal_name not in optional_signals:
                continue
            if value is not None:
                valid.add(signal_name)

        self._apply_reappeared_capabilities(vin, valid)

    def _apply_reappeared_capabilities(
        self, vin: str, valid_signals: set[str]
    ) -> None:
        """Re-enable entities whose previously absent signals become valid."""
        capabilities = self._signal_capabilities.setdefault(vin, {})
        reenabled: set[str] = set()
        for group_name, signals in _OPTIONAL_CAPABILITY_GROUPS.items():
            if not valid_signals.intersection(signals):
                continue
            capability = capabilities.setdefault(group_name, {})
            if capability.get("auto_disabled"):
                capability["auto_disabled"] = False
                reenabled.add(group_name)
            capability["absent_sessions"] = 0

        if reenabled and self._capability_listener:
            self._capability_listener(vin, set(), reenabled)

    def record_telemetry_update(
        self,
        vin: str,
        received_fields: set[str],
        processed_fields: set[str],
        vehicle_capture_at: datetime | None = None,
    ) -> None:
        """Record a successfully processed telemetry message for a vehicle."""
        received_at = datetime.now(timezone.utc)
        metadata = self._telemetry_metadata.get(vin, {})
        updated_metadata = {
            **metadata,
            "last_received": received_at,
            "connectivity_status": "ONLINE",
            "received_fields": sorted(received_fields),
            "processed_fields": sorted(processed_fields),
        }
        if received_fields - processed_fields:
            updated_metadata["partial_frame_count"] = min(
                int(metadata.get("partial_frame_count", 0)) + 1,
                _TELEMETRY_DIAGNOSTIC_COUNTER_MAX,
            )
        updated_metadata["frame_count"] = min(
            int(metadata.get("frame_count", 0)) + 1,
            _TELEMETRY_DIAGNOSTIC_COUNTER_MAX,
        )
        if vehicle_capture_at is not None and vehicle_capture_at.tzinfo is not None:
            capture_at = vehicle_capture_at.astimezone(timezone.utc)
            updated_metadata["last_vehicle_capture"] = capture_at
            updated_metadata["transport_delay_seconds"] = round(
                max(0.0, (received_at - capture_at).total_seconds()), 3
            )
        self._telemetry_metadata[vin] = updated_metadata
        self._telemetry_generations[vin] = (
            self._telemetry_generations.get(vin, 0) + 1
        )
        self._telemetry_events.setdefault(vin, asyncio.Event()).set()
        self._schedule_sleep_transition(vin)

    def set_connectivity_status(self, vin: str, status: str) -> None:
        """Record an explicit vehicle connectivity state from Fleet Telemetry."""
        normalized_status = status.strip().upper()
        metadata = self._telemetry_metadata.setdefault(vin, {})
        metadata["connectivity_status"] = normalized_status

        if normalized_status == "DISCONNECTED":
            self._schedule_sleep_transition(vin)
        elif normalized_status in {"CONNECTED", "ONLINE"}:
            metadata["last_received"] = datetime.now().astimezone()
            self._telemetry_generations[vin] = (
                self._telemetry_generations.get(vin, 0) + 1
            )
            self._telemetry_events.setdefault(vin, asyncio.Event()).set()
            self._schedule_sleep_transition(vin)

        self.async_update_listeners()

    @property
    def telemetry_inactivity_timeout(self) -> timedelta:
        """Return the configured interval after which a vehicle is asleep."""
        minutes = self.entry.options.get(
            CONF_TELEMETRY_INACTIVITY_MINUTES,
            DEFAULT_TELEMETRY_INACTIVITY_MINUTES,
        )
        return timedelta(minutes=float(minutes))

    def is_vehicle_awake(self, vin: str) -> bool:
        """Return whether the vehicle has sent telemetry recently."""
        metadata = self._telemetry_metadata.get(vin, {})
        connectivity_status = str(metadata.get("connectivity_status", "")).strip().upper()
        if connectivity_status == "DISCONNECTED":
            return False

        last_received = metadata.get("last_received")
        return bool(
            isinstance(last_received, datetime)
            and datetime.now().astimezone() - last_received
            <= self.telemetry_inactivity_timeout
        )

    def is_command_in_progress(self, vin: str) -> bool:
        """Return whether a vehicle is waking or executing a command."""
        return vin in self._commands_in_progress

    def is_vehicle_waking(self, vin: str) -> bool:
        """Return whether a vehicle is being woken for a command."""
        return vin in self._vehicles_waking

    def _set_vehicle_waking(self, vin: str, waking: bool) -> None:
        """Publish a vehicle's command-readiness phase."""
        if waking:
            self._vehicles_waking.add(vin)
        else:
            self._vehicles_waking.discard(vin)
        self.async_update_listeners()

    def _require_telemetry_receiver(self) -> None:
        """Require telemetry before using it as command readiness evidence."""
        if not self._telemetry_receiver_available:
            raise RuntimeError(
                "Fleet Telemetry must be running before commands can verify "
                "that the vehicle is awake"
            )

    def _acquire_command_slot(self, vin: str) -> None:
        """Reserve a vehicle for one wake-and-command operation."""
        if vin in self._commands_in_progress:
            raise RuntimeError(f"A command is already in progress for vehicle {vin}")
        self._commands_in_progress.add(vin)
        self.async_update_listeners()

    def _release_command_slot(self, vin: str) -> None:
        """Release a vehicle after its command operation completes."""
        self._commands_in_progress.discard(vin)
        self.async_update_listeners()

    def _schedule_sleep_transition(self, vin: str) -> None:
        """Notify entities when the telemetry inactivity window expires."""
        if timer := self._sleep_timers.pop(vin, None):
            timer.cancel()
        last_received = self._telemetry_metadata.get(vin, {}).get("last_received")
        if not isinstance(last_received, datetime):
            return
        elapsed = datetime.now().astimezone() - last_received
        delay = (self.telemetry_inactivity_timeout - elapsed).total_seconds()
        if delay <= 0:
            self._handle_sleep_timeout(vin)
            return
        self._sleep_timers[vin] = self.hass.loop.call_later(
            delay,
            self._handle_sleep_timeout,
            vin,
        )

    def _handle_sleep_timeout(self, vin: str) -> None:
        """Publish the transition to asleep after telemetry inactivity."""
        self._sleep_timers.pop(vin, None)
        self._complete_capability_session(vin)
        self.async_update_listeners()

    def _complete_capability_session(self, vin: str) -> None:
        """Evaluate optional signals after one complete awake telemetry session."""
        valid = self._capability_valid_signals.pop(vin, set())
        frame_count = self._capability_frame_counts.pop(vin, 0)
        if frame_count < _OPTIONAL_CAPABILITY_MINIMUM_FRAMES:
            return

        capabilities = self._signal_capabilities.setdefault(vin, {})
        disabled: set[str] = set()
        for group_name, signals in _OPTIONAL_CAPABILITY_GROUPS.items():
            capability = capabilities.setdefault(group_name, {})
            if valid.intersection(signals):
                capability["absent_sessions"] = 0
                continue

            capability["absent_sessions"] = (
                int(capability.get("absent_sessions", 0)) + 1
            )
            if (
                capability["absent_sessions"]
                >= _OPTIONAL_CAPABILITY_ABSENCE_SESSIONS
                and not capability.get("auto_disabled")
            ):
                capability["auto_disabled"] = True
                disabled.add(group_name)

        if disabled and self._capability_listener:
            self._capability_listener(vin, disabled, set())
        self._telemetry_store.async_delay_save(self._telemetry_store_payload, 30)

    def _prepare_telemetry_wait(self, vin: str) -> tuple[int, asyncio.Event]:
        """Capture telemetry progress and await the next vehicle frame."""
        generation = self._telemetry_generations.get(vin, 0)
        event = asyncio.Event()
        self._telemetry_events[vin] = event
        return generation, event

    async def _async_wait_for_telemetry_after(
        self,
        vin: str,
        generation: int,
        event: asyncio.Event,
    ) -> None:
        """Wait until a vehicle frame arrives after a captured generation."""
        if self._telemetry_generations.get(vin, 0) > generation:
            return
        await asyncio.wait_for(event.wait(), timeout=WAKE_TELEMETRY_TIMEOUT_SECONDS)

    @staticmethod
    def _validate_command_response(response: Any) -> dict[str, Any]:
        """Reject command responses that Tesla reports as unsuccessful."""
        if not isinstance(response, dict):
            raise RuntimeError("Command returned an invalid response")
        payload = response.get("response", response)
        if not isinstance(payload, dict) or payload.get("result") is not True:
            if isinstance(payload, dict) and payload.get("result") is False:
                reason = payload.get("reason") or "Tesla rejected the command"
                raise RuntimeError(f"Command failed: {reason}")
            raise RuntimeError("Command returned an invalid success response")
        return response

    @staticmethod
    def _wake_response_is_online(response: Any) -> bool:
        """Return whether a wake response explicitly reports an online vehicle."""
        if not isinstance(response, dict):
            return False
        payload = response.get("response", response)
        return (
            isinstance(payload, dict)
            and str(payload.get("state", "")).strip().lower() == "online"
        )

    def shutdown(self) -> None:
        """Cancel coordinator timers."""
        for timer in self._sleep_timers.values():
            timer.cancel()
        self._sleep_timers.clear()

    def get_telemetry_status(self, vin: str) -> dict[str, Any]:
        """Return telemetry health and diagnostic metadata for a vehicle."""
        metadata = self._telemetry_metadata.get(vin, {})
        last_received = metadata.get("last_received")
        processed_fields = set(metadata.get("processed_fields", []))
        has_partial_battery_data = bool(
            {"Soc", "EnergyRemaining"}.intersection(processed_fields)
            and not {"Soc", "EnergyRemaining"}.issubset(processed_fields)
        )
        if not self._telemetry_receiver_available:
            state = "receiver_unavailable"
        elif metadata.get("registration_status") == "failed":
            state = "registration_failed"
        elif last_received and datetime.now(timezone.utc) - last_received <= timedelta(
            minutes=15
        ) and has_partial_battery_data:
            state = "partial_battery_data"
        elif last_received and datetime.now(timezone.utc) - last_received <= timedelta(
            minutes=15
        ):
            state = "receiving"
        elif last_received:
            state = "stale"
        elif self._telemetry_receiver_available:
            state = "waiting"

        return {"state": state, **metadata}

    def get_telemetry_setup_validation(self, vin: str) -> dict[str, Any]:
        """Return sanitized Fleet Telemetry setup checks for one vehicle."""
        if self.get_vehicle_config(vin) is None:
            raise ValueError("Vehicle is not configured")

        hostname_value = self.entry.options.get(CONF_TELEMETRY_HOSTNAME, "")
        hostname = hostname_value.strip() if isinstance(hostname_value, str) else ""
        port = self.entry.options.get(CONF_TELEMETRY_PORT)
        try:
            port_is_valid = 1 <= int(port) <= 65535
        except (TypeError, ValueError):
            port_is_valid = False

        certificate_path = self.proxy_manager.telemetry_ca_path
        metadata = self._telemetry_metadata.get(vin, {})
        last_received = metadata.get("last_received")
        registration_status = metadata.get("registration_status", "not_attempted")
        pending_vins = self.entry.options.get(
            CONF_TELEMETRY_REGISTRATION_REQUIRED_VINS, []
        )
        if isinstance(pending_vins, list) and vin in pending_vins:
            registration_status = "registration_required"

        return {
            "receiver": (
                "available" if self._telemetry_receiver_available else "unavailable"
            ),
            "hostname": "configured" if hostname else "missing",
            "port": "configured" if port_is_valid else "missing_or_invalid",
            "certificate": (
                "available"
                if certificate_path is not None and certificate_path.is_file()
                else "missing"
            ),
            "registration": registration_status,
            "vehicle_frame": (
                "received" if isinstance(last_received, datetime) else "not_received"
            ),
        }

    def validate_telemetry_setup(self, vin: str) -> dict[str, Any]:
        """Publish a timestamped result for an explicit validation action."""
        result = self.get_telemetry_setup_validation(vin)
        self._telemetry_metadata.setdefault(vin, {})["last_validation"] = (
            datetime.now(timezone.utc)
        )
        self._telemetry_store.async_delay_save(self._telemetry_store_payload, 30)
        self.async_update_listeners()
        return result

    @staticmethod
    def _empty_response() -> dict[str, dict[str, Any]]:
        """Return the Fleet API-shaped state used before telemetry arrives."""
        return {
            "charge_state": {},
            "climate_state": {},
            "drive_state": {},
            "vehicle_state": {},
        }

    def _empty_telemetry_data(self) -> dict[str, dict[str, Any]]:
        """Return empty telemetry-backed data for configured vehicles."""
        return {
            vehicle["vin"]: {"response": self._empty_response()}
            for vehicle in self._vehicles
        }

    async def async_load_telemetry_cache(self) -> None:
        """Restore the last telemetry state without reading vehicle data from Tesla."""
        stored_cache = await self._telemetry_store.async_load()
        data = self._empty_telemetry_data()
        stored_data = (
            stored_cache.get("vehicles", {})
            if isinstance(stored_cache, dict) and "vehicles" in stored_cache
            else stored_cache
        )
        if isinstance(stored_data, dict):
            for vin in data:
                cached_vehicle = stored_data.get(vin)
                cached_response = (
                    cached_vehicle.get("response")
                    if isinstance(cached_vehicle, dict)
                    else None
                )
                if isinstance(cached_response, dict):
                    data[vin] = {"response": cached_response}

        if not isinstance(stored_cache, dict):
            self.async_set_updated_data(data)
            return

        for vin, metadata in stored_cache.get("metadata", {}).items():
            if vin not in data or not isinstance(metadata, dict):
                continue
            restored_metadata = dict(metadata)
            last_received = metadata.get("last_received")
            if isinstance(last_received, str):
                try:
                    last_received = datetime.fromisoformat(last_received)
                except ValueError:
                    last_received = None
            if isinstance(last_received, datetime):
                restored_metadata["last_received"] = last_received
                self._telemetry_metadata[vin] = restored_metadata
                if self.is_vehicle_awake(vin):
                    self._schedule_sleep_transition(vin)
            else:
                restored_metadata.pop("last_received", None)
            for timestamp_key in (
                "last_registration",
                "last_validation",
                "last_vehicle_capture",
            ):
                timestamp = restored_metadata.get(timestamp_key)
                if isinstance(timestamp, str):
                    try:
                        restored_metadata[timestamp_key] = datetime.fromisoformat(
                            timestamp
                        )
                    except ValueError:
                        restored_metadata.pop(timestamp_key, None)
            self._telemetry_metadata[vin] = restored_metadata

        raw_signals = stored_cache.get("raw_signals", {})
        if isinstance(raw_signals, dict):
            self._telemetry_raw_signals = {
                vin: signals
                for vin, signals in raw_signals.items()
                if vin in data and isinstance(signals, dict)
            }
        receiver_diagnostics = stored_cache.get("receiver_diagnostics")
        if isinstance(receiver_diagnostics, dict):
            self._telemetry_receiver_diagnostics = {
                category: min(
                    int(receiver_diagnostics.get(category, 0)),
                    _TELEMETRY_DIAGNOSTIC_COUNTER_MAX,
                )
                for category in (
                    "malformed_json",
                    "missing_vin",
                    "unmanaged_vin",
                    "processing_error",
                )
                if isinstance(receiver_diagnostics.get(category, 0), int)
            }
        capabilities = stored_cache.get("signal_capabilities", {})
        if isinstance(capabilities, dict):
            self._signal_capabilities = {
                vin: groups
                for vin, groups in capabilities.items()
                if vin in data and isinstance(groups, dict)
            }
        battery_capacity_models = stored_cache.get("battery_capacity_models", {})
        if isinstance(battery_capacity_models, dict):
            self._battery_capacity_models = {
                vin: self._migrate_battery_capacity_model(model)
                for vin, model in battery_capacity_models.items()
                if vin in data and isinstance(model, dict)
            }
        for vin, vehicle_data in data.items():
            response = vehicle_data.get("response", {})
            charge_state = response.get("charge_state")
            if not isinstance(charge_state, dict):
                charge_state = {}
                response["charge_state"] = charge_state
            for key in (
                "estimated_usable_capacity",
                "estimated_battery_soh",
                "battery_soh_confidence",
            ):
                charge_state.pop(key, None)
            charge_state.update(self._battery_capacity_metrics(vin))
        self.async_set_updated_data(data)

    def get_telemetry_raw_signals(self, vin: str) -> dict[str, Any]:
        """Return persisted raw signals used to reassemble delta records."""
        return dict(self._telemetry_raw_signals.get(vin, {}))

    def _telemetry_store_payload(self) -> dict[str, Any]:
        """Serialize telemetry state and diagnostics for local storage."""
        metadata: dict[str, dict[str, Any]] = {}
        for vin, details in self._telemetry_metadata.items():
            serialized = dict(details)
            for timestamp_key in (
                "last_received",
                "last_registration",
                "last_validation",
                "last_vehicle_capture",
            ):
                timestamp = serialized.get(timestamp_key)
                if isinstance(timestamp, datetime):
                    serialized[timestamp_key] = timestamp.isoformat()
            audit = serialized.get("command_audit")
            if isinstance(audit, dict):
                serialized_audit = dict(audit)
                for timestamp_key in ("dispatch_time", "confirmation_time"):
                    timestamp = serialized_audit.get(timestamp_key)
                    if isinstance(timestamp, datetime):
                        serialized_audit[timestamp_key] = timestamp.isoformat()
                serialized["command_audit"] = serialized_audit
            metadata[vin] = serialized
        return {
            "vehicles": self.data if isinstance(self.data, dict) else {},
            "metadata": metadata,
            "raw_signals": self._telemetry_raw_signals,
            "receiver_diagnostics": self.get_telemetry_receiver_diagnostics(),
            "signal_capabilities": self._signal_capabilities,
            "battery_capacity_models": self._battery_capacity_models,
        }

    def record_battery_capacity_sample(
        self,
        vin: str,
        soc_percent: Any,
        energy_remaining_kwh: Any,
        observed_at: datetime | None = None,
        source: str = "live",
        temperature_c: Any = None,
        charge_energy_added_kwh: Any = None,
        charge_type: str | None = None,
    ) -> dict[str, Any]:
        """Feed one same-record SOC/energy pair into the window state machine."""
        if (
            not self._is_finite_number(soc_percent)
            or not self._is_finite_number(energy_remaining_kwh)
            or not 0 <= soc_percent <= 100
            or energy_remaining_kwh < 0
        ):
            return self._battery_capacity_metrics(vin)

        now = observed_at or datetime.now(timezone.utc)
        if now.tzinfo is None:
            return self._battery_capacity_metrics(vin)
        now = now.astimezone(timezone.utc)

        temperature = (
            float(temperature_c) if self._is_finite_number(temperature_c) else None
        )
        sample = {
            "soc": float(soc_percent),
            "energy": float(energy_remaining_kwh),
            "timestamp": now.isoformat(),
            "temperature": temperature,
            "charge_energy_added": (
                float(charge_energy_added_kwh)
                if self._is_finite_number(charge_energy_added_kwh)
                else None
            ),
            "charge_type": charge_type if charge_type in ("ac", "dc") else None,
        }
        normalized_source = "recorder" if source == "recorder" else "live"

        model = self._battery_capacity_models.setdefault(vin, {})
        if sample["soc"] >= _BATTERY_HIGH_SOC_MIN_PERCENT:
            self._record_high_soc_observation(model, sample, normalized_source)

        if normalized_source == "live":
            # Live windows are bounded solely by charge-state transitions (see
            # record_battery_charge_state) so a session's start/end values are
            # never taken from a sample that may be offset from the true SOC
            # at that exact moment. This just tracks the freshest known pair
            # and lazily anchors a window if the current mode has none yet
            # (e.g. recovering after a transition whose anchor was too stale).
            model["latest_live_sample"] = sample
            mode = model.get("charging_state_mode")
            live_window = model.get("live_window")
            if mode is not None and not isinstance(live_window, dict):
                model["live_window"] = self._new_live_window(sample, mode)
            elif isinstance(live_window, dict):
                # Only collected for the regression diagnostic; the window's
                # own start/end boundary is set solely at charge-state
                # transitions (see record_battery_charge_state).
                samples = live_window.setdefault("samples", [])
                if len(samples) < _BATTERY_WINDOW_MAX_REGRESSION_SAMPLES:
                    samples.append((sample["soc"], sample["energy"]))
            return self._battery_capacity_metrics(vin)

        active = model.get("active_window")
        if (
            not isinstance(active, dict)
            or active.get("source") != normalized_source
        ):
            model["active_window"] = self._new_active_window(sample, normalized_source)
            return self._battery_capacity_metrics(vin)

        try:
            last = active["last"]
            last_timestamp = datetime.fromisoformat(last["timestamp"])
            if last_timestamp.tzinfo is None:
                raise ValueError("naive battery timestamp")
            last_soc = float(last["soc"])
        except (KeyError, TypeError, ValueError):
            model["active_window"] = self._new_active_window(sample, normalized_source)
            return self._battery_capacity_metrics(vin)

        # A long silence ends the current same-direction run.
        if now - last_timestamp > _BATTERY_CAPACITY_MAX_SESSION_GAP:
            self._finalize_or_discard_window(vin, active)
            model["active_window"] = self._new_active_window(sample, normalized_source)
            return self._battery_capacity_metrics(vin)

        soc_step = sample["soc"] - last_soc
        if abs(soc_step) < _BATTERY_CAPACITY_SOC_EPSILON:
            # No meaningful SOC change; keep the window open and advance time.
            self._extend_active_window(active, sample)
            return self._battery_capacity_metrics(vin)

        step_direction = "charging" if soc_step > 0 else "discharging"
        direction = active.get("direction")
        if direction not in ("charging", "discharging"):
            active["direction"] = step_direction
            active["reversal_streak"] = 0
            self._extend_active_window(active, sample)
            return self._battery_capacity_metrics(vin)

        if step_direction != direction:
            if abs(soc_step) <= _BATTERY_CAPACITY_REVERSAL_TOLERANCE_PCT:
                streak = int(active.get("reversal_streak", 0)) + 1
                active["reversal_streak"] = streak
                if streak < _BATTERY_CAPACITY_REVERSAL_STREAK_LIMIT:
                    # Small opposite step (regen jitter); treat as noise, but advance time.
                    active["last"]["timestamp"] = sample["timestamp"]
                    temperature = sample.get("temperature")
                    if temperature is not None:
                        active["temp_sum"] = float(active.get("temp_sum", 0.0)) + float(temperature)
                        active["temp_count"] = int(active.get("temp_count", 0)) + 1
                    return self._battery_capacity_metrics(vin)
            self._finalize_or_discard_window(vin, active)
            model["active_window"] = self._new_active_window(sample, normalized_source)
            return self._battery_capacity_metrics(vin)

        active["reversal_streak"] = 0
        self._extend_active_window(active, sample)
        return self._battery_capacity_metrics(vin)

    @staticmethod
    def _new_active_window(sample: dict[str, Any], source: str) -> dict[str, Any]:
        """Return a fresh active window anchored on a sample."""
        temperature = sample.get("temperature")
        return {
            "start": dict(sample),
            "last": dict(sample),
            "direction": None,
            "reversal_streak": 0,
            "source": source,
            "temp_sum": float(temperature) if temperature is not None else 0.0,
            "temp_count": 1 if temperature is not None else 0,
            "samples": [(sample["soc"], sample["energy"])],
        }

    @staticmethod
    def _extend_active_window(
        active: dict[str, Any], sample: dict[str, Any]
    ) -> None:
        """Advance the active window's end with a new sample."""
        active["last"] = dict(sample)
        temperature = sample.get("temperature")
        if temperature is not None:
            active["temp_sum"] = float(active.get("temp_sum", 0.0)) + float(temperature)
            active["temp_count"] = int(active.get("temp_count", 0)) + 1
        samples = active.setdefault("samples", [])
        if len(samples) < _BATTERY_WINDOW_MAX_REGRESSION_SAMPLES:
            samples.append((sample["soc"], sample["energy"]))

    @staticmethod
    def _new_live_window(sample: dict[str, Any], mode: str) -> dict[str, Any]:
        """Return a charge-state-anchored window pinned to one boundary sample.

        Unlike a recorder window, a live window is never extended sample by
        sample: its "last" value is only ever overwritten once, by the fresh
        sample that closes it at the next charge-state transition. Same-frame
        live samples seen in between are still collected in "samples" purely
        as a regression diagnostic (see _linear_regression); they never move
        the window's own start/end boundary.
        """
        temperature = sample.get("temperature")
        return {
            "start": dict(sample),
            "last": dict(sample),
            "direction": "charging" if mode == "charging" else "discharging",
            "source": "live",
            "temp_sum": float(temperature) if temperature is not None else 0.0,
            "temp_count": 1 if temperature is not None else 0,
            "samples": [(sample["soc"], sample["energy"])],
        }

    @staticmethod
    def _is_recent_enough(sample: dict[str, Any], reference_time: datetime) -> bool:
        """Return whether a sample is close enough to reference_time to trust
        as the SOC/energy pair at that moment, guarding against a stale or
        out-of-order pairing being used as a session boundary.
        """
        try:
            sample_time = datetime.fromisoformat(sample["timestamp"])
        except (KeyError, TypeError, ValueError):
            return False
        if sample_time.tzinfo is None:
            return False
        return abs(reference_time - sample_time) <= _BATTERY_WINDOW_ANCHOR_MAX_AGE

    def record_battery_charge_state(
        self,
        vin: str,
        charging_state: Any,
        observed_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Track charging/resting sessions bounded solely by charge-state.

        A charging window spans exactly from charging-start to charging-end.
        A resting window spans from charging-end to the next charging-start,
        covering the full off-charger period (driving, parking, and standby
        drain) as one session, since intermediate telemetry while parked may
        be sparse or delayed. Each boundary uses the freshest known live
        SOC/energy pair rather than accumulating through intermediate
        samples, so a session's endpoints are never built from values that
        may be offset in time from each other.
        """
        if not isinstance(charging_state, str):
            return self._battery_capacity_metrics(vin)

        model = self._battery_capacity_models.setdefault(vin, {})
        is_charging = charging_state.strip().casefold() == "charging"
        new_mode = "charging" if is_charging else "resting"
        previous_mode = model.get("charging_state_mode")
        model["charging_state_mode"] = new_mode

        anchor = model.get("latest_live_sample")
        # Persisted models can survive a restart, so latest_live_sample may
        # be hours old; require the same freshness for the very first
        # observed transition as for every later one, or a stale sample
        # could seed a window whose start no longer reflects reality.
        anchor_is_fresh = (
            isinstance(anchor, dict)
            and observed_at is not None
            and self._is_recent_enough(anchor, observed_at)
        )
        if previous_mode is None:
            # First observed state; nothing to close yet.
            if anchor_is_fresh and not isinstance(model.get("live_window"), dict):
                model["live_window"] = self._new_live_window(anchor, new_mode)
            return self._battery_capacity_metrics(vin)

        if new_mode == previous_mode:
            return self._battery_capacity_metrics(vin)

        current_window = model.get("live_window")
        if isinstance(current_window, dict) and anchor_is_fresh:
            current_window["last"] = dict(anchor)
            temperature = anchor.get("temperature")
            if temperature is not None:
                current_window["temp_sum"] = (
                    float(current_window.get("temp_sum", 0.0)) + float(temperature)
                )
                current_window["temp_count"] = (
                    int(current_window.get("temp_count", 0)) + 1
                )
            self._finalize_or_discard_window(vin, current_window)
        model["live_window"] = (
            self._new_live_window(anchor, new_mode) if anchor_is_fresh else None
        )
        return self._battery_capacity_metrics(vin)

    def flush_active_battery_window(self, vin: str) -> None:
        """Close any open window so a completed run can be scored."""
        model = self._battery_capacity_models.get(vin)
        if not isinstance(model, dict):
            return
        active = model.get("active_window")
        if isinstance(active, dict):
            self._finalize_or_discard_window(vin, active)
        model["active_window"] = None

    def _finalize_stale_recorder_window(
        self, vin: str, reference_time: datetime
    ) -> bool:
        """Close a Recorder session after a real silent gap has elapsed."""
        model = self._battery_capacity_models.get(vin)
        if not isinstance(model, dict):
            return False
        active = model.get("active_window")
        if not isinstance(active, dict) or active.get("source") != "recorder":
            return False
        try:
            last_time = datetime.fromisoformat(active["last"]["timestamp"])
        except (KeyError, TypeError, ValueError):
            return False
        if last_time.tzinfo is None or reference_time - last_time <= _BATTERY_CAPACITY_MAX_SESSION_GAP:
            return False
        self._finalize_or_discard_window(vin, active)
        model["active_window"] = None
        return True

    def reset_battery_capacity_history(self, vin: str, scope: str = "all") -> None:
        """Discard selected persisted estimator evidence for a vehicle."""
        if scope not in {"all", "live", "recorder"}:
            raise ValueError("Battery history reset scope must be all, live, or recorder")

        model = self._battery_capacity_models.setdefault(
            vin, {"model_version": _BATTERY_CAPACITY_MODEL_VERSION}
        )
        for key in ("accepted_windows", "rejected_windows"):
            windows = model.get(key)
            if not isinstance(windows, list):
                model[key] = []
                continue
            if scope == "all":
                model[key] = []
            else:
                model[key] = [
                    window
                    for window in windows
                    if isinstance(window, dict) and window.get("source") != scope
                ]

        # These are derived summaries of the accepted evidence; they must be
        # rebuilt whenever the underlying windows are reset to avoid stale
        # capacity values persisting across a recalculation.
        for key in ("daily_snapshots", "high_soc_observations"):
            if scope == "all" or key in model:
                model[key] = []

        active = model.get("active_window")
        if scope == "all" or (
            isinstance(active, dict) and active.get("source") == scope
        ):
            model["active_window"] = None
        if scope in ("all", "live"):
            model["live_window"] = None
            model.pop("latest_live_sample", None)
            model.pop("charging_state_mode", None)
        if scope in ("all", "recorder"):
            for key in (
                "history_import_attempted_at",
                "history_import_completed_at",
                "history_import_last_pair_count",
                "history_import_last_failure_at",
            ):
                model.pop(key, None)
        model["last_reset_scope"] = scope
        model["last_reset"] = datetime.now(timezone.utc).isoformat()
        self._telemetry_store.async_delay_save(self._telemetry_store_payload, 30)
        self.async_update_listeners()

    @staticmethod
    def _in_progress_window_summary(
        window: Any, latest_sample: Any = None
    ) -> dict[str, Any] | None:
        """Return a read-only snapshot of a window that has not closed yet.

        A window can legitimately stay open for a long time (e.g. a
        Recorder-imported session only closes on a real reversal or a
        6-hour gap, by design, to avoid fragmenting one continuous session
        across import batches). Without this, that evidence is invisible
        in diagnostics until it eventually closes.

        A live window's own "last" is only ever overwritten once, at
        close (see _new_live_window); latest_sample lets the "current"
        side of the snapshot reflect the freshest known live sample
        instead of the stale start-of-window value in the meantime.
        """
        if not isinstance(window, dict):
            return None
        try:
            start = window["start"]
            last = latest_sample if isinstance(latest_sample, dict) else window["last"]
            start_soc = float(start["soc"])
            current_soc = float(last["soc"])
            start_energy = float(start["energy"])
            current_energy = float(last["energy"])
        except (KeyError, TypeError, ValueError):
            return None
        delta_soc = abs(current_soc - start_soc)
        capacity_kwh_so_far = (
            round(abs(current_energy - start_energy) / delta_soc * 100, 3)
            if delta_soc > 0
            else None
        )
        return {
            "start_soc": round(start_soc, 3),
            "current_soc": round(current_soc, 3),
            "delta_soc_so_far": round(delta_soc, 3),
            "capacity_kwh_so_far": capacity_kwh_so_far,
            "direction": window.get("direction"),
            "source": window.get("source"),
            "start_time": start.get("timestamp"),
            "last_update_time": last.get("timestamp"),
        }

    def _finalize_or_discard_window(
        self, vin: str, active: dict[str, Any]
    ) -> None:
        """Close an active window, storing it as accepted or rejected."""
        try:
            start = active["start"]
            last = active["last"]
            start_soc = float(start["soc"])
            end_soc = float(last["soc"])
            start_energy = float(start["energy"])
            end_energy = float(last["energy"])
        except (KeyError, TypeError, ValueError):
            return

        delta_soc = abs(end_soc - start_soc)
        if delta_soc < self._battery_min_soc_span(vin):
            return  # Not enough span; drop silently.

        delta_energy = abs(end_energy - start_energy)
        capacity_kwh = delta_energy / delta_soc * 100
        direction = active.get("direction")
        if direction not in ("charging", "discharging"):
            direction = "charging" if end_soc >= start_soc else "discharging"
        source = active.get("source")
        source = source if source in ("live", "recorder") else "unknown"
        temp_count = int(active.get("temp_count", 0))
        temperature_c = (
            round(float(active.get("temp_sum", 0.0)) / temp_count, 2)
            if temp_count > 0
            else None
        )

        # Regression diagnostics: a linear fit over every same-frame SOC/energy
        # pair observed while the window was open. This never feeds back into
        # capacity_kwh above (still a pure endpoint delta); it is only an
        # independent quality signal, and gates acceptance when it is poor.
        samples = active.get("samples")
        regression = (
            self._linear_regression(samples) if isinstance(samples, list) else None
        )
        if regression is not None:
            slope, intercept, r_squared, rmse = regression
            regression_fields = {
                "regression_slope_kwh_per_soc": round(slope, 4),
                "regression_intercept_kwh": round(intercept, 3),
                "regression_r_squared": round(r_squared, 4),
                "regression_rmse_kwh": round(rmse, 4),
                "regression_sample_count": len(samples),
            }
        else:
            regression_fields = {
                "regression_slope_kwh_per_soc": None,
                "regression_intercept_kwh": None,
                "regression_r_squared": None,
                "regression_rmse_kwh": None,
                "regression_sample_count": len(samples) if isinstance(samples, list) else 0,
            }

        # Charger-side cross-check: compares the charger-metered energy added
        # this session (ACChargingEnergyIn/DCChargingEnergyIn) against the
        # BMS-side delta_energy for the same window. Charging-direction
        # windows only; also purely diagnostic, never used in capacity_kwh.
        charge_energy_added_kwh = None
        implied_charging_loss_pct = None
        charge_type = None
        if direction == "charging":
            start_added = start.get("charge_energy_added")
            end_added = last.get("charge_energy_added")
            if self._is_finite_number(start_added) and self._is_finite_number(end_added):
                added_delta = float(end_added) - float(start_added)
                if added_delta > 0:
                    charge_energy_added_kwh = round(added_delta, 3)
                    implied_charging_loss_pct = round(
                        (added_delta - delta_energy) / added_delta * 100, 2
                    )
            charge_type = last.get("charge_type") or start.get("charge_type")

        window = {
            "start_soc": round(start_soc, 3),
            "end_soc": round(end_soc, 3),
            "start_energy": round(start_energy, 3),
            "end_energy": round(end_energy, 3),
            "delta_soc": round(delta_soc, 3),
            "delta_energy": round(delta_energy, 3),
            "capacity_kwh": round(capacity_kwh, 3),
            "start_time": start.get("timestamp"),
            "end_time": last.get("timestamp"),
            "direction": direction,
            "source": source,
            "temperature_c": temperature_c,
            "charge_energy_added_kwh": charge_energy_added_kwh,
            "implied_charging_loss_pct": implied_charging_loss_pct,
            "charge_type": charge_type,
            "rejected": False,
            "rejection_reason": None,
            **regression_fields,
        }

        model = self._battery_capacity_models.setdefault(vin, {})
        if not _BATTERY_CAPACITY_MIN_KWH <= capacity_kwh <= _BATTERY_CAPACITY_MAX_KWH:
            self._store_rejected_window(
                model, window, f"implausible capacity {capacity_kwh:.1f} kWh"
            )
            return

        if regression is not None and r_squared < _BATTERY_WINDOW_MIN_R_SQUARED:
            self._store_rejected_window(
                model,
                window,
                f"poor linear fit (R\u00b2={r_squared:.4f} < "
                f"{_BATTERY_WINDOW_MIN_R_SQUARED:.2f})",
            )
            return

        current_median = self._weighted_median_capacity(
            self._recent_accepted_windows(self._valid_accepted_windows(model))
        )
        if current_median is not None and current_median > 0:
            deviation = abs(capacity_kwh - current_median) / current_median * 100
            if deviation > _BATTERY_CAPACITY_OUTLIER_DEVIATION_PCT:
                self._store_rejected_window(
                    model, window, f"deviates {deviation:.1f}% from rolling median"
                )
                return

        accepted = model.get("accepted_windows")
        accepted = list(accepted) if isinstance(accepted, list) else []
        accepted.append(window)
        accepted.sort(key=lambda item: item.get("end_time") or "", reverse=True)
        model["accepted_windows"] = accepted[:_BATTERY_CAPACITY_MAX_ESTIMATES]

    @staticmethod
    def _store_rejected_window(
        model: dict[str, Any], window: dict[str, Any], reason: str
    ) -> None:
        """Retain an implausible window for diagnostics, excluded from metrics."""
        rejected_window = dict(window)
        rejected_window["rejected"] = True
        rejected_window["rejection_reason"] = reason
        rejected = model.get("rejected_windows")
        rejected = list(rejected) if isinstance(rejected, list) else []
        rejected.append(rejected_window)
        rejected.sort(key=lambda item: item.get("end_time") or "", reverse=True)
        model["rejected_windows"] = rejected[:_BATTERY_CAPACITY_MAX_REJECTED]

    @staticmethod
    def _record_high_soc_observation(
        model: dict[str, Any], sample: dict[str, Any], source: str
    ) -> None:
        """Retain a bounded high-SOC comparison observation for diagnostics."""
        capacity_kwh = sample["energy"] / sample["soc"] * 100
        observations = model.get("high_soc_observations")
        observations = list(observations) if isinstance(observations, list) else []
        observations.append(
            {
                "soc": round(sample["soc"], 3),
                "energy": round(sample["energy"], 3),
                "capacity_kwh": round(capacity_kwh, 3),
                "timestamp": sample["timestamp"],
                "source": source,
            }
        )
        observations.sort(key=lambda item: item.get("timestamp") or "", reverse=True)
        model["high_soc_observations"] = observations[:_BATTERY_HIGH_SOC_MAX_OBSERVATIONS]

    @classmethod
    def _valid_accepted_windows(
        cls,
        model: dict[str, Any],
        vin: str | None = None,
        min_soc_span: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return non-rejected accepted windows that pass sanity bounds."""
        windows = model.get("accepted_windows")
        if not isinstance(windows, list):
            return []
        threshold = (
            float(min_soc_span)
            if cls._is_finite_number(min_soc_span)
            else _BATTERY_CAPACITY_MIN_SOC_SPAN
        )
        valid: list[dict[str, Any]] = []
        for window in windows:
            if not isinstance(window, dict) or window.get("rejected"):
                continue
            capacity = window.get("capacity_kwh")
            delta_soc = window.get("delta_soc")
            if (
                cls._is_finite_number(capacity)
                and _BATTERY_CAPACITY_MIN_KWH <= capacity <= _BATTERY_CAPACITY_MAX_KWH
                and cls._is_finite_number(delta_soc)
                and threshold <= float(delta_soc) <= 100
            ):
                valid.append(window)
        return valid

    @staticmethod
    def _weighted_median_capacity(
        windows: list[dict[str, Any]],
    ) -> float | None:
        """Return the ΔSOC-weighted median capacity across windows.

        Used only as the noise-rejection baseline when accepting a new
        session; it is deliberately not used for the published estimate
        because a handful of smaller sessions can outvote one large,
        far more reliable session even though no individual smaller
        session outweighs it.
        """
        if not windows:
            return None
        ordered = sorted(windows, key=lambda item: float(item["capacity_kwh"]))
        total_weight = sum(float(item["delta_soc"]) for item in ordered)
        if total_weight <= 0:
            return float(median([float(item["capacity_kwh"]) for item in ordered]))
        half_weight = total_weight / 2
        cumulative = 0.0
        for window in ordered:
            cumulative += float(window["delta_soc"])
            if cumulative >= half_weight:
                return float(window["capacity_kwh"])
        return float(ordered[-1]["capacity_kwh"])

    @staticmethod
    def _weighted_average_capacity(
        windows: list[dict[str, Any]],
    ) -> float | None:
        """Return the ΔSOC-weighted average capacity across windows.

        Each session contributes in direct proportion to its own SOC
        span, so a large, reliable session (e.g. a near-full charge)
        is properly reflected instead of being outvoted by the
        combined weight of several smaller sessions.
        """
        if not windows:
            return None
        total_weight = sum(float(window["delta_soc"]) for window in windows)
        if total_weight <= 0:
            return sum(float(window["capacity_kwh"]) for window in windows) / len(
                windows
            )
        weighted_sum = sum(
            float(window["capacity_kwh"]) * float(window["delta_soc"])
            for window in windows
        )
        return weighted_sum / total_weight

    @staticmethod
    def _linear_regression(
        points: list[tuple[float, float]],
    ) -> tuple[float, float, float, float] | None:
        """Fit energy = intercept + slope * soc via ordinary least squares.

        Returns (slope, intercept, r_squared, rmse), or None when there are
        too few points or the SOC values have no spread to fit against. This
        is a diagnostic layer only: it never feeds into capacity_kwh, which
        remains the simple endpoint-based delta calculation.
        """
        n = len(points)
        if n < _BATTERY_WINDOW_MIN_REGRESSION_SAMPLES:
            return None
        mean_x = sum(x for x, _ in points) / n
        mean_y = sum(y for _, y in points) / n
        ss_xx = sum((x - mean_x) ** 2 for x, _ in points)
        if ss_xx <= 0:
            return None
        ss_xy = sum((x - mean_x) * (y - mean_y) for x, y in points)
        slope = ss_xy / ss_xx
        intercept = mean_y - slope * mean_x
        ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in points)
        ss_tot = sum((y - mean_y) ** 2 for _, y in points)
        r_squared = 1.0 if ss_tot <= 0 else 1.0 - ss_res / ss_tot
        rmse = math.sqrt(ss_res / n)
        return slope, intercept, r_squared, rmse

    @staticmethod
    def _implied_soc_zero_reserve_kwh(
        observations: list[dict[str, Any]], slope_kwh: float
    ) -> float | None:
        """Return the median energy a proportional model misses at 0% SOC.

        If EnergyRemaining were exactly proportional to SOC, each high-SOC
        observation's energy should equal slope_kwh/100 * soc. A consistent
        positive gap across observations is evidence of a reserve that
        persists even at indicated 0% SOC. This is a read-only cross-check
        against already-collected data; it never feeds back into
        capacity_kwh or the published estimate.
        """
        valid = [
            observation
            for observation in observations
            if isinstance(observation, dict)
            and TeslaVehicleCommandCoordinator._is_finite_number(observation.get("soc"))
            and TeslaVehicleCommandCoordinator._is_finite_number(observation.get("energy"))
        ]
        if not valid:
            return None
        implied = [
            float(observation["energy"]) - slope_kwh / 100 * float(observation["soc"])
            for observation in valid
        ]
        return float(median(implied))

    @staticmethod
    def _median_absolute_deviation(
        values: list[float], center: float
    ) -> float:
        """Return the median absolute deviation of values around a center."""
        if not values:
            return 0.0
        return float(median([abs(value - center) for value in values]))

    @classmethod
    def _stable_regression_intercept(
        cls, windows: list[dict[str, Any]]
    ) -> tuple[float | None, float | None, bool]:
        """Return the fitted BMS offset and whether it is consistent enough to use."""
        intercepts = [
            float(window["regression_intercept_kwh"])
            for window in windows
            if cls._is_finite_number(window.get("regression_intercept_kwh"))
        ]
        if not intercepts:
            return None, None, False
        intercept_median = float(median(intercepts))
        intercept_mad = cls._median_absolute_deviation(intercepts, intercept_median)
        capacities = [
            float(window["capacity_kwh"])
            for window in windows
            if cls._is_finite_number(window.get("capacity_kwh"))
        ]
        capacity_median = float(median(capacities)) if capacities else None
        return (
            intercept_median,
            intercept_mad,
            len(intercepts) >= _BATTERY_INTERCEPT_STABILITY_MIN_COUNT
            and intercept_median > 0
            and capacity_median is not None
            and intercept_mad
            <= capacity_median * _BATTERY_INTERCEPT_STABILITY_MAD_PCT / 100,
        )

    @staticmethod
    def _parse_window_end_time(window: dict[str, Any]) -> datetime | None:
        """Return a window's parsed, timezone-aware end_time, if valid."""
        end_time = window.get("end_time")
        if not isinstance(end_time, str):
            return None
        try:
            parsed = datetime.fromisoformat(end_time)
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else None

    @classmethod
    def _newest_accepted_window(
        cls, windows: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Return the accepted window with the most recent valid end_time."""
        timestamped = [
            (end_time, window)
            for window in windows
            if (end_time := cls._parse_window_end_time(window)) is not None
        ]
        if not timestamped:
            return None
        return max(timestamped, key=lambda item: item[0])[1]

    @classmethod
    def _recent_accepted_windows(
        cls, windows: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Return the most recent accepted windows, bounded in count.

        Bounding by recency (rather than a lifetime blend) lets sustained
        recent measurements move the estimate instead of being permanently
        diluted by old evidence, while still combining multiple recent
        sessions so one small or noisy session can't override several large,
        reliable ones from the same charging weekend.
        """
        timestamped = [
            (end_time, window)
            for window in windows
            if (end_time := cls._parse_window_end_time(window)) is not None
        ]
        if not timestamped:
            return list(windows)
        timestamped.sort(key=lambda item: item[0], reverse=True)
        return [
            window
            for _, window in timestamped[:_BATTERY_CAPACITY_RECENT_WINDOW_COUNT]
        ]

    def _battery_reference_capacity(self, vin: str) -> float:
        """Return the configured usable-when-new capacity, or 0 if unset."""
        references = self.entry.options.get(CONF_BATTERY_REFERENCE_CAPACITIES, {})
        reference = references.get(vin) if isinstance(references, dict) else None
        if self._is_finite_number(reference) and reference > 0:
            return float(reference)
        return 0.0

    def _battery_min_soc_span(self, vin: str) -> float:
        """Return the configured minimum SOC span for a vehicle window."""
        min_soc_spans = self.entry.options.get(CONF_BATTERY_MIN_SOC_SPANS, {})
        threshold = min_soc_spans.get(vin) if isinstance(min_soc_spans, dict) else None
        if self._is_finite_number(threshold):
            return float(threshold)
        return _BATTERY_CAPACITY_MIN_SOC_SPAN

    def _battery_capacity_metrics(self, vin: str) -> dict[str, Any]:
        """Return capacity, SOH, and confidence from the most recent sessions."""
        model = self._battery_capacity_models.get(vin, {})
        windows = self._valid_accepted_windows(
            model, vin, self._battery_min_soc_span(vin)
        )
        if not windows:
            return {}
        recent_windows = self._recent_accepted_windows(windows)
        estimate = self._weighted_average_capacity(recent_windows)
        if estimate is None:
            return {}
        soc_window_capacity = float(estimate)
        intercept, _, intercept_stable = self._stable_regression_intercept(
            windows
        )
        displayed_slope = round(soc_window_capacity, 3)
        displayed_offset = round(intercept, 3) if intercept_stable else None
        estimated_capacity = round(
            displayed_slope + displayed_offset
            if displayed_offset is not None
            else displayed_slope,
            3,
        )
        confidence = round(
            min(100.0, sum(float(window["delta_soc"]) for window in recent_windows)),
            1,
        )
        metrics: dict[str, Any] = {
            "estimated_usable_capacity": estimated_capacity,
            "soc_window_capacity_kwh": displayed_slope,
            "bms_energy_offset_kwh": displayed_offset,
            "battery_soh_confidence": confidence,
        }
        reference_capacity_kwh = self._battery_reference_capacity(vin)
        if reference_capacity_kwh > 0:
            metrics["estimated_battery_soh"] = round(
                estimated_capacity / reference_capacity_kwh * 100, 1
            )
        return metrics

    def _record_daily_battery_snapshot(self, vin: str) -> None:
        """Persist one bounded daily snapshot when a valid estimate exists."""
        metrics = self._battery_capacity_metrics(vin)
        capacity = metrics.get("estimated_usable_capacity")
        if capacity is None:
            return
        model = self._battery_capacity_models.setdefault(vin, {})
        day = datetime.now(timezone.utc).date().isoformat()
        snapshots = model.get("daily_snapshots")
        snapshots = (
            [item for item in snapshots if isinstance(item, dict)]
            if isinstance(snapshots, list)
            else []
        )
        snapshot = {
            "date": day,
            "usable_capacity_kwh": capacity,
            "soh_percent": metrics.get("estimated_battery_soh"),
            "confidence": metrics.get("battery_soh_confidence"),
        }
        snapshots = [item for item in snapshots if item.get("date") != day]
        snapshots.append(snapshot)
        snapshots.sort(key=lambda item: item.get("date") or "", reverse=True)
        model["daily_snapshots"] = snapshots[:_BATTERY_SNAPSHOT_MAX_DAYS]

    def get_battery_capacity_diagnostics(self, vin: str) -> dict[str, Any]:
        """Return accepted capacity windows and data-quality indicators."""
        model = self._battery_capacity_models.get(vin, {})
        windows = self._valid_accepted_windows(
            model, vin, self._battery_min_soc_span(vin)
        )
        rejected = model.get("rejected_windows")
        rejected_windows = [
            window for window in rejected if isinstance(window, dict)
        ] if isinstance(rejected, list) else []
        rejected_count = len(rejected_windows)
        accepted_source_counts = {
            source: sum(window.get("source") == source for window in windows)
            for source in ("live", "recorder")
        }
        rejected_source_counts = {
            source: sum(window.get("source") == source for window in rejected_windows)
            for source in ("live", "recorder")
        }
        active_window = model.get("active_window")
        recorder_window_in_progress = (
            self._in_progress_window_summary(active_window)
            if isinstance(active_window, dict) and active_window.get("source") == "recorder"
            else None
        )
        live_window_in_progress = self._in_progress_window_summary(
            model.get("live_window"), model.get("latest_live_sample")
        )
        if not windows:
            return {
                "accepted_window_count": 0,
                "accepted_windows": [],
                "accepted_window_sources": accepted_source_counts,
                "recorder_window_in_progress": recorder_window_in_progress,
                "live_window_in_progress": live_window_in_progress,
                "soc_window_capacity_kwh": None,
                "bms_energy_offset_kwh": None,
                "bms_energy_at_100_percent_kwh": None,
                "published_capacity_uses_bms_offset": False,
                "implied_soc_zero_reserve_kwh": None,
                "regression_intercept_sample_count": 0,
                "regression_intercept_median_kwh": None,
                "regression_intercept_mad_kwh": None,
                "regression_intercept_stable": False,
                "history_import_attempted_at": model.get("history_import_attempted_at"),
                "history_import_completed_at": model.get("history_import_completed_at"),
                "history_import_last_pair_count": model.get("history_import_last_pair_count"),
                "history_import_last_failure_at": model.get("history_import_last_failure_at"),
                "rejected_window_count": rejected_count,
                "rejected_window_sources": rejected_source_counts,
                "rejected_windows": [
                    {
                        "capacity_kwh": window.get("capacity_kwh"),
                        "delta_soc": window.get("delta_soc"),
                        "end_time": window.get("end_time"),
                        "source": window.get("source", "unknown"),
                        "rejection_reason": window.get("rejection_reason"),
                        "regression_r_squared": window.get("regression_r_squared"),
                        "charge_energy_added_kwh": window.get("charge_energy_added_kwh"),
                        "implied_charging_loss_pct": window.get("implied_charging_loss_pct"),
                        "charge_type": window.get("charge_type"),
                    }
                    for window in rejected_windows
                ],
            }

        recent_windows = self._recent_accepted_windows(windows)
        capacities = [float(window["capacity_kwh"]) for window in recent_windows]
        estimate = self._weighted_average_capacity(recent_windows)
        intercepts = [
            float(window["regression_intercept_kwh"])
            for window in recent_windows
            if self._is_finite_number(window.get("regression_intercept_kwh"))
        ]
        intercept_median, intercept_mad, intercept_stable = (
            self._stable_regression_intercept(recent_windows)
        )
        displayed_slope = round(float(estimate), 3) if estimate is not None else None
        displayed_offset = round(intercept_median, 3) if intercept_stable else None
        bms_energy_at_100_percent = (
            round(displayed_slope + displayed_offset, 3)
            if displayed_slope is not None and displayed_offset is not None
            else None
        )
        published_capacity = (
            bms_energy_at_100_percent
            if bms_energy_at_100_percent is not None
            else estimate
        )
        observations = model.get("high_soc_observations")
        high_soc_capacities = [
            float(observation["capacity_kwh"])
            for observation in observations
            if isinstance(observation, dict)
            and self._is_finite_number(observation.get("capacity_kwh"))
        ] if isinstance(observations, list) else []
        high_soc_median = median(high_soc_capacities) if high_soc_capacities else None
        high_soc_deviation = (
            abs(high_soc_median - published_capacity) / published_capacity * 100
            if high_soc_median is not None and published_capacity not in (None, 0)
            else None
        )
        implied_soc_zero_reserve_kwh = (
            self._implied_soc_zero_reserve_kwh(observations, float(estimate))
            if isinstance(observations, list) and estimate is not None
            else None
        )
        snapshots = model.get("daily_snapshots")
        recent_snapshots = [
            snapshot for snapshot in snapshots if isinstance(snapshot, dict)
        ][:30] if isinstance(snapshots, list) else []
        trend_change_kwh = None
        trend_stable = False
        snapshot_capacities = [
            float(snapshot["usable_capacity_kwh"])
            for snapshot in recent_snapshots
            if self._is_finite_number(snapshot.get("usable_capacity_kwh"))
        ]
        if len(recent_snapshots) >= 2:
            newest_capacity = recent_snapshots[0].get("usable_capacity_kwh")
            oldest_capacity = recent_snapshots[-1].get("usable_capacity_kwh")
            if self._is_finite_number(newest_capacity) and self._is_finite_number(
                oldest_capacity
            ):
                trend_change_kwh = round(
                    float(newest_capacity) - float(oldest_capacity), 3
                )
        if len(snapshot_capacities) >= 7:
            snapshot_center = float(median(snapshot_capacities))
            if snapshot_center > 0:
                stability_threshold = (
                    snapshot_center * _BATTERY_TREND_STABILITY_MAD_PCT / 100
                )
                trend_stable = (
                    self._median_absolute_deviation(
                        snapshot_capacities, snapshot_center
                    )
                    <= stability_threshold
                )
        newest_window = self._newest_accepted_window(windows)
        newest_age_hours: float | None = None
        if newest_window is not None:
            end_dt = self._parse_window_end_time(newest_window)
            if end_dt is not None:
                newest_age_hours = round(
                    (datetime.now(timezone.utc) - end_dt).total_seconds() / 3600, 2
                )
        detail = [
            {
                "start_soc": window.get("start_soc"),
                "end_soc": window.get("end_soc"),
                "start_energy": window.get("start_energy"),
                "end_energy": window.get("end_energy"),
                "delta_soc": window.get("delta_soc"),
                "delta_energy": window.get("delta_energy"),
                "capacity_kwh": window.get("capacity_kwh"),
                "start_time": window.get("start_time"),
                "end_time": window.get("end_time"),
                "direction": window.get("direction"),
                "source": window.get("source", "unknown"),
                "temperature_c": window.get("temperature_c"),
                "regression_slope_kwh_per_soc": window.get("regression_slope_kwh_per_soc"),
                "regression_intercept_kwh": window.get("regression_intercept_kwh"),
                "regression_r_squared": window.get("regression_r_squared"),
                "regression_rmse_kwh": window.get("regression_rmse_kwh"),
                "regression_sample_count": window.get("regression_sample_count"),
                "charge_energy_added_kwh": window.get("charge_energy_added_kwh"),
                "implied_charging_loss_pct": window.get("implied_charging_loss_pct"),
                "charge_type": window.get("charge_type"),
            }
            for window in windows
        ]
        return {
            "accepted_window_count": len(windows),
            "estimate_window_count": len(self._recent_accepted_windows(windows)),
            "accepted_windows": detail,
            "accepted_window_sources": accepted_source_counts,
            "recorder_window_in_progress": recorder_window_in_progress,
            "live_window_in_progress": live_window_in_progress,
            "soc_window_capacity_kwh": (
                displayed_slope
            ),
            "bms_energy_offset_kwh": (
                displayed_offset
            ),
            "bms_energy_at_100_percent_kwh": (
                round(bms_energy_at_100_percent, 3)
                if bms_energy_at_100_percent is not None
                else None
            ),
            "published_capacity_uses_bms_offset": intercept_stable,
            "accepted_capacity_min_kwh": round(min(capacities), 3),
            "accepted_capacity_max_kwh": round(max(capacities), 3),
            "high_soc_observation_count": len(high_soc_capacities),
            "high_soc_comparison_capacity_kwh": (
                round(high_soc_median, 3) if high_soc_median is not None else None
            ),
            "high_soc_deviation_percent": (
                round(high_soc_deviation, 2) if high_soc_deviation is not None else None
            ),
            "high_soc_discrepancy_warning": bool(
                high_soc_deviation is not None
                and high_soc_deviation > _BATTERY_HIGH_SOC_WARNING_DEVIATION_PCT
            ),
            "implied_soc_zero_reserve_kwh": (
                round(implied_soc_zero_reserve_kwh, 3)
                if implied_soc_zero_reserve_kwh is not None
                else None
            ),
            "regression_intercept_sample_count": len(intercepts),
            "regression_intercept_median_kwh": (
                round(intercept_median, 3) if intercept_median is not None else None
            ),
            "regression_intercept_mad_kwh": (
                round(intercept_mad, 3) if intercept_mad is not None else None
            ),
            "regression_intercept_stable": intercept_stable,
            "daily_snapshots_30d": recent_snapshots,
            "daily_snapshot_change_30d_kwh": trend_change_kwh,
            "daily_snapshot_trend_stable": trend_stable,
            "newest_window_age_hours": newest_age_hours,
            "median_absolute_deviation_kwh": (
                round(self._median_absolute_deviation(capacities, float(estimate)), 3)
                if estimate is not None
                else None
            ),
            "history_import_attempted_at": model.get("history_import_attempted_at"),
            "history_import_completed_at": model.get("history_import_completed_at"),
            "history_import_last_pair_count": model.get("history_import_last_pair_count"),
            "history_import_last_failure_at": model.get("history_import_last_failure_at"),
            "rejected_window_count": rejected_count,
            "rejected_window_sources": rejected_source_counts,
            "rejected_windows": [
                {
                    "capacity_kwh": window.get("capacity_kwh"),
                    "delta_soc": window.get("delta_soc"),
                    "end_time": window.get("end_time"),
                    "source": window.get("source", "unknown"),
                    "rejection_reason": window.get("rejection_reason"),
                    "regression_intercept_kwh": window.get("regression_intercept_kwh"),
                    "regression_r_squared": window.get("regression_r_squared"),
                    "charge_energy_added_kwh": window.get("charge_energy_added_kwh"),
                    "implied_charging_loss_pct": window.get("implied_charging_loss_pct"),
                    "charge_type": window.get("charge_type"),
                }
                for window in rejected_windows
            ],
        }

    def get_battery_soh_diagnostics(self, vin: str) -> dict[str, Any]:
        """Return the inputs used to compute Battery SOH."""
        metrics = self._battery_capacity_metrics(vin)
        reference = self._battery_reference_capacity(vin)
        return {
            "usable_capacity_kwh": metrics.get("estimated_usable_capacity"),
            "soc_window_capacity_kwh": metrics.get("soc_window_capacity_kwh"),
            "bms_energy_offset_kwh": metrics.get("bms_energy_offset_kwh"),
            "original_usable_capacity_kwh": reference if reference > 0 else None,
        }

    def get_battery_confidence_diagnostics(self, vin: str) -> dict[str, Any]:
        """Return the recent-session SOC coverage backing SOH Confidence."""
        model = self._battery_capacity_models.get(vin, {})
        windows = self._valid_accepted_windows(
            model, vin, self._battery_min_soc_span(vin)
        )
        recent_windows = self._recent_accepted_windows(windows)
        recent_span = round(
            min(100.0, sum(float(window["delta_soc"]) for window in recent_windows)),
            1,
        )
        historical_total_soc_span = round(
            sum(float(window["delta_soc"]) for window in windows), 1
        )
        return {
            "total_soc_span": recent_span,
            "window_count": len(recent_windows),
            "historical_total_soc_span": historical_total_soc_span,
        }

    def _migrate_battery_capacity_model(
        self, model: dict[str, Any]
    ) -> dict[str, Any]:
        """Migrate persisted battery-estimator state to the current schema."""
        if not isinstance(model, dict):
            return {}
        accepted: list[dict[str, Any]] = []
        existing_accepted = model.get("accepted_windows")
        if isinstance(existing_accepted, list):
            accepted = [window for window in existing_accepted if isinstance(window, dict)]
        elif isinstance(model.get("estimates"), list):
            legacy = model["estimates"]
            for estimate in legacy:
                if not isinstance(estimate, dict):
                    continue
                capacity = estimate.get("capacity_kwh")
                soc_span = estimate.get("soc_span")
                if not (
                    self._is_finite_number(capacity)
                    and self._is_finite_number(soc_span)
                ):
                    continue
                legacy_source = estimate.get("source")
                accepted.append(
                    {
                        "start_soc": estimate.get("start_soc_percent"),
                        "end_soc": estimate.get("end_soc_percent"),
                        "start_energy": estimate.get("start_energy_kwh"),
                        "end_energy": estimate.get("end_energy_kwh"),
                        "delta_soc": round(float(soc_span), 3),
                        "delta_energy": estimate.get("energy_delta_kwh"),
                        "capacity_kwh": round(float(capacity), 3),
                        "start_time": estimate.get("start_timestamp"),
                        "end_time": estimate.get("end_timestamp"),
                        "direction": None,
                        "source": (
                            "recorder" if legacy_source == "recorder" else "live"
                        ),
                        "temperature_c": None,
                        "rejected": False,
                        "rejection_reason": None,
                    }
                )
        migrated = {
            key: value
            for key, value in model.items()
            if key not in (
                "estimates",
                "anchor",
                "last_sample",
                "direction",
                "latest_live_capacity_observation",
                "is_charging",
            )
        }
        # A live window from before charge-state-bounded windowing existed
        # cannot be scored by either mechanism going forward; carry it over
        # as the starting point for the new live window instead of losing it.
        legacy_active = migrated.get("active_window")
        if isinstance(legacy_active, dict) and legacy_active.get("source") == "live":
            migrated["live_window"] = legacy_active
            migrated["active_window"] = None
            migrated["charging_state_mode"] = (
                "charging" if legacy_active.get("direction") == "charging" else "resting"
            )
        migrated["accepted_windows"] = accepted[-_BATTERY_CAPACITY_MAX_ESTIMATES:]
        rejected = migrated.get("rejected_windows")
        migrated["rejected_windows"] = (
            [window for window in rejected if isinstance(window, dict)][
                -_BATTERY_CAPACITY_MAX_REJECTED:
            ]
            if isinstance(rejected, list)
            else []
        )
        observations = migrated.get("high_soc_observations")
        migrated["high_soc_observations"] = (
            [item for item in observations if isinstance(item, dict)][
                -_BATTERY_HIGH_SOC_MAX_OBSERVATIONS:
            ]
            if isinstance(observations, list)
            else []
        )
        snapshots = migrated.get("daily_snapshots")
        migrated["daily_snapshots"] = (
            [item for item in snapshots if isinstance(item, dict)][
                -_BATTERY_SNAPSHOT_MAX_DAYS:
            ]
            if isinstance(snapshots, list)
            else []
        )
        migrated["model_version"] = _BATTERY_CAPACITY_MODEL_VERSION
        return migrated

    @staticmethod
    def _history_import_is_throttled(model: dict[str, Any], now: datetime) -> bool:
        """Return whether a Recorder history-import attempt should be skipped.

        Only a recent failure throttles retries; a successful run (with or
        without new pairs) never blocks the next restart's incremental
        catch-up, since that query is already bounded to whatever is new
        since the last completed import.
        """
        last_failure = model.get("history_import_last_failure_at")
        if not isinstance(last_failure, str):
            return False
        try:
            last_failure_at = datetime.fromisoformat(last_failure)
        except ValueError:
            return False
        if last_failure_at.tzinfo is None:
            return False
        return now - last_failure_at < _BATTERY_HISTORY_RETRY_INTERVAL

    async def async_import_battery_history(self) -> None:
        """Import Recorder history without overlapping a prior import."""
        if getattr(self, "_battery_history_import_in_progress", False):
            _LOGGER.debug("Skipping overlapping battery history import")
            return
        self._battery_history_import_in_progress = True
        try:
            await self._async_import_battery_history()
        finally:
            self._battery_history_import_in_progress = False

    async def _async_import_battery_history(self) -> None:
        """Seed capacity estimates from tightly paired Recorder history states."""
        if "recorder" not in self.hass.config.components:
            return

        from homeassistant.components.recorder import get_instance, history
        from homeassistant.helpers import entity_registry as er

        entity_registry = er.async_get(self.hass)
        end_time = datetime.now(timezone.utc)
        start_time = end_time - _BATTERY_HISTORY_LOOKBACK
        imported = False
        attempted = False
        for vehicle in self._vehicles:
            vin = vehicle["vin"]
            model = self._battery_capacity_models.get(vin, {})
            if self._history_import_is_throttled(model, end_time):
                continue

            soc_entity_id = entity_registry.async_get_entity_id(
                "sensor", DOMAIN, f"{vin}_battery_level"
            )
            energy_entity_id = entity_registry.async_get_entity_id(
                "sensor", DOMAIN, f"{vin}_energy_remaining"
            )
            if not soc_entity_id or not energy_entity_id:
                continue

            history_start_time = start_time
            last_import = model.get("history_import_completed_at")
            if isinstance(last_import, str):
                try:
                    last_import_at = datetime.fromisoformat(last_import)
                except ValueError:
                    last_import_at = None
                if last_import_at is not None and last_import_at.tzinfo is not None:
                    history_start_time = max(
                        start_time,
                        last_import_at.astimezone(timezone.utc),
                    )

            try:
                states = await get_instance(self.hass).async_add_executor_job(
                    partial(
                        history.get_significant_states,
                        hass=self.hass,
                        start_time=history_start_time,
                        end_time=end_time,
                        entity_ids=[soc_entity_id, energy_entity_id],
                        filters=None,
                        include_start_time_state=False,
                        significant_changes_only=False,
                        minimal_response=False,
                        no_attributes=True,
                    )
                )
                pairs = self._pair_battery_history_states(
                    states.get(soc_entity_id, []),
                    states.get(energy_entity_id, []),
                )
            except Exception:
                _LOGGER.warning(
                    "Unable to import battery history for %s",
                    vin,
                    exc_info=True,
                )
                failed_model = self._battery_capacity_models.setdefault(vin, {})
                failed_model["history_import_attempted_at"] = (
                    end_time.isoformat()
                )
                failed_model["history_import_last_failure_at"] = (
                    end_time.isoformat()
                )
                attempted = True
                continue

            attempted = True
            current_model = self._battery_capacity_models.setdefault(vin, {})
            for observed_at, soc_percent, energy_remaining_kwh in pairs:
                self.record_battery_capacity_sample(
                    vin,
                    soc_percent,
                    energy_remaining_kwh,
                    observed_at,
                    source="recorder",
                )
            imported_model = self._battery_capacity_models.setdefault(vin, {})
            imported_model["history_import_attempted_at"] = end_time.isoformat()
            imported_model["history_import_completed_at"] = end_time.isoformat()
            imported_model["history_import_last_pair_count"] = len(pairs)
            # Recorder has no explicit charge-stop state. Once the final pair
            # itself is six hours old, the observed silence is the same
            # boundary record_battery_capacity_sample already recognizes when
            # another pair eventually arrives.
            self._finalize_stale_recorder_window(vin, end_time)
            metrics = self._battery_capacity_metrics(vin)
            if not metrics:
                continue

            vehicle_data = self.data.get(vin, {})
            response = vehicle_data.get("response", {})
            charge_state = response.get("charge_state")
            if isinstance(charge_state, dict):
                charge_state.update(metrics)
                imported = True

        if imported:
            self.async_set_updated_data(dict(self.data))
        if attempted:
            self._telemetry_store.async_delay_save(
                self._telemetry_store_payload, 30
            )

    @staticmethod
    def _pair_battery_history_states(
        soc_states: list[Any], energy_states: list[Any]
    ) -> list[tuple[datetime, float, float]]:
        """Pair source states only when Recorder timestamps identify one update."""
        energy_index = 0
        pairs: list[tuple[datetime, float, float]] = []
        for soc_state in soc_states:
            if energy_index >= len(energy_states):
                break
            while energy_index + 1 < len(energy_states) and abs(
                energy_states[energy_index + 1].last_updated
                - soc_state.last_updated
            ) <= abs(
                energy_states[energy_index].last_updated
                - soc_state.last_updated
            ):
                energy_index += 1
            energy_state = energy_states[energy_index]
            if (
                abs(energy_state.last_updated - soc_state.last_updated)
                > _BATTERY_HISTORY_PAIR_TOLERANCE
            ):
                continue
            try:
                soc_percent = float(soc_state.state)
                energy_remaining_kwh = float(energy_state.state)
            except (TypeError, ValueError):
                continue
            if not (
                math.isfinite(soc_percent)
                and math.isfinite(energy_remaining_kwh)
            ):
                continue
            pairs.append(
                (
                    max(soc_state.last_updated, energy_state.last_updated),
                    soc_percent,
                    energy_remaining_kwh,
                )
            )
            energy_index += 1
        return pairs

    def set_telemetry_data(
        self,
        vin: str,
        response: dict[str, Any],
        received_fields: set[str] | None = None,
        processed_fields: set[str] | None = None,
        raw_signals: dict[str, Any] | None = None,
        vehicle_capture_at: datetime | None = None,
        fresh_brick_snapshot: bool = False,
    ) -> None:
        """Publish and persist state sourced exclusively from telemetry.

        fresh_brick_snapshot: this record carried a complete brick-voltage
        snapshot, so the balance score may follow it if the pack has rested.
        """
        if received_fields is not None and processed_fields is not None:
            self.record_telemetry_update(
                vin, received_fields, processed_fields, vehicle_capture_at
            )
        if raw_signals is not None:
            self._telemetry_raw_signals[vin] = dict(raw_signals)

        # Apply the score and door composites without deriving telemetry-owned
        # brick imbalance from independently received extrema.
        pack_rested = self._update_balance_rest(
            vin, response, vehicle_capture_at or datetime.now(timezone.utc)
        )
        processed_response = self._process_vehicle_response(
            response, score_balance=fresh_brick_snapshot and pack_rested
        )
        self._reconcile_command_states(vin, processed_response, processed_fields)

        updated_data = dict(self.data or self._empty_telemetry_data())
        updated_data[vin] = {"response": processed_response}
        self.async_set_updated_data(updated_data)
        self._record_daily_battery_snapshot(vin)
        self._telemetry_store.async_delay_save(
            self._telemetry_store_payload, 30
        )

    def _publish_command_state(
        self, vin: str, updates: dict[str, dict[str, Any]]
    ) -> None:
        """Publish deterministic state after a successful command."""
        updated_data = dict(self.data or self._empty_telemetry_data())
        vehicle_data = dict(updated_data.get(vin, {}))
        response = dict(vehicle_data.get("response", {}))
        for section_name, section_updates in updates.items():
            section = dict(response.get(section_name, {}))
            section.update(section_updates)
            response[section_name] = section
            for key, value in section_updates.items():
                if (section_name, key) in _COMMAND_STATE_SIGNALS:
                    self._pending_command_states[(vin, section_name, key)] = (
                        value,
                        datetime.now().astimezone()
                        + _COMMAND_STATE_CONFIRMATION_TIMEOUT,
                    )
        vehicle_data["response"] = response
        updated_data[vin] = vehicle_data
        self.async_set_updated_data(updated_data)

    def _reconcile_command_states(
        self,
        vin: str,
        response: dict[str, Any],
        processed_fields: set[str] | None,
    ) -> None:
        """Keep accepted command state until matching telemetry or timeout."""
        now = datetime.now().astimezone()
        for pending_key, (expected, expires_at) in list(
            self._pending_command_states.items()
        ):
            pending_vin, section_name, key = pending_key
            if now >= expires_at:
                self._pending_command_states.pop(pending_key, None)
                continue
            if pending_vin != vin or not processed_fields:
                continue
            signal_name = _COMMAND_STATE_SIGNALS[(section_name, key)]
            if signal_name not in processed_fields:
                continue
            section = response.get(section_name)
            if not isinstance(section, dict):
                continue
            if section.get(key) == expected:
                self._pending_command_states.pop(pending_key, None)
                audit = self._telemetry_metadata.setdefault(vin, {}).get("command_audit")
                if isinstance(audit, dict):
                    confirmed_at = datetime.now(timezone.utc)
                    audit["confirmation_time"] = confirmed_at
                    dispatched_at = audit.get("dispatch_time")
                    if isinstance(dispatched_at, datetime):
                        audit["confirmation_latency_seconds"] = round(
                            (confirmed_at - dispatched_at).total_seconds(), 3
                        )
            else:
                section[key] = expected

    def _complete_command_response(
        self,
        vin: str,
        command: str,
        body: dict[str, Any],
        response: Any,
    ) -> dict[str, Any]:
        """Validate a command response and publish its deterministic outcome."""
        validated_response = self._validate_command_response(response)
        audit = self._telemetry_metadata.setdefault(vin, {}).get("command_audit")
        if isinstance(audit, dict):
            audit["response_status"] = "accepted"
        updates = self._command_state_updates(command, body)
        if updates:
            self._publish_command_state(vin, updates)
        return validated_response

    def _command_state_updates(
        self, command: str, body: dict[str, Any]
    ) -> dict[str, dict[str, Any]]:
        """Return deterministic state changes for an accepted command."""
        fixed_updates: dict[str, dict[str, dict[str, Any]]] = {
            "lock": {"vehicle_state": {"locked": True}},
            "unlock": {"vehicle_state": {"locked": False}},
            "sentry_on": {"vehicle_state": {"sentry_mode": True}},
            "sentry_off": {"vehicle_state": {"sentry_mode": False}},
            "valet_mode_on": {"vehicle_state": {"valet_mode": True}},
            "valet_mode_off": {"vehicle_state": {"valet_mode": False}},
            "charge_port_open": {
                "charge_state": {"charge_port_door_open": True}
            },
            "charge_port_close": {
                "charge_state": {"charge_port_door_open": False}
            },
            "climate_on": {"climate_state": {"is_climate_on": True}},
            "climate_off": {"climate_state": {"is_climate_on": False}},
            "preconditioning_max": {
                "climate_state": {"defrost_mode": "Max"}
            },
            "preconditioning_max_off": {
                "climate_state": {"defrost_mode": "Off"}
            },
        }
        if command in fixed_updates:
            return fixed_updates[command]

        if command == "steering_heater" and isinstance(body.get("on"), bool):
            return {
                "climate_state": {"steering_wheel_heater": body["on"]}
            }
        if command == "set_temps" and isinstance(
            temperature := body.get("driver_temp"), (int, float)
        ) and not isinstance(temperature, bool):
            passenger_temperature = body.get("passenger_temp", temperature)
            if isinstance(passenger_temperature, bool) or not isinstance(
                passenger_temperature, (int, float)
            ):
                return {}
            return {
                "climate_state": {
                    "driver_temp_setting": temperature,
                    "passenger_temp_setting": passenger_temperature,
                }
            }
        if command == "set_charge_limit" and isinstance(
            percent := body.get("percent"), (int, float)
        ) and not isinstance(percent, bool):
            return {"charge_state": {"charge_limit_soc": int(percent)}}
        if command == "set_charge_current" and isinstance(
            amps := body.get("charging_amps"), (int, float)
        ) and not isinstance(amps, bool):
            return {"charge_state": {"charge_current_request": int(amps)}}
        if command == "seat_heater":
            seat_keys = (
                "seat_heater_left",
                "seat_heater_right",
                "seat_heater_rear_left",
                "seat_heater_rear_right",
            )
            seat_position = body.get("seat_position")
            level = body.get("level")
            if (
                isinstance(seat_position, int)
                and not isinstance(seat_position, bool)
                and 0 <= seat_position < len(seat_keys)
                and isinstance(level, int)
                and not isinstance(level, bool)
            ):
                return {"climate_state": {seat_keys[seat_position]: level}}
        if command in {"window_vent", "window_close"}:
            position = 1 if command == "window_vent" else 0
            return {
                "vehicle_state": {
                    key: position
                    for key in ("fd_window", "fp_window", "rd_window", "rp_window")
                }
            }
        if command == "trunk_front":
            return {"vehicle_state": {"ft": "Open"}}
        return {}

    def _update_balance_rest(
        self, vin: str, response: dict[str, Any], now: datetime
    ) -> bool:
        """Track how long the pack has rested; True once it is long enough."""
        charge_state = response.get("charge_state") or {}
        shift_state = (response.get("drive_state") or {}).get("shift_state")
        pack_current = charge_state.get("pack_current")
        resting = (
            shift_state in (None, "P")
            and charge_state.get("charging_state") not in ("Charging", "Starting")
            and self._is_finite_number(pack_current)
            and abs(pack_current) < _BALANCE_REST_MAX_CURRENT_A
        )
        if not resting:
            self._balance_rest_since.pop(vin, None)
            return False
        rest_since = self._balance_rest_since.setdefault(vin, now)
        return now - rest_since >= _BALANCE_REST_MIN_DURATION

    def _process_vehicle_response(
        self, response: dict[str, Any], score_balance: bool = False
    ) -> dict[str, Any]:
        """Process vehicle response to compute derived fields."""
        # Create a copy to avoid modifying the original
        processed = dict(response)

        self._apply_charging_composites(
            processed, {}, set(), set(), score_balance=score_balance
        )

        # Apply door state expansion for Fleet API responses
        # Fleet API may return composite DoorState that needs expansion
        self._apply_door_state(processed, {}, set())
        
        return processed

    def _apply_charging_composites(
        self,
        response: dict[str, Any],
        last_signals: dict[str, Any],
        received_fields: set[str],
        processed_fields: set[str],
        score_balance: bool = False,
    ) -> None:
        """Update the score from a rested brick imbalance and the current SOC.

        Without score_balance the previous score is kept unchanged.
        """
        del last_signals, received_fields, processed_fields
        if not score_balance:
            return
        charge_state = response.setdefault("charge_state", {})
        imbalance = charge_state.get("brick_voltage_imbalance")
        soc = charge_state.get("battery_level")
        if not self._is_valid_soc(soc):
            soc = charge_state.get("usable_battery_level")
        if (
            not self._is_finite_number(imbalance)
            or imbalance < 0
            or not self._is_valid_soc(soc)
        ):
            return
        # Whole millivolts: 20.0000003 mV must score as 20 mV.
        imbalance = round(imbalance)

        if soc >= 90:
            if imbalance <= 10:
                score = 100
            elif imbalance <= 20:
                score = 85
            elif imbalance <= 30:
                score = 70
            else:
                score = 55
        elif soc >= 50:
            if imbalance <= 20:
                score = 100
            elif imbalance <= 30:
                score = 85
            elif imbalance <= 50:
                score = 70
            else:
                score = 55
        else:
            if imbalance <= 40:
                score = 100
            elif imbalance <= 80:
                score = 85
            elif imbalance <= 120:
                score = 70
            else:
                score = 55
        charge_state["battery_balance_score"] = score

    @staticmethod
    def _is_finite_number(value: Any) -> bool:
        """Return whether a value is a finite non-boolean number."""
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        )

    @classmethod
    def _is_valid_soc(cls, value: Any) -> bool:
        """Return whether a value is a valid state of charge percentage."""
        return cls._is_finite_number(value) and 0 <= value <= 100

    def _apply_door_state(
        self,
        response: dict[str, Any],
        signals: dict[str, Any],
        processed_fields: set[str],
    ) -> None:
        """Expand the composite DoorState signal into Fleet API door fields."""
        # Handle telemetry format: signals = {"DoorState": {"DriverFront": 1, ...}}
        doors = signals.get("DoorState")
        if isinstance(doors, dict):
            door_mapping = {
                "DriverFront": "df",
                "DriverRear": "dr",
                "PassengerFront": "pf",
                "PassengerRear": "pr",
                "TrunkFront": "ft",
                "TrunkRear": "rt",
            }
            vehicle_state = response.setdefault("vehicle_state", {})
            for telemetry_key, state_key in door_mapping.items():
                if telemetry_key in doors:
                    # Convert 0/1 to "Closed"/"Open" for ENUM sensors
                    vehicle_state[state_key] = "Open" if self._is_truthy(doors[telemetry_key]) else "Closed"
            processed_fields.add("DoorState")
            return
        
        # Handle Fleet API format: response already has individual door states (df, dr, pf, pr, ft, rt)
        # Just ensure they're converted to "Open"/"Closed" strings for ENUM sensors
        vehicle_state = response.get("vehicle_state", {})
        door_keys = ["df", "dr", "pf", "pr", "ft", "rt"]
        for key in door_keys:
            if key in vehicle_state:
                vehicle_state[key] = "Open" if self._is_truthy(vehicle_state[key]) else "Closed"

    @staticmethod
    def _is_truthy(value: Any) -> bool:
        """Normalize telemetry booleans and state enums."""
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        text = str(value)
        marker = text.rfind("State")
        tail = text[marker + len("State"):] if marker >= 0 else text
        return tail.strip().lower() in {
            "true",
            "1",
            "on",
            "open",
            "enabled",
            "armed",
        }

    async def _async_update_data(self) -> dict[str, Any]:
        """Return cached telemetry state without polling Tesla vehicle data."""
        return self.data or self._empty_telemetry_data()

    async def _ensure_valid_token(self) -> None:
        """Ensure we have a valid access token."""
        import time

        if self._access_token and time.time() < self._token_expires_at - 60:
            return

        # Token expired or not set, refresh from config entry
        tokens = self.entry.data.get("tokens", {})
        refresh_token = tokens.get("refresh_token")
        if not refresh_token:
            raise UpdateFailed("No refresh token available")

        # Refresh token
        await self._refresh_access_token(refresh_token)

    async def _refresh_access_token(self, refresh_token: str) -> None:
        """Refresh the access token."""
        import time

        client_id = self.entry.data.get("client_id")
        client_secret = self.entry.data.get("client_secret")

        if not client_id or not client_secret:
            raise UpdateFailed("Missing OAuth credentials")

        session = async_get_clientsession(self.hass)
        data = {
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        }

        async with session.post(
            "https://auth.tesla.com/oauth2/v3/token",
            data=data,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise UpdateFailed(f"Token refresh failed: {resp.status} - {text}")

            token_data = await resp.json()

        self._access_token = token_data["access_token"]
        expires_in = token_data.get("expires_in", 28800)
        self._token_expires_at = time.time() + expires_in

        # Update stored tokens
        tokens = self.entry.data.get("tokens", {})
        new_tokens = {
            **tokens,
            "access_token": token_data["access_token"],
            "refresh_token": token_data.get("refresh_token", refresh_token),
            "expires_at": int(self._token_expires_at),
        }

        # Update config entry
        new_data = {**self.entry.data, "tokens": new_tokens}
        self.hass.config_entries.async_update_entry(self.entry, data=new_data)

        _LOGGER.debug("Refreshed access token")

    async def _get_ssl_context(self) -> aiohttp.ClientSSLContext:
        """Get SSL context for proxy communication."""
        ca_path = self.proxy_manager.cert_path
        if not ca_path or not ca_path.exists():
            # Fallback: disable verification (not recommended for production)
            return False

        def _create_ssl_context() -> ssl.SSLContext:
            import ssl
            ssl_context = ssl.create_default_context()
            ssl_context.load_verify_locations(str(ca_path))
            return ssl_context

        return await self.hass.async_add_executor_job(_create_ssl_context)

    async def async_send_command(
        self,
        vin: str,
        command: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send a command to the vehicle."""
        self._telemetry_metadata.setdefault(vin, {})["command_audit"] = {
            "command": command,
            "dispatch_time": datetime.now(timezone.utc),
            "response_status": "in_progress",
        }
        self._acquire_command_slot(vin)
        try:
            lock = self._command_locks.setdefault(vin, asyncio.Lock())
            async with lock:
                return await self._async_send_command(vin, command, body)
        except Exception as err:
            audit = self._telemetry_metadata.setdefault(vin, {}).get("command_audit")
            if isinstance(audit, dict):
                audit["response_status"] = "failed"
                audit["failure_category"] = type(err).__name__
            raise
        finally:
            self._release_command_slot(vin)

    async def _async_send_command(
        self,
        vin: str,
        command: str,
        body: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Execute one command for a vehicle that telemetry reports as awake."""
        if not self.proxy_manager.is_running:
            raise RuntimeError("Proxy not running")

        if command == "wake_up":
            raise RuntimeError("Use async_wake_up to wake a vehicle")

        if not self.is_vehicle_awake(vin):
            raise RuntimeError(
                f"Vehicle {vin} is asleep. Wake it and wait for it to become available "
                "before sending commands."
            )

        await self._ensure_valid_token()

        session = async_get_clientsession(self.hass)
        ssl_context = await self._get_ssl_context()

        cmd = COMMANDS.get(command, command)
        url = f"https://{PROXY_HOST}:{PROXY_PORT}{API_COMMAND.format(vin=vin, command=cmd)}"
        headers = {"Authorization": f"Bearer {self._access_token}", "Content-Type": "application/json"}

        # Use predefined body or provided body
        if body is None:
            body = dict(COMMAND_BODIES.get(command, {}))

        if command in {"window_vent", "window_close"}:
            drive_state = self.data.get(vin, {}).get("response", {}).get(
                "drive_state", {}
            )
            latitude = drive_state.get("latitude")
            longitude = drive_state.get("longitude")
            if not isinstance(latitude, (int, float)) or not isinstance(
                longitude, (int, float)
            ):
                raise RuntimeError(
                    "Window control requires a current vehicle location from telemetry"
                )
            body = {**body, "lat": latitude, "lon": longitude}

        async with session.post(url, headers=headers, json=body, ssl=ssl_context, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            if resp.status == 401:
                self._token_expires_at = 0
                await self._ensure_valid_token()
                headers["Authorization"] = f"Bearer {self._access_token}"
                async with session.post(url, headers=headers, json=body, ssl=ssl_context, timeout=aiohttp.ClientTimeout(total=30)) as retry_resp:
                    if retry_resp.status != 200:
                        text = await retry_resp.text()
                        raise RuntimeError(f"Command failed: {retry_resp.status} - {text}")
                    return self._complete_command_response(
                        vin, command, body, await retry_resp.json()
                    )

            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"Command failed: {resp.status} - {text}")

            return self._complete_command_response(
                vin, command, body, await resp.json()
            )

    async def async_wake_up(self, vin: str) -> dict[str, Any]:
        """Wake a vehicle and wait until API or telemetry confirms readiness."""
        if self.is_vehicle_awake(vin):
            _LOGGER.debug("Skipping wake-up for already awake vehicle %s", vin)
            return {"response": {"state": "online"}}

        self._acquire_command_slot(vin)
        try:
            telemetry_generation, telemetry_event = self._prepare_telemetry_wait(vin)
            try:
                self._set_vehicle_waking(vin, True)
                self._require_telemetry_receiver()
                response = await self._async_wake_up(vin)
                if self._wake_response_is_online(response):
                    self.set_connectivity_status(vin, "CONNECTED")
                    return response
                try:
                    await self._async_wait_for_telemetry_after(
                        vin, telemetry_generation, telemetry_event
                    )
                except (TimeoutError, asyncio.TimeoutError) as err:
                    # asyncio.TimeoutError is its own class before Python 3.11
                    raise HomeAssistantError(
                        f"Vehicle {vin} did not become ready within "
                        f"{WAKE_TELEMETRY_TIMEOUT_SECONDS} seconds after wake-up"
                    ) from err
                return response
            finally:
                self._set_vehicle_waking(vin, False)
        finally:
            self._release_command_slot(vin)

    async def _async_wake_up(self, vin: str) -> dict[str, Any]:
        """Request that the vehicle wake through the Fleet API."""
        if not self.proxy_manager.is_running:
            raise RuntimeError("Proxy not running")

        await self._ensure_valid_token()

        session = async_get_clientsession(self.hass)
        ssl_context = await self._get_ssl_context()

        url = f"https://{PROXY_HOST}:{PROXY_PORT}{API_WAKE_UP.format(vin=vin)}"
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
        }

        async with session.post(
            url,
            headers=headers,
            json={},
            ssl=ssl_context,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            if resp.status != 200:
                text = await resp.text()
                raise RuntimeError(f"Wake up failed: {resp.status} - {text}")

            return await resp.json()

    async def async_configure_fleet_telemetry(self, vin: str) -> dict[str, Any]:
        """Register a Fleet Telemetry destination through the command proxy."""
        if not self.proxy_manager.is_running:
            self._record_telemetry_registration_result(vin, "failed")
            raise RuntimeError("Proxy not running")

        hostname = self.entry.options.get(CONF_TELEMETRY_HOSTNAME, "").strip()
        port = self.entry.options.get(CONF_TELEMETRY_PORT)
        ca_path = self.proxy_manager.telemetry_ca_path
        if not hostname or not port or not ca_path or not ca_path.is_file():
            self._record_telemetry_registration_result(vin, "failed")
            raise RuntimeError(
                "Configure a telemetry hostname and restart the integration first"
            )

        try:
            await self._ensure_valid_token()
            telemetry_ca = await self.hass.async_add_executor_job(ca_path.read_text)
            ssl_context = await self._get_ssl_context()
        except Exception:
            self._record_telemetry_registration_result(vin, "failed")
            raise

        session = async_get_clientsession(self.hass)
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
        }
        body = {
            "vins": [vin],
            "config": {
                "hostname": hostname,
                "port": int(port),
                "ca": telemetry_ca,
                "fields": _FLEET_TELEMETRY_FIELDS,
            },
        }
        url = f"https://{PROXY_HOST}:{PROXY_PORT}{API_FLEET_TELEMETRY_CONFIG}"
        try:
            async with session.post(
                url,
                headers=headers,
                json=body,
                ssl=ssl_context,
                timeout=aiohttp.ClientTimeout(total=30),
            ) as response:
                if response.status != 200:
                    text = await response.text()
                    raise RuntimeError(
                        "Fleet Telemetry configuration failed: "
                        f"{response.status} - {text}"
                    )
                result = await response.json()
        except Exception:
            self._record_telemetry_registration_result(vin, "failed")
            raise

        self._record_telemetry_registration_result(vin, "registered")
        pending_vins = self.entry.options.get(
            CONF_TELEMETRY_REGISTRATION_REQUIRED_VINS, []
        )
        if isinstance(pending_vins, list) and vin in pending_vins:
            options = dict(self.entry.options)
            options[CONF_TELEMETRY_REGISTRATION_REQUIRED_VINS] = [
                pending_vin for pending_vin in pending_vins if pending_vin != vin
            ]
            self.hass.config_entries.async_update_entry(self.entry, options=options)
        return result

    def _record_telemetry_registration_result(self, vin: str, status: str) -> None:
        """Persist a non-sensitive Fleet Telemetry registration outcome."""
        metadata = self._telemetry_metadata.setdefault(vin, {})
        metadata["registration_status"] = status
        metadata["last_registration"] = datetime.now(timezone.utc)
        self._telemetry_store.async_delay_save(self._telemetry_store_payload, 30)
        self.async_update_listeners()

    def get_vehicle_config(self, vin: str) -> dict[str, Any] | None:
        """Get vehicle configuration."""
        for vehicle in self._vehicles:
            if vehicle["vin"] == vin:
                return vehicle
        return None

    async def async_fetch_initial_vehicle_data(self, vin: str) -> dict[str, Any] | None:
        """Fetch initial vehicle data from Fleet API via proxy."""
        if not self.proxy_manager.is_running:
            _LOGGER.warning("Proxy not running, cannot fetch initial vehicle data for %s", vin)
            return None

        try:
            await self._ensure_valid_token()
        except Exception as err:
            _LOGGER.error("Failed to ensure valid token for %s: %s", vin, err)
            return None

        session = async_get_clientsession(self.hass)
        ssl_context = await self._get_ssl_context()

        url = f"https://{PROXY_HOST}:{PROXY_PORT}/api/1/vehicles/{vin}/vehicle_data"
        headers = {"Authorization": f"Bearer {self._access_token}", "Content-Type": "application/json"}

        try:
            async with session.get(url, headers=headers, ssl=ssl_context, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 401:
                    self._token_expires_at = 0
                    await self._ensure_valid_token()
                    headers["Authorization"] = f"Bearer {self._access_token}"
                    async with session.get(url, headers=headers, ssl=ssl_context, timeout=aiohttp.ClientTimeout(total=30)) as retry_resp:
                        if retry_resp.status != 200:
                            text = await retry_resp.text()
                            _LOGGER.error("Failed to fetch vehicle data for %s: %s - %s", vin, retry_resp.status, text)
                            return None
                        return await retry_resp.json()

                if resp.status == 408:
                    _LOGGER.debug(
                        "Vehicle %s is offline or asleep; skipping Fleet API poll", vin
                    )
                    return None

                if resp.status != 200:
                    text = await resp.text()
                    _LOGGER.error("Failed to fetch vehicle data for %s: %s - %s", vin, resp.status, text)
                    return None

                return await resp.json()
        except Exception as err:
            _LOGGER.error("Error fetching initial vehicle data for %s: %s", vin, err)
            return None
