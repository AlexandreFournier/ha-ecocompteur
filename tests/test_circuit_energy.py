"""Tests for circuit energy readings from the Ecocompteur hourly log."""

# ruff: noqa: PT009, PT027, SLF001

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

API_PATH = (
    Path(__file__).resolve().parents[1] / "custom_components" / "ecocompteur" / "api.py"
)


def load_api() -> types.ModuleType:
    """Load the API with lightweight Home Assistant stubs."""
    spec = importlib.util.spec_from_file_location("ecocompteur_test_api", API_PATH)
    if spec is None or spec.loader is None:
        msg = "Unable to load Ecocompteur API"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object
    httpx_client = types.ModuleType("homeassistant.helpers.httpx_client")
    httpx_client.get_async_client = lambda _: None
    modules = {
        "homeassistant": types.ModuleType("homeassistant"),
        "homeassistant.core": core,
        "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.httpx_client": httpx_client,
    }
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


api = load_api()
ROW1 = "1;2;26;0;2;0;0;10;0;20;0;30;0;40;0;50;0"
ROW2 = "1;2;26;1;2;0;0;11.1;0;21.2;0;31.3;0;41.4;0;51.5;0"


class CircuitLogTests(unittest.TestCase):
    """Test parsing of the latest complete device log row."""

    def test_latest_row(self) -> None:
        """Use energy columns from the final row, including a zero reading."""
        self.assertEqual(
            api._parse_circuit_log(f"{ROW1}\n{ROW2}\n\n"),
            {
                "circuit1": 11.1,
                "circuit2": 21.2,
                "circuit3": 31.3,
                "circuit4": 41.4,
                "circuit5": 51.5,
            },
        )
        self.assertEqual(
            api._parse_circuit_log(ROW1.replace(";10;", ";0;"))["circuit1"], 0
        )

    def test_incomplete_or_invalid_log(self) -> None:
        """Reject missing, truncated, non-finite, negative and non-numeric data."""
        for text in (
            "",
            "1;2",
            f"{ROW1}\n1;2",
            ROW1.replace(";10;", ";nan;"),
            ROW1.replace(";10;", ";-1;"),
            ROW1.replace(";10;", ";x;"),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                api._parse_circuit_log(text)


class CircuitFetchTests(unittest.IsolatedAsyncioTestCase):
    """Test caching and independent failure of log retrieval."""

    async def test_success_cache_and_refresh(self) -> None:
        """Read the log once per cache period, then refresh it."""
        client = api.Ecocompteur(None, "device")
        client._fetch = AsyncMock(return_value=httpx.Response(200, json={"data1": 42}))
        client.fetch_log2 = AsyncMock(side_effect=[ROW1, ROW2])
        with patch.object(api.time, "monotonic", side_effect=[100, 399, 400]):
            first = await client.fetch_inst()
            cached = await client.fetch_inst()
            refreshed = await client.fetch_inst()
        self.assertEqual(first["data1"], 42)
        self.assertEqual(first["circuit1"], 10)
        self.assertEqual(cached["circuit1"], 10)
        self.assertEqual(refreshed["circuit1"], 11.1)
        self.assertEqual(client.fetch_log2.await_count, 2)

    async def test_failure_unavailability_and_retry(self) -> None:
        """A failed log leaves live power available and is retried after a minute."""
        client = api.Ecocompteur(None, "device")
        client._fetch = AsyncMock(return_value=httpx.Response(200, json={"data1": 42}))
        client.fetch_log2 = AsyncMock(
            side_effect=[api.EcocompteurApiError("offline"), ROW2]
        )
        with patch.object(api.time, "monotonic", side_effect=[100, 159, 160]):
            with self.assertLogs(api._LOGGER, level="WARNING"):
                failed = await client.fetch_inst()
            cached = await client.fetch_inst()
            recovered = await client.fetch_inst()
        self.assertEqual(failed["data1"], 42)
        self.assertIsNone(failed["circuit1"])
        self.assertIsNone(cached["circuit1"])
        self.assertEqual(recovered["circuit1"], 11.1)
        self.assertEqual(client.fetch_log2.await_count, 2)


if __name__ == "__main__":
    unittest.main()
