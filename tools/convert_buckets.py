"""
Converts the buckets of the configuration to the standard name format.

Old format: measurement = message, fields = signals,
            tags = vehicle-id, device-id, network.
New format: measurement = standard name, field = "value",
            tags = vehicle-id, device-id. Signals without a standard name are
            saved in the "unknown" measurement (see Parser.signal_lines).

For every bucket in the configuration:
 1. the bucket is renamed to <name>_pre_std and an empty bucket with the
    original name, description and retention rules is created, so that the
    logger keeps writing in a bucket with the original name;
 2. every point of the renamed bucket is converted and written in the new
    bucket. Points without the network tag are already in the new format
    and are copied as they are;
 3. if every value read has been written, the renamed bucket is deleted
    after confirmation.

The standard names come from the catalogs on the master branch of libcan-sw
and gpslib, because old points do not record the library version.
If the script stops, run it again: it resumes from the renamed bucket.

Usage:
    PYTHONPATH=. python tools/convert_buckets.py [--config config.json]
        [--window-hours 24] [--dry-run] [--yes]
The token in the configuration must be allowed to read, write, create,
rename and delete buckets (e.g. an all-access token).
"""
import argparse
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from influxdb_client import Bucket, InfluxDBClient, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from influxdb_client.rest import ApiException

from src.parser.catalog import Catalog
from src.parser.libmanager import LibcanManager, LibgpsManager
from src.parser.parser import ANTENNA_KEY, Parser, RecordOrigin
from src.utils.configuration import Configuration
from src.utils.line import Line

RENAMED_SUFFIX: str = "_pre_std"
'''Suffix of the renamed bucket holding the old points.'''
CATALOG_VERSION: str = "master"
'''Library version whose catalogs are used for the conversion.'''
NETWORK_TAG: str = "network"
'''Tag present only in the points in the old format.'''
KEPT_TAGS: tuple[str, ...] = ("vehicle-id", "device-id")
'''Tags of the points in the new format.'''
BATCH_SIZE: int = 5_000
'''Number of points written in a single request.'''
EPOCH: datetime = datetime(1970, 1, 1, tzinfo=UTC)
'''Start of the converted time range.'''
MAX_ERRORS_SHOWN: int = 10
'''Number of write errors printed in the report.'''


@dataclass
class Report:
    '''Counters of the conversion of one bucket.'''
    read_values: int = 0
    '''Field values read from the old bucket.'''
    dropped_values: int = 0
    '''Field values not written on purpose (GPS antenna names).'''
    written_values: int = 0
    '''Field values written in the new bucket.'''
    converted_points: int = 0
    '''Old format points converted.'''
    copied_points: int = 0
    '''New format points copied as they are.'''
    last_time: datetime | None = None
    '''Time of the last point of the old bucket.'''
    errors: list[str] = field(default_factory=list)
    '''Errors of the failed writes.'''

    def is_complete(self) -> bool:
        '''Whether every value read has been written without errors.'''
        return not self.errors and (self.read_values == self.written_values +
                                    self.dropped_values)

    def __str__(self) -> str:
        return (f"read {self.read_values} values, "
                f"written {self.written_values}, "
                f"dropped {self.dropped_values} (GPS antenna names), "
                f"{self.converted_points} points converted, "
                f"{self.copied_points} copied, {len(self.errors)} errors")


def load_catalogs() -> dict[type, Catalog]:
    '''
    Downloads the master catalogs of libcan and gpslib.
    Returns:
        dict[type, Catalog]: Library manager -> catalog.
    Raises:
        SystemExit: If a catalog is not available, since converting without
            it would save every signal as unknown.
    '''
    catalogs: dict[type, Catalog] = {}
    for library in (LibcanManager, LibgpsManager):
        downloaded = library.download_catalog(CATALOG_VERSION)
        catalog = library.get_catalog(CATALOG_VERSION) if downloaded else None
        if catalog is None:
            sys.exit(f"Cannot get the {CATALOG_VERSION} catalog "
                     f"of {library.__name__}, nothing has been changed.")
        catalogs[library] = catalog
        print(f"{library.__name__}: {len(catalog)} standard names")
    return catalogs


def to_microseconds(time: datetime) -> int:
    '''Returns the microseconds since epoch of a time.'''
    return (time - EPOCH) // timedelta(microseconds=1)


def flux_string(value: str) -> str:
    '''Returns a Flux string literal (query parameters are not supported).'''
    escaped = value.replace("\\", "\\\\").replace('"',
                                                  '\\"').replace("${", "\\${")
    return f'"{escaped}"'


def flux_time(value: datetime) -> str:
    '''Returns a Flux time literal with microsecond precision.'''
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class BucketConverter:
    '''
    Converts the points of a bucket to the standard name format.

    Attributes:
        org (str): The InfluxDB organization.
        catalogs (dict[type, Catalog]): Library manager -> catalog.
        window (timedelta): Time range read with a single query.
        dry_run (bool): Whether to only count, without changing anything.
    '''

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self, client: InfluxDBClient, org: str, catalogs: dict[type,
                                                                   Catalog],
            window: timedelta, dry_run: bool) -> None:
        self.org: str = org
        self.catalogs: dict[type, Catalog] = catalogs
        self.window: timedelta = window
        self.dry_run: bool = dry_run
        self.buckets_api = client.buckets_api()
        self.query_api = client.query_api()
        self.write_api = client.write_api(write_options=SYNCHRONOUS)

    def prepare(self, name: str) -> Bucket | None:
        '''
        Moves the points of a bucket to the renamed bucket and creates an
        empty bucket with the original name, resuming a previous run.
        In a dry run nothing is changed.
        Args:
            name (str): The original bucket name.
        Returns:
            Bucket | None: The bucket holding the old points, None if missing.
        '''
        renamed_name = name + RENAMED_SUFFIX
        original = self.buckets_api.find_bucket_by_name(name)
        renamed = self.buckets_api.find_bucket_by_name(renamed_name)
        if self.dry_run:
            return renamed or original
        if renamed is None:
            if original is None:
                return None
            print(f"Renaming '{name}' to '{renamed_name}'")
            original.name = renamed_name
            renamed = self.buckets_api.update_bucket(bucket=original)
            original = None
        else:
            print(f"Resuming from '{renamed_name}'")
        if original is None:
            print(f"Creating '{name}'")
            self.buckets_api.create_bucket(
                bucket_name=name,
                org_id=renamed.org_id,
                description=renamed.description,
                retention_rules=renamed.retention_rules)
        return renamed

    def convert(self, source: str, target: str) -> Report:
        '''
        Converts every point of the source bucket into the target bucket.
        Args:
            source (str): The bucket holding the old points.
            target (str): The bucket receiving the converted points.
        Returns:
            Report: The counters of the conversion.
        '''
        report = Report()
        for measurement in self._measurements(source):
            bounds = self._time_bounds(source, measurement)
            if bounds is None:
                continue
            tag_keys = self._tag_keys(source, measurement)
            print(f"  {measurement}: {bounds[0]} -> {bounds[1]}")
            if report.last_time is None or bounds[1] > report.last_time:
                report.last_time = bounds[1]
            start = bounds[0]
            while start <= bounds[1]:
                stop = start + self.window
                lines = self._convert_window(source, measurement, tag_keys,
                                             (start, stop), report)
                self._write(target, lines, report)
                start = stop
        return report

    def stored_values(self, bucket: str, stop: datetime) -> int:
        '''
        Counts the field values stored in a bucket up to a time.
        Args:
            bucket (str): The bucket name.
            stop (datetime): The time up to which values are counted.
        Returns:
            int: The number of field values.
        '''
        records = self._query(f'''
            from(bucket: {flux_string(bucket)})
              |> range(start: 0, stop: {flux_time(stop)})
              |> count()
              |> group()
              |> sum()
        ''')
        return sum(int(record.get_value() or 0) for record in records)

    def delete(self, bucket: Bucket) -> None:
        '''Deletes a bucket.'''
        self.buckets_api.delete_bucket(bucket)

    def _query(self, query: str) -> Iterator[Any]:
        '''Runs a Flux query, streaming its records.'''
        return self.query_api.query_stream(query, org=self.org)

    def _measurements(self, bucket: str) -> list[str]:
        '''Returns the measurements of a bucket.'''
        records = self._query(f'''
            import "influxdata/influxdb/schema"
            schema.measurements(bucket: {flux_string(bucket)}, start: 0)
        ''')
        return sorted(str(record.get_value()) for record in records)

    def _tag_keys(self, bucket: str, measurement: str) -> set[str]:
        '''Returns the tag keys of a measurement.'''
        records = self._query(f'''
            import "influxdata/influxdb/schema"
            schema.measurementTagKeys(
                bucket: {flux_string(bucket)},
                measurement: {flux_string(measurement)},
                start: 0)
        ''')
        return {
            str(record.get_value())
            for record in records
            if not str(record.get_value()).startswith("_")
        }

    def _time_bounds(self, bucket: str,
                     measurement: str) -> tuple[datetime, datetime] | None:
        '''Returns the times of the first and last point of a measurement.'''
        times: list[datetime] = []
        for selector in ("first", "last"):
            times.extend(record.get_time() for record in self._query(f'''
                from(bucket: {flux_string(bucket)})
                  |> range(start: 0)
                  |> filter(fn: (r) => r._measurement == {flux_string(measurement)})
                  |> {selector}()
                  |> keep(columns: ["_time"])
            '''))
        if not times:
            return None
        return min(times), max(times)

    def _rows(self, bucket: str, measurement: str,
              window: tuple[datetime, datetime]) -> Iterator[Any]:
        '''Returns the rows of a measurement in a time window.'''
        return self._query(f'''
            from(bucket: {flux_string(bucket)})
              |> range(start: {flux_time(window[0])}, stop: {flux_time(window[1])})
              |> filter(fn: (r) => r._measurement == {flux_string(measurement)})
              |> pivot(rowKey: ["_time"], columnKey: ["_field"],
                       valueColumn: "_value")
        ''')

    def _convert_window(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self, bucket: str, measurement: str, tag_keys: set[str],
            window: tuple[datetime, datetime], report: Report) -> list[Line]:
        '''
        Converts the points of a measurement in a time window.
        Args:
            bucket (str): The bucket holding the old points.
            measurement (str): The measurement to convert.
            tag_keys (set[str]): The tag keys of the measurement.
            window (tuple[datetime, datetime]): The time window.
            report (Report): The counters to update.
        Returns:
            list[Line]: The lines to write.
        '''
        lines: list[Line] = []
        for row in self._rows(bucket, measurement, window):
            tags = {
                key: str(value)
                for key, value in row.values.items()
                if key in tag_keys and value is not None
            }
            fields = {
                key: value
                for key, value in row.values.items()
                if key not in tag_keys and not key.startswith("_")
                and key not in ("result", "table") and value is not None
            }
            if not fields:
                continue
            report.read_values += len(fields)
            timestamp = to_microseconds(row.get_time())
            if NETWORK_TAG not in tags:
                report.copied_points += 1
                lines.append(Line(measurement, tags, fields, timestamp))
                continue
            report.converted_points += 1
            if ANTENNA_KEY in fields:
                report.dropped_values += 1
            lines.extend(
                Parser.signal_lines(
                    Line(measurement,
                         {key: tags[key]
                          for key in KEPT_TAGS if key in tags}, fields,
                         timestamp), self._origin(tags[NETWORK_TAG], fields)))
        return lines

    def _origin(self, network: str, fields: dict[str, Any]) -> RecordOrigin:
        '''Returns the origin of an old point, used to name its signals.'''
        library = (LibgpsManager
                   if network == LibgpsManager.NETWORK else LibcanManager)
        antenna = fields.get(ANTENNA_KEY)
        return RecordOrigin(network, self.catalogs[library],
                            str(antenna) if antenna else None)

    def _write(self, bucket: str, lines: list[Line], report: Report) -> None:
        '''Writes lines in batches, recording the failed ones.'''
        for index in range(0, len(lines), BATCH_SIZE):
            batch = lines[index:index + BATCH_SIZE]
            values = sum(len(line.fields) for line in batch)
            if self.dry_run:
                report.written_values += values
                continue
            try:
                self.write_api.write(
                    bucket=bucket,
                    org=self.org,
                    record=[line.to_point() for line in batch],
                    write_precision=WritePrecision.US)
                report.written_values += values
            except (ApiException, ValueError) as error:
                report.errors.append(f"{batch[0].measurement}: {error}")


def confirm_deletion(converter: BucketConverter, name: str, renamed: Bucket,
                     assume_yes: bool) -> None:
    '''
    Deletes the renamed bucket after confirmation.
    Args:
        converter (BucketConverter): The converter of the bucket.
        name (str): The original bucket name.
        renamed (Bucket): The renamed bucket holding the old points.
        assume_yes (bool): Whether to delete without asking.
    '''
    if assume_yes:
        converter.delete(renamed)
        print(f"Deleted '{renamed.name}'")
        return
    answer = input(f"Type '{renamed.name}' to delete it "
                   f"(anything else keeps it): ")
    if answer.strip() == renamed.name:
        converter.delete(renamed)
        print(f"Deleted '{renamed.name}'")
    else:
        print(f"Kept '{renamed.name}', '{name}' holds the converted points")


def convert_bucket(converter: BucketConverter, name: str,
                   assume_yes: bool) -> bool:
    '''
    Converts a bucket and deletes its old points after the checks.
    Args:
        converter (BucketConverter): The converter.
        name (str): The bucket name from the configuration.
        assume_yes (bool): Whether to delete the old points without asking.
    Returns:
        bool: Whether the conversion is complete.
    '''
    print(f"\n== {name}")
    source = converter.prepare(name)
    if source is None:
        print(f"'{name}' does not exist, skipped")
        return True
    report = converter.convert(source.name, name)
    print(f"'{name}': {report}")
    for error in report.errors[:MAX_ERRORS_SHOWN]:
        print(f"  error: {error}")
    if converter.dry_run:
        return report.is_complete()
    if not report.is_complete():
        print(f"Conversion incomplete, kept '{source.name}'. "
              "Fix the errors and run the script again.")
        return False
    if report.last_time is not None:
        stored = converter.stored_values(
            name, report.last_time + timedelta(microseconds=1))
        print(f"'{name}' stores {stored} values up to the last old point "
              f"({report.written_values} written). Fewer stored values mean "
              "signals of the catalog sharing a standard name and a time.")
    confirm_deletion(converter, name, source, assume_yes)
    return True


def main() -> None:
    '''Converts every bucket of the configuration.'''
    arguments = argparse.ArgumentParser(
        description=__doc__.split("\n\n", maxsplit=1)[0])
    arguments.add_argument("--config", default="config.json")
    arguments.add_argument("--window-hours",
                           type=float,
                           default=24,
                           help="hours of data read with a single query")
    arguments.add_argument("--dry-run",
                           action="store_true",
                           help="only count, without changing anything")
    arguments.add_argument("--yes",
                           action="store_true",
                           help="delete the old points without asking")
    options = arguments.parse_args()

    influx = Configuration.load_from_file(options.config).influx
    url = f"{influx.url}:{influx.port}"
    if "http" not in url:
        url = "http://" + url
    catalogs = load_catalogs()
    with InfluxDBClient(url=url,
                        token=influx.token,
                        org=influx.org,
                        timeout=600_000) as client:
        converter = BucketConverter(client, influx.org, catalogs,
                                    timedelta(hours=options.window_hours),
                                    options.dry_run)
        results = [
            convert_bucket(converter, name, options.yes)
            for name in dict.fromkeys(influx.buckets.values())
        ]
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
