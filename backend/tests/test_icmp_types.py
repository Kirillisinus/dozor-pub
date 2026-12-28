from datetime import UTC, datetime, timedelta, timezone
from ipaddress import IPv4Address

import pytest
from pydantic import ValidationError

from dozor.icmp_types import IcmpConfig, IcmpProbe
from dozor.seed import DEFAULT_SETTINGS

DEFAULTS = {
    key: value
    for key, value, _ in DEFAULT_SETTINGS
    if key in {"poll_interval_s", "icmp_timeout_s", "retry_count", "recovery_count", "loss_window"}
}


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"poll_interval_s": 1, "icmp_timeout_s": 0.5, "retry_count": 0},
        {"poll_interval_s": 7.5, "icmp_timeout_s": 0.5, "retry_count": 0},
        {"poll_interval_s": 4, "icmp_timeout_s": 1, "retry_count": 3},
        {"recovery_count": "1", "loss_window": "1"},
    ],
)
def test_valid_config(values):
    defaults = {
        "poll_interval_s": 3,
        "icmp_timeout_s": 1,
        "retry_count": 4,
        "recovery_count": 2,
        "loss_window": 20,
    }
    config = IcmpConfig.model_validate(DEFAULTS | values)
    assert config.model_dump() == defaults | {key: float(value) for key, value in values.items()}


@pytest.mark.parametrize(
    "values",
    [
        {"poll_interval_s": 0.9},
        {"poll_interval_s": 7.6, "icmp_timeout_s": 0.5, "retry_count": 0},
        {"icmp_timeout_s": 0.49},
        {"icmp_timeout_s": 1.01, "retry_count": 0},
        {"retry_count": -1},
        {"retry_count": 5, "icmp_timeout_s": 0.5},
        {"retry_count": 1.5},
        {"recovery_count": 0},
        {"loss_window": 0},
        {"recovery_count": True},
        {"icmp_timeout_s": float("nan")},
        {"poll_interval_s": float("inf")},
        {"poll_interval_s": 4, "retry_count": 4},
    ],
)
def test_invalid_config(values):
    with pytest.raises(ValidationError):
        IcmpConfig.model_validate(DEFAULTS | values)


def test_config_requires_all_settings():
    with pytest.raises(ValidationError, match="loss_window"):
        IcmpConfig.model_validate(
            {key: value for key, value in DEFAULTS.items() if key != "loss_window"}
        )


@pytest.mark.parametrize("rtt_ms", [None, 0.0, 12.5])
def test_probe_keeps_target_and_normalizes_timestamp(rtt_ms):
    at = datetime(2026, 12, 4, 12, tzinfo=timezone(timedelta(hours=3)))
    probe = IcmpProbe(node_id=7, ip_address="10.10.0.7", finished_at=at, rtt_ms=rtt_ms)
    assert probe.ip_address == IPv4Address("10.10.0.7")
    assert probe.finished_at == datetime(2026, 12, 4, 9, tzinfo=UTC)
    assert probe.finished_at.tzinfo is UTC
    assert probe.rtt_ms == rtt_ms


@pytest.mark.parametrize("rtt_ms", [-0.1, float("nan"), float("inf")])
def test_invalid_rtt(rtt_ms):
    with pytest.raises(ValidationError):
        IcmpProbe(node_id=7, ip_address="10.10.0.7", finished_at=datetime.now(UTC), rtt_ms=rtt_ms)
