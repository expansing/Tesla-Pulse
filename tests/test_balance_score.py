"""Battery balance score: whole millivolts, and only from a pack that has rested.

Under load the brick spread grows from connection resistance, not from the
cells, so a reading taken while driving, charging or drawing current must not
move the score. The score only follows a brick snapshot taken after the car
has been parked, not charging and below 5 A for at least 10 minutes.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from custom_components.tesla_vehicle_command.coordinator import (
    TeslaVehicleCommandCoordinator,
)
from custom_components.tesla_vehicle_command.telemetry_consumer import TelemetryConsumer

VIN = "test-vin"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture
def coordinator() -> TeslaVehicleCommandCoordinator:
    """A real coordinator for one car, with saving to disk switched off."""
    entry = SimpleNamespace(
        entry_id="entry1", data={"vehicles": [{"vin": VIN}], "tokens": {}}, options={}
    )
    timer = SimpleNamespace(cancel=lambda: None)
    hass = SimpleNamespace(loop=SimpleNamespace(call_later=lambda *args: timer))
    instance = TeslaVehicleCommandCoordinator(
        hass, entry, SimpleNamespace(is_running=True, telemetry_ca_path=None)
    )
    instance._telemetry_store = SimpleNamespace(async_delay_save=lambda *args: None)
    instance.data = {}
    return instance


class Car:
    """Feed telemetry records through the real consumer and coordinator."""

    def __init__(self, coordinator: TeslaVehicleCommandCoordinator) -> None:
        self.coordinator = coordinator
        self.consumer = TelemetryConsumer(SimpleNamespace(), coordinator)
        self.now = START

    def send(self, minutes: float = 0, **signals: object) -> None:
        self.now += timedelta(minutes=minutes)
        data = []
        for key, value in signals.items():
            kind = "stringValue" if isinstance(value, str) else "doubleValue"
            data.append({"key": key, "value": {kind: value}})
        asyncio.run(
            self.consumer._update_coordinator_data(
                VIN, "V", {"data": data, "createdAt": self.now.isoformat()}
            )
        )

    def bricks(self, minutes: float, spread_mv: float, **signals: object) -> None:
        """Send one complete brick snapshot (max, min and both indexes)."""
        self.send(
            minutes,
            BrickVoltageMax=3.9 + spread_mv / 1000,
            BrickVoltageMin=3.9,
            NumBrickVoltageMax=24,
            NumBrickVoltageMin=69,
            **signals,
        )

    @property
    def charge_state(self) -> dict:
        return self.coordinator.data[VIN]["response"]["charge_state"]

    @property
    def score(self) -> object:
        return self.charge_state.get("battery_balance_score")


def parked(car: Car, soc: float = 67) -> None:
    """Park the car with almost no current, at time START."""
    car.send(
        0,
        Soc=soc,
        Gear="ShiftStateP",
        DetailedChargeState="DetailedChargeStateDisconnected",
        PackCurrent=0.5,
    )


def test_rested_snapshot_sets_the_score(coordinator) -> None:
    car = Car(coordinator)
    parked(car)
    car.bricks(15, 25)
    assert car.score == 85


def test_float_noise_is_rounded_to_whole_millivolts(coordinator) -> None:
    """20.0000003 mV is 20 mV, which scores 100 at mid SOC, not 85."""
    car = Car(coordinator)
    parked(car)
    car.bricks(15, 20.0000003)
    assert car.charge_state["brick_voltage_imbalance"] > 20
    assert car.score == 100


def test_snapshot_while_driving_leaves_the_score(coordinator) -> None:
    car = Car(coordinator)
    parked(car)
    car.bricks(15, 4)
    assert car.score == 100
    car.send(1, Gear="ShiftStateD", PackCurrent=-160)
    car.bricks(5, 58)
    assert car.charge_state["brick_voltage_imbalance"] == pytest.approx(58)
    assert car.score == 100


def test_snapshot_soon_after_parking_leaves_the_score(coordinator) -> None:
    car = Car(coordinator)
    parked(car)
    car.bricks(15, 4)
    car.send(1, Gear="ShiftStateD", PackCurrent=-80)
    car.send(10, Gear="ShiftStateP", PackCurrent=0.3)
    car.bricks(5, 40)
    assert car.score == 100
    car.bricks(6, 40)
    assert car.score == 70


def test_old_driving_snapshot_is_not_scored_after_rest(coordinator) -> None:
    """Resting long enough is not enough: the snapshot itself must be rested."""
    car = Car(coordinator)
    parked(car)
    car.bricks(15, 4)
    car.send(1, Gear="ShiftStateD", PackCurrent=-150)
    car.bricks(1, 60)
    car.send(1, Gear="ShiftStateP", PackCurrent=0.2)
    car.send(30, Soc=66)
    assert car.score == 100


def test_current_draw_while_parked_restarts_the_rest(coordinator) -> None:
    car = Car(coordinator)
    parked(car)
    car.send(15, PackCurrent=12)
    car.send(1, PackCurrent=0.4)
    car.bricks(5, 25)
    assert car.score is None
    car.bricks(6, 25)
    assert car.score == 85


def test_charging_snapshot_leaves_the_score(coordinator) -> None:
    car = Car(coordinator)
    parked(car)
    car.send(1, DetailedChargeState="DetailedChargeStateCharging", PackCurrent=3)
    car.bricks(30, 25)
    assert car.score is None


def test_first_reading_after_sleep_counts_as_rested(coordinator) -> None:
    """A car that slept parked for hours wakes up with a rested pack."""
    car = Car(coordinator)
    parked(car)
    car.bricks(8 * 60, 14)
    assert car.score == 100


def test_unknown_current_is_not_rest(coordinator) -> None:
    car = Car(coordinator)
    car.send(0, Soc=67, Gear="ShiftStateP")
    car.bricks(30, 25)
    assert car.score is None
