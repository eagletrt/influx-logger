"""Focused unit tests for parser data, queue, and status helpers."""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from src.parser.catalog import Catalog
from src.parser.libmanager import LibcanManager, LibgpsManager, LibSerializersManager
from src.parser.parser import UNKNOWN_MEASUREMENT, VALUE_FIELD, Parser, RecordOrigin
from src.utils.bucket_type import BucketType


class TestParserUnits(TestCase):
    """Tests for the Parser class."""

    def setUp(self):
        """Sets up a Parser instance with a mocked ParserFSM for testing."""
        self.parser = Parser()
        self.parser.parserfsms[("v", "d")] = MagicMock()
        self.parser.parserfsms[("v", "d")].is_logging.return_value = True
        self.parser.timer_touch = MagicMock()

    def test_queue_and_fsm_helpers(self):
        """
        Tests that add_to_queue adds a message to the row_messages queue,
        that new_fsm creates a new ParserFSM instance,
        that notify_fsm_running calls msg_incoming on the FSM,
        and that set_log_callback sets a callable log callback.
        """
        self.parser.add_to_queue((["v", "d", "can"], b"x"))
        self.assertEqual(self.parser.row_messages.get_nowait(),
                         (["v", "d", "can"], b"x"))
        self.assertFalse(self.parser.new_fsm(("new", "device")) is False)
        self.parser.parserfsms[("v", "d")].msg_incoming.reset_mock()
        self.parser.notify_fsm_running("v", "d")
        self.parser.parserfsms[("v",
                                "d")].msg_incoming.assert_called_once_with()
        self.parser.set_log_callback(lambda *_: None)
        self.assertTrue(callable(self.parser.log_callback))

    def test_columnar_expansion_and_unwrap(self):
        """
        Tests that _expand_columnar_record expands columnar records into row records,
        and that _unwrap_values returns the underlying value for single-value fields.
        """
        record = {
            "timestamp": {
                "values": [10, 20]
            },
            "valuesMap": {
                "speed": {
                    "values": [1.5, 2.5]
                },
                "short": [7]
            }
        }
        self.assertEqual(
            Parser._expand_columnar_record(record),  # pylint: disable=protected-access
            [
                {  # pylint: disable=protected-access
                    "timestamp": 10,
                    "speed": 1.5,
                    "short": 7
                },
                {
                    "timestamp": 20,
                    "speed": 2.5
                }
            ])
        self.assertEqual(Parser._unwrap_values({"values": [1]}), [1])  # pylint: disable=protected-access
        self.assertEqual(Parser._unwrap_values(3), 3)  # pylint: disable=protected-access
        with self.assertRaisesRegex(ValueError, "timestamp"):
            Parser._expand_columnar_record({"valuesMap": {}})  # pylint: disable=protected-access

    def test_push_rows_columnar_records_and_ignores_invalid_records(self):
        """
        Tests that push handles both row and columnar records, and ignores invalid records.
        """
        with patch.object(self.parser, "timer_touch"):
            self.parser.push("m", {
                "time": 10,
                "value": 2
            }, {
                "vehicle-id": "v",
                "device-id": "d"
            })
            self.parser.push("m", {
                "timestamp": [11, 12],
                "valuesMap": {
                    "value": [3, 4]
                }
            }, {
                "vehicle-id": "v",
                "device-id": "d"
            })
            self.parser.push("m", "unsupported", {})
            self.parser.push("m", 42, {})
        self.assertEqual(self.parser.get_points_count(BucketType.ADR), 3)
        self.assertEqual(self.parser.get_points_count(BucketType.LOG), 3)
        points = self.parser.pop_points(BucketType.ADR, 2)
        self.assertEqual(len(points), 2)
        self.assertEqual(len(self.parser.pop_points(BucketType.ADR)), 1)

    def test_standard_names_become_measurements(self):
        """
        Signals with a standard name are saved in their own line with a single
        value field, the others are saved together in the unknown measurement.
        """
        catalog = Catalog({
            ("bms", "sample"): {
                "speed": "Speed_mps",
                "group_mux1_cell7": "Cell7_V"
            }
        })
        tags = {"vehicle-id": "v", "device-id": "d"}
        self.parser.push(
            "sample", {
                "timestamp": 10,
                "speed": 3.5,
                "group": 1,
                "group_mux1": {
                    "cell7": 3.7
                },
                "other": 2
            }, tags, RecordOrigin("bms", catalog))

        lines = self.parser.pop_points(BucketType.ADR)
        self.assertEqual([(line.measurement, line.fields) for line in lines],
                         [("Speed_mps", {
                             VALUE_FIELD: 3.5
                         }), ("Cell7_V", {
                             VALUE_FIELD: 3.7
                         }),
                          (UNKNOWN_MEASUREMENT, {
                              "bms_SAMPLE_group": 1,
                              "bms_SAMPLE_other": 2
                          })])
        self.assertEqual({line.timestamp for line in lines}, {10})
        for line in lines:
            self.assertEqual(line.tags, {"vehicle-id": "v", "device-id": "d"})

    def test_without_catalog_everything_is_unknown(self):
        """Without a catalog, all the signals are saved as unknown."""
        self.parser.push("sample", {
            "timestamp": 10,
            "speed": 1.0
        }, {
            "vehicle-id": "v",
            "device-id": "d"
        }, RecordOrigin("bms"))
        lines = self.parser.pop_points(BucketType.ADR)
        self.assertEqual([(line.measurement, line.fields) for line in lines],
                         [(UNKNOWN_MEASUREMENT, {
                             "bms_SAMPLE_speed": 1.0
                         })])

    def test_gps_signals_use_the_antenna(self):
        """GPS standard names and unknown fields depend on the antenna."""
        catalog = Catalog(
            {("gps", "gga"): {
                 "latitude": "{antenna}_Gga_latitude_deg"
             }},
            antennas={"ANTENNA_MAIN": "GpsMain"})
        for antenna in ("ANTENNA_MAIN", "ANTENNA_OTHER"):
            self.parser.commit_to_destination_list(
                {
                    "antenna_name": antenna,
                    "gga": [{
                        "timestamp": 1,
                        "latitude": 46.0,
                        "altitude": 200.0
                    }]
                }, {
                    "vehicle-id": "v",
                    "device-id": "d"
                }, RecordOrigin("gps", catalog))
        lines = self.parser.pop_points(BucketType.ADR)
        self.assertEqual([(line.measurement, line.fields) for line in lines],
                         [("GpsMain_Gga_latitude_deg", {
                             VALUE_FIELD: 46.0
                         }),
                          (UNKNOWN_MEASUREMENT, {
                              "gps_ANTENNA_MAIN_GGA_altitude": 200.0
                          }),
                          (UNKNOWN_MEASUREMENT, {
                              "gps_ANTENNA_OTHER_GGA_latitude": 46.0,
                              "gps_ANTENNA_OTHER_GGA_altitude": 200.0
                          })])

    def test_catalog_is_loaded_at_version_registration(self):
        """
        Catalogs are loaded when a catalogued library version is registered,
        and requested again if they were not available.
        """
        catalog = Catalog({})
        with patch.object(LibcanManager,
                          "get_catalog",
                          side_effect=[None, catalog]) as get_catalog:
            self.parser.register_device_version("v", "d", LibcanManager, "a")
            self.assertNotIn((LibcanManager, "a"), self.parser.catalogs)
            self.parser.register_device_version("v", "d", LibcanManager, "a")
            self.parser.register_device_version("v", "d", LibcanManager, "a")
        self.assertEqual(get_catalog.call_count, 2)
        self.assertIs(self.parser.catalogs[(LibcanManager, "a")], catalog)
        with patch.object(LibgpsManager, "get_catalog",
                          return_value=catalog) as get_catalog:
            self.parser.register_device_version("v", "d", LibgpsManager, "a")
        get_catalog.assert_called_once_with("a")
        self.assertIs(self.parser.catalogs[(LibgpsManager, "a")], catalog)

    def test_commit_records_handles_lists_and_invalid_empty_records(self):
        """
        Tests that commit_to_destination_list handles
        lists of records and ignores invalid records.
        """
        with patch.object(self.parser, "push") as push:
            self.parser.commit_to_destination_list(
                {
                    "antenna_name": "a",
                    "samples": [{
                        "x": 1
                    }, "bad"],
                    "single": {
                        "y": 2
                    }
                }, {"vehicle-id": "v"}, RecordOrigin("gps"))
        self.assertEqual(push.call_count, 4)
        self.assertEqual(push.call_args_list[1].args, ("samples", {
            "x": 1
        }, {
            "vehicle-id": "v"
        }, RecordOrigin("gps", None, "a")))

    def test_parse_message_decodes_and_registers_measurements(self):
        """
        Tests that parse_msg decodes a message and commits the resulting records
        to the appropriate destination list, and that register_device_version
        registers a decoder for the given version and message type.
        """
        catalog = Catalog({})
        with patch.object(LibcanManager, "get_catalog", return_value=catalog):
            self.parser.register_device_version("v", "d", LibcanManager,
                                                "version")
        decoder = MagicMock()
        decoder.decode.return_value = {
            "valuesPack": {
                "sample": [{
                    "timestamp": 5,
                    "x": 1
                }]
            }
        }
        self.parser.protobuf_manager.version_descriptors["version"][
            "can"] = decoder
        with patch.object(self.parser, "commit_to_destination_list") as commit:
            self.parser.parse_msg((["v", "d", "can"], b"data"))
        decoder.decode.assert_called_once_with(b"data")
        commit.assert_called_once_with({"sample": [{
            "timestamp": 5,
            "x": 1
        }]}, {
            "vehicle-id": "v",
            "device-id": "d"
        }, RecordOrigin("can", catalog))

    def test_version_registration_and_telemetry_status_decoder(self):
        """
        Tests that register_device_version registers a decoder for the telemetry status message.
        """
        status_path = LibSerializersManager.TELEMETRY_STATUS_PROTO_PATH
        self.parser.new_fsm(("v", "d"))
        decoder = MagicMock()
        decoder.decode_message.return_value = MagicMock(state=1)
        with patch.object(self.parser.protobuf_manager,
                          "download_proto_descriptor",
                          return_value=False):
            self.parser.register_device_version("v", "d",
                                                LibSerializersManager,
                                                "serial")
        self.parser.protobuf_manager.version_descriptors["serial"][
            status_path] = decoder
        with patch.object(self.parser.parserfsms[("v", "d")],
                          "new_telemetry_status") as update:
            self.parser.handle_tlm_status_message(["v", "d"], b"status")
        update.assert_called_once_with(decoder.decode_message.return_value)

    def test_timer_and_stop_helpers(self):
        """
        Tests that the inactivity timer can be reset and
        that the stop flag is set on graceful stop.
        """
        self.parser.timer_expired = True
        self.parser.reset_timer()
        self.assertFalse(self.parser.is_timer_expired())
        self.parser.destination_lists[BucketType.LOG].put(object())
        self.assertEqual(self.parser.get_points_count(BucketType.LOG), 1)
        self.parser.hard_stop()
        self.assertTrue(self.parser.stop)
        with self.assertRaises(NotImplementedError):
            self.parser.log_session_start(1)
        with self.assertRaises(NotImplementedError):
            self.parser.log_session_end(2)

    def test_inactivity_timer_and_queued_message_processing(self):
        """
        Tests that the inactivity timer is restarted when a message is received,
        that queued messages are processed,
        and that the inactivity handler sets the timer expired flag.
        """
        del self.parser.timer_touch
        with patch("src.parser.parser.Timer") as timer_cls:
            self.parser.timer_touch()
        timer_cls.assert_called_once()
        timer_cls.return_value.start.assert_called_once_with()
        self.parser.row_messages.put((["v", "d", "can"], b"payload"))
        with patch.object(self.parser, "parse_msg") as parse:
            self.parser._Parser__parse_next_message()  # pylint: disable=protected-access
        parse.assert_called_once_with((["v", "d", "can"], b"payload"))
        self.assertEqual(self.parser.row_messages.unfinished_tasks, 0)
        with patch.object(self.parser.points_increased, "notify_all"):
            self.parser._handle_inactivity()  # pylint: disable=protected-access
        self.assertTrue(self.parser.is_timer_expired())

    def test_inactivity_with_queued_work_restarts_timer_and_graceful_stop(
            self):
        """
        Tests that the inactivity handler restarts the timer when there are queued messages,
        and that graceful_stop sets the stop flag.
        """
        self.parser.row_messages.put((["v", "d", "can"], b"pending"))
        self.parser.timer_touch = MagicMock()
        self.parser._handle_inactivity()  # pylint: disable=protected-access
        self.assertFalse(self.parser.is_timer_expired())
        self.parser.timer_touch.assert_called_once_with()
        self.parser.row_messages.get_nowait()
        self.parser.row_messages.task_done()
        self.parser.graceful_stop()
        self.assertTrue(self.parser.stop)
