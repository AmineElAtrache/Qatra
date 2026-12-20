import pytest
from pydantic import ValidationError
import math

from app.core.config import Settings


def test_prithvi_is_disabled_by_default_and_operational_defaults_are_configured():
    config = Settings(_env_file=None)
    assert config.prithvi_enabled is False
    assert config.prithvi_base_url == "http://prithvi:8090"
    assert config.prithvi_connect_timeout_seconds == 3
    assert config.prithvi_read_timeout_seconds == 15
    assert config.prithvi_write_timeout_seconds == 10
    assert config.prithvi_pool_timeout_seconds == 3
    assert config.prithvi_artifact_read_timeout_seconds == 30
    assert config.prithvi_max_report_bytes == 33_554_432
    assert config.prithvi_max_artifact_bytes == 67_108_864


@pytest.mark.parametrize("url", [
    "ftp://prithvi:8090", "http:///missing-host", "http://user:secret@prithvi:8090",
    "http://prithvi:8090/path", "http://prithvi:8090/?token=x",
    "http://prithvi:8090/#fragment", "http://bad host:8090", "http://prithvi:99999",
    "http://prithvi:8090?", "http://prithvi:8090#",
])
def test_invalid_prithvi_urls_are_rejected(url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, prithvi_base_url=url)


def test_valid_prithvi_url_is_normalized():
    config = Settings(_env_file=None, prithvi_base_url="https://prithvi.example:9443/")
    assert config.prithvi_base_url == "https://prithvi.example:9443"


@pytest.mark.parametrize("field,value", [
    ("prithvi_connect_timeout_seconds", 0), ("prithvi_connect_timeout_seconds", -1),
    ("prithvi_read_timeout_seconds", 0), ("prithvi_read_timeout_seconds", -1),
    ("prithvi_write_timeout_seconds", 0), ("prithvi_write_timeout_seconds", -2),
    ("prithvi_pool_timeout_seconds", 0), ("prithvi_pool_timeout_seconds", -2),
    ("prithvi_artifact_read_timeout_seconds", 0), ("prithvi_artifact_read_timeout_seconds", -1),
    ("prithvi_connect_timeout_seconds", math.nan), ("prithvi_connect_timeout_seconds", math.inf),
    ("prithvi_read_timeout_seconds", -math.inf), ("prithvi_write_timeout_seconds", math.inf),
    ("prithvi_pool_timeout_seconds", 61), ("prithvi_connect_timeout_seconds", 60.01),
    ("prithvi_read_timeout_seconds", 120.01), ("prithvi_write_timeout_seconds", 121),
    ("prithvi_artifact_read_timeout_seconds", 300.01),
    ("prithvi_max_report_bytes", 0), ("prithvi_max_report_bytes", 33_554_433),
    ("prithvi_max_artifact_bytes", -1), ("prithvi_max_artifact_bytes", 134_217_729),
    ("prithvi_max_artifact_bytes", 1.5), ("prithvi_max_artifact_bytes", 1.0),
    ("prithvi_max_report_bytes", True),
])
def test_invalid_prithvi_limits_are_rejected(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


@pytest.mark.parametrize("field", [
    "prithvi_connect_timeout_seconds", "prithvi_read_timeout_seconds",
    "prithvi_write_timeout_seconds", "prithvi_pool_timeout_seconds",
    "prithvi_artifact_read_timeout_seconds",
])
@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_every_timeout_rejects_all_nonfinite_values(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_timeout_and_byte_limit_upper_boundaries_are_valid():
    config = Settings(
        _env_file=None,
        prithvi_connect_timeout_seconds=60,
        prithvi_read_timeout_seconds=120,
        prithvi_write_timeout_seconds=120,
        prithvi_pool_timeout_seconds=60,
        prithvi_artifact_read_timeout_seconds=300,
        prithvi_max_report_bytes=33_554_432,
        prithvi_max_artifact_bytes=134_217_728,
    )
    assert config.prithvi_artifact_read_timeout_seconds == 300
    assert config.prithvi_max_artifact_bytes == 134_217_728


def test_positive_integer_byte_minimum_is_valid():
    config = Settings(_env_file=None, prithvi_max_report_bytes=1, prithvi_max_artifact_bytes=1)
    assert config.prithvi_max_report_bytes == 1
    assert config.prithvi_max_artifact_bytes == 1
