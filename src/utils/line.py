"""
Represents a single measurement line for InfluxDB.
"""

import json
import time
from typing import Any

from influxdb_client import Point

from src.utils.logger_utils import logger

#from src.utils.logger_utils import logger
from src.utils.timestamp import INFLUX_INT64_MAX, TIMESTAMP_KEYS, TimestampPrecision


class Line:
    '''
    Represents a single measurement line for InfluxDB.
    Attributes:
        measurement (Any): The name of the measurement's signal.
        tags (dict[str, str]): Tags associated with the measurement.
        fields (dict[str, Any]): Fields containing the actual data values.
        timestamp (int): Timestamp of the measurement in microseconds since epoch.
    '''

    def __init__(self, measurement: Any, tags: dict[str, str],
                 fields: dict[str, Any], timestamp: int) -> None:
        self.measurement: Any = measurement
        '''Name of the measurement's signal'''
        self.tags: dict[str, str] = tags
        '''Tags associated with the measurement'''
        self.fields: dict[str, Any] = fields
        '''Fields containing the actual data values'''
        self.timestamp: int = timestamp
        '''Timestamp of the measurement in microseconds since epoch'''

    @staticmethod
    def obj_to_str(obj: dict[str, Any]) -> str:
        '''
        Converts a dictionary object to a string representation.
        Args:
            obj (dict[str, Any]): The dictionary object to convert.
        Returns:
            str: A string representation of the dictionary.
        '''
        return ", ".join(f"{k}={v}" for k, v in obj.items())

    @staticmethod
    def from_object(obj: dict[str, Any], measurement: Any,
                    tags: dict[str, str]) -> "Line":
        '''
        Creates a Line object from a dictionary representation of a measurement.
        Args:
            obj (dict[str, Any]): The dictionary containing the measurement data.
            measurement (Any): The name of the measurement.
            tags (dict[str, str]): A dictionary of tags associated with the measurement.
        Returns:
            Line: A Line object representing the measurement.
        Raises:
            ValueError: If the timestamp is missing or invalid in the input object.
        '''
        #logger.debug(
        #    "Creating Line from object: %s with measurement: %s and tags: %s",
        #    Line.obj_to_str(obj),
        #    measurement,
        #    Line.obj_to_str(tags)
        #    )
        timestamp = obj.get(TIMESTAMP_KEYS[0])
        # Check for timestamp in the possible keys defined in TIMESTAMP_KEYS
        for key in TIMESTAMP_KEYS:
            if timestamp is not None:
                break
            timestamp = obj.get(key)
        # If no valid timestamp is found, raise an error
        if timestamp is None:
            logger.warning("line: Missing timestamp in object: %s",
                           Line.obj_to_str(obj))
            # Adding timestamp to the object with the current time in microseconds
            timestamp: int = int(time.time_ns() //
                                 TimestampPrecision.MICROSECONDS.value
                                 )  # Current time in microseconds
            #raise ValueError("Missing timestamp")
        # Convert the timestamp to an integer if it's a string or float
        if isinstance(timestamp, (str, float, int)):
            timestamp_value: int = int(timestamp)
        else:
            raise ValueError("Invalid timestamp")
        # Extract fields from the object, excluding any keys that are considered timestamp keys
        fields: dict[str, Any] = {
            k: v
            for k, v in obj.items() if k not in TIMESTAMP_KEYS
        }
        if len(fields) == 0:
            raise ValueError("Missing fields")
        #logger.info(
        #    "Influx Connection: Measurement '%s' and timestamp %s",
        #    measurement,
        #    timestamp_value
        #)
        return Line(measurement=measurement,
                    tags=tags,
                    fields=dict(fields.items()),
                    timestamp=timestamp_value)

    @staticmethod
    def _normalize_timestamp(
        timestamp: int,
        timestamp_precision: str = TimestampPrecision.get_name(
            TimestampPrecision.MICROSECONDS.value)
    ) -> int:
        '''
        Normalizes a timestamp based on the specified precision.
        Args:
            timestamp (int): The original timestamp to normalize.
            timestamp_precision (str): The precision of the timestamp.
        Returns:
            int: The normalized timestamp.
        Raises:
            ValueError: If the normalized timestamp exceeds InfluxDB's maximum value.
        '''
        factor: int = TimestampPrecision.get_factor(timestamp_precision)
        if factor is None:
            return timestamp
        # Line.timestamp is expressed in microseconds, while ``factor`` is
        # the number of nanoseconds per unit of the target precision.
        # Convert microseconds -> nanoseconds first, then to the target unit.
        normalized: int = (timestamp *
                           TimestampPrecision.MICROSECONDS.value) // factor
        # Check if the normalized timestamp exceeds InfluxDB's
        # maximum value for a 64-bit signed integer
        if normalized > INFLUX_INT64_MAX:
            raise ValueError(
                f"Timestamp {timestamp} is out of range for InfluxDB")
        return normalized

    def to_point(
        self,
        timestamp_precision: str = TimestampPrecision.get_name(
            TimestampPrecision.MICROSECONDS.value)
    ) -> Point:
        '''
        Converts the Line object to an InfluxDB Point object.
        Args:
            timestamp_precision (str): The precision of the timestamp for the InfluxDB Point.
        Returns:
            influxdb_client.Point: The converted InfluxDB Point object.
        '''
        point: Point = Point(self.measurement.upper())
        for key, value in self.tags.items():
            point.tag(key, value)
        for field, value in Line.flatten_fields(self.fields).items():
            point.field(field, value)
        normalized_timestamp = self._normalize_timestamp(
            self.timestamp, timestamp_precision)
        point.time(normalized_timestamp, write_precision=timestamp_precision)
        return point

    @staticmethod
    def flatten_fields(fields: dict[str, Any],
                       prefix: str = "") -> dict[str, Any]:
        """Flatten nested mappings into InfluxDB-compatible scalar fields.

        InfluxDB fields cannot contain mappings. Nested mappings are therefore
        expanded into field names joined with underscores, while sequences keep
        their previous JSON representation for backwards compatibility.
        """
        flattened: dict[str, Any] = {}
        # Explicit stack instead of recursion. Children are pushed in reverse
        # so that fields are visited in their original order.
        pending: list[tuple[str, Any]] = [(prefix, fields)]
        while pending:
            name, value = pending.pop()
            if isinstance(value, dict):
                pending.extend((f"{name}_{key}" if name else str(key), child)
                               for key, child in reversed(value.items()))
            elif isinstance(value, (list, tuple)):
                flattened[name] = json.dumps(value,
                                             separators=(",", ":"),
                                             default=str)
            else:
                flattened[name] = value
        return flattened

    def __str__(self) -> str:

        def field_to_str(k, v):
            if isinstance(v, bytes):
                return f'{k}="{v.decode("utf-8", errors="replace")}"'
            if isinstance(v, str):
                return f'{k}="{v}"'
            return f"{k}={v}"

        # Create a string representation of the fields
        # in the format "key1=value1, key2=value2, ..."
        fields_str = ",".join(
            field_to_str(k, v) for k, v in self.fields.items())
        tags_str = ",".join(f"{k}={v}" for k, v in self.tags.items())
        tags_part = f"{tags_str}" if self.tags else ""
        prefix = f"_measurement={self.measurement};tags=[{tags_part}]"
        return f"{prefix};{fields_str};timestamp={self.timestamp}"
