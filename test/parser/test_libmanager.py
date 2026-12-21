"""Tests for repository lookup and protobuf cache paths."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

from src.parser.libmanager import LibcanManager, LibgpsManager, LibManager, LibSerializersManager


class ConcreteLibManager(LibManager):
    """
    A concrete implementation of LibManager for testing purposes.
    """

    @staticmethod
    def check_commit_existence(commit_hash):
        return bool(commit_hash)

    @staticmethod
    def download_proto_version(commit_hash, network):
        return bool(commit_hash and network)


class TestLibManager(TestCase):
    """
    Tests for LibManager descriptor caching and download helpers.
    """

    def test_proto_cache_path_normalizes_extension_and_prefix(self):
        """
        Tests that proto_cache_path normalizes the extension and removes the 'proto/' prefix.
        """
        self.assertEqual(LibManager.proto_cache_path("proto/can/Pack"),
                         "can/Pack.proto")
        self.assertEqual(LibManager.proto_cache_path("gps.proto"), "gps.proto")

    def test_check_tries_multiple_urls_and_adds_token_header(self):
        """
        Tests that check attempts to retrieve the commit from multiple URLs,
        and that it adds the Authorization header when a token is provided.
        """
        failed = MagicMock(ok=False, status_code=404, text="missing")
        success = MagicMock(ok=True)
        with patch("src.parser.libmanager.get", side_effect=[failed,
                                                             success]) as get:
            self.assertTrue(
                LibManager.check("abc", ["https://x/hash", "https://y/hash"],
                                 "token"))
        self.assertEqual(get.call_args_list[0].args[0], "https://x/abc")
        self.assertEqual(
            get.call_args_list[0].kwargs["headers"]["Authorization"],
            "Bearer token")

    def test_cache_directories_and_download_file(self):
        """
        Tests that create_cache_directories creates the expected directory structure,
        and that download creates the expected file in the cache.
        """
        with TemporaryDirectory() as temp:
            cache = Path(temp) / "cache"
            version = cache / "abc"
            with patch.object(LibManager, "CACHE_DIR", str(cache)):
                result = LibManager.create_cache_directories(
                    str(cache), str(version))
                self.assertTrue(Path(result).is_dir())
                with patch("src.parser.libmanager.get",
                           return_value=MagicMock(ok=True,
                                                  text="syntax = 'proto3';")):
                    self.assertTrue(
                        LibManager.download("abc",
                                            "network", ["https://x/hash"],
                                            cache=str(cache)))
            self.assertTrue((version / "proto" / "network.proto").exists())

    def test_standard_names_come_from_the_libcan_commit(self):
        """The catalog is downloaded from the libcan commit, then cached."""
        catalog = {
            "networks": [{
                "name":
                "bms",
                "messages": [{
                    "name":
                    "VOLTAGE",
                    "fields": [{
                        "name": "group",
                        "standard_name": None
                    }, {
                        "name": "total",
                        "standard_name": "Total_V"
                    }, {
                        "name": "cell7",
                        "standard_name": "Cell7_V",
                        "mux": {
                            "selector": "group",
                            "value": 1
                        }
                    }]
                }]
            }]
        }
        expected = {
            ("bms", "voltage"): {
                "total": "Total_V",
                "group_mux1_cell7": "Cell7_V"
            }
        }
        with TemporaryDirectory() as temp, \
                patch.object(LibcanManager, "CACHE_DIR", temp), \
                patch("src.parser.libmanager.get") as get:
            get.return_value = MagicMock(ok=True, text=json.dumps(catalog))
            self.assertEqual(LibcanManager.get_catalog("abc").names, expected)
            self.assertEqual(LibcanManager.get_catalog("abc").names, expected)
            get.assert_called_once()
            self.assertIn("/libcan-sw/abc/catalog.json", get.call_args.args[0])
            self.assertTrue((Path(temp) / "abc" / "catalog.json").exists())

    def test_gps_standard_names_come_from_the_gpslib_commit(self):
        """The gpslib catalog is cached under the gps cache with its antennas."""
        catalog = {
            "antennas": [{
                "name": "ANTENNA_MAIN",
                "category": "GpsMain"
            }],
            "messages": [{
                "name":
                "GGA",
                "pack_field":
                "gga",
                "fields": [{
                    "name": "latitude",
                    "standard_name": "{antenna}_Gga_latitude_deg"
                }]
            }]
        }
        with TemporaryDirectory() as temp, \
                patch.object(LibgpsManager, "CACHE_DIR", temp), \
                patch("src.parser.libmanager.get") as get:
            get.return_value = MagicMock(ok=True, text=json.dumps(catalog))
            result = LibgpsManager.get_catalog("abc")
            self.assertEqual(
                result.standard_name("gps", "gga", "latitude", "ANTENNA_MAIN"),
                "GpsMain_Gga_latitude_deg")
            self.assertIn("/gpslib/abc/catalog.json", get.call_args.args[0])
            self.assertTrue((Path(temp) / "abc" / "catalog.json").exists())

    def test_catalog_is_none_without_a_valid_catalog(self):
        """Missing, unreachable, or malformed catalogs are not fatal."""
        responses = [
            MagicMock(ok=False, status_code=404),
            OSError("offline"),
            MagicMock(ok=True, text="not json"),
            MagicMock(ok=True, text='{"networks": [{"name": null}]}'),
        ]
        for manager in (LibcanManager, LibgpsManager):
            for response in responses:
                with self.subTest(manager=manager, response=response), \
                        TemporaryDirectory() as temp, \
                        patch.object(manager, "CACHE_DIR", temp), \
                        patch("src.parser.libmanager.get", side_effect=[response]):
                    self.assertIsNone(manager.get_catalog("abc"))

    def test_invalid_catalog_is_not_cached(self):
        """A response that is not JSON is not written to the cache."""
        with TemporaryDirectory() as temp, \
                patch.object(LibcanManager, "CACHE_DIR", temp), \
                patch("src.parser.libmanager.get",
                      return_value=MagicMock(ok=True, text="not json")):
            self.assertFalse(LibcanManager.download_catalog("abc"))
            self.assertFalse((Path(temp) / "abc" / "catalog.json").exists())

    def test_library_without_catalog(self):
        """Libraries without catalog URL never download one."""
        with patch("src.parser.libmanager.get") as get:
            self.assertIsNone(LibSerializersManager.get_catalog("abc"))
            get.assert_not_called()

    def test_concrete_manager_contracts(self):
        """
        Tests that ConcreteLibManager implements the required methods of LibManager.
        """
        self.assertTrue(ConcreteLibManager.check_commit_existence("abc"))
        self.assertFalse(ConcreteLibManager.check_commit_existence(""))
        with self.assertRaises(NotImplementedError):
            LibManager.check_commit_existence("hash")
        with self.assertRaises(NotImplementedError):
            LibManager.download_proto_version("hash", "can")

    def test_repository_managers_delegate_to_shared_lookup_and_download(self):
        """
        Tests that LibcanManager, LibgpsManager, and LibSerializersManager
        delegate to the shared check and download methods.
        """
        managers = (LibcanManager, LibgpsManager, LibSerializersManager)
        with patch.object(LibManager, "check", return_value=True) as check, \
                patch.object(LibManager, "download", return_value=True) as download:
            for manager in managers:
                self.assertTrue(manager.check_commit_existence("hash"))
                self.assertTrue(manager.download_proto_version("hash", "can"))
        self.assertEqual(check.call_count, 3)
        self.assertEqual(download.call_count, 3)
