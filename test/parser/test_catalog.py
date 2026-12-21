"""Tests for the standard name lookup."""

from unittest import TestCase

from src.parser.catalog import Catalog


class TestCatalog(TestCase):
    """Tests for Catalog.standard_name."""

    def setUp(self):
        self.can = Catalog({
            ("bms", "VOLTAGE"): {
                "total": "Kraken_Voltage_total_V",
                "group_mux1_cell7": "Kraken_Voltage_cell7_V",
            }
        })
        self.gps = Catalog(
            {
                ("gps", "gga"): {
                    "latitude": "{antenna}_Gga_latitude_deg",
                    "plain": "Gps_Gga_plain_U",
                }
            },
            antennas={
                "ANTENNA_MAIN": "GpsMain",
                "ANTENNA_HEADING": "GpsHeading"
            })

    def test_can_lookup_is_case_insensitive(self):
        """Network and message match regardless of case."""
        self.assertEqual(self.can.standard_name("BMS", "voltage", "total"),
                         "Kraken_Voltage_total_V")

    def test_multiplexed_signal(self):
        """Multiplexed signals are looked up by their flattened name."""
        self.assertEqual(
            self.can.standard_name("bms", "voltage", "group_mux1_cell7"),
            "Kraken_Voltage_cell7_V")

    def test_unknown_signal_message_or_network(self):
        """Anything not in the catalog has no standard name."""
        self.assertIsNone(self.can.standard_name("bms", "voltage", "group"))
        self.assertIsNone(self.can.standard_name("bms", "current", "total"))
        self.assertIsNone(self.can.standard_name("primary", "voltage",
                                                 "total"))

    def test_antenna_placeholder_is_resolved(self):
        """The {antenna} placeholder becomes the antenna category."""
        self.assertEqual(
            self.gps.standard_name("gps", "gga", "latitude", "ANTENNA_MAIN"),
            "GpsMain_Gga_latitude_deg")
        self.assertEqual(
            self.gps.standard_name("gps", "gga", "latitude",
                                   "ANTENNA_HEADING"),
            "GpsHeading_Gga_latitude_deg")

    def test_unresolvable_antenna_has_no_standard_name(self):
        """A placeholder without a known antenna cannot be resolved."""
        self.assertIsNone(
            self.gps.standard_name("gps", "gga", "latitude", "ANTENNA_X"))
        self.assertIsNone(self.gps.standard_name("gps", "gga", "latitude"))

    def test_template_without_placeholder_ignores_antenna(self):
        """Names without placeholder are returned with or without antenna."""
        self.assertEqual(self.gps.standard_name("gps", "gga", "plain"),
                         "Gps_Gga_plain_U")
        self.assertEqual(
            self.gps.standard_name("gps", "gga", "plain", "ANTENNA_X"),
            "Gps_Gga_plain_U")
