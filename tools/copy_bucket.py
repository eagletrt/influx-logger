"""
Copies every point of buckets of an InfluxDB 2 instance into the buckets with
the same name of another InfluxDB 2 instance.

For every bucket:
 1. the destination bucket is created, with the description and retention
    rules of the source one, if it does not exist; otherwise the points are
    merged into it;
 2. the points are copied one time window at a time by the source server
    itself, with the Flux to() function, so they do not pass through the
    machine running the script;
 3. the values stored in the two buckets in the copied time range are
    counted and compared.

Points with the same series and time overwrite each other, so if the script
stops it can be run again.

Caveats:
 - the source server must reach the destination one: pass with
   --dst-host-from-src the destination URL as the source server sees it
   (e.g. a docker compose service name) if it differs from --dst-url;
 - the destination token is sent to the source server inside the query text
   and may appear in its logs: prefer a token allowed only to write the
   destination buckets.

Usage:
    python tools/copy_bucket.py BUCKET [BUCKET ...]
        --src-url URL --src-org ORG [--src-token TOKEN]
        --dst-url URL --dst-org ORG [--dst-token TOKEN]
        [--dst-host-from-src URL] [--window-hours 24] [--dry-run]
The tokens default to the SRC_INFLUX_TOKEN and DST_INFLUX_TOKEN environment
variables. The source token must read the buckets, the destination token must
write them and create the missing ones.
"""
import argparse
import os
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from influxdb_client import Bucket, InfluxDBClient
from influxdb_client.rest import ApiException

TIMEOUT_MS: int = 600_000
'''Timeout of a single request, a copied window may take long.'''


@dataclass
class Instance:
    '''Connection parameters of an InfluxDB instance.'''
    url: str
    '''URL of the instance, as seen from this machine.'''
    org: str
    '''Organization holding the buckets.'''
    token: str
    '''API token.'''


def flux_string(value: str) -> str:
    '''Returns a Flux string literal (query parameters are not supported).'''
    escaped = value.replace("\\", "\\\\").replace('"',
                                                  '\\"').replace("${", "\\${")
    return f'"{escaped}"'


def flux_time(value: datetime) -> str:
    '''Returns a Flux time literal with microsecond precision.'''
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def check_copy(src_count: int, dst_count: int, written: int) -> bool:
    '''
    Decides whether the copy of a bucket is successful.
    Args:
        src_count (int): Values stored in the source bucket in the copied
            time range.
        dst_count (int): Values stored in the destination bucket in the same
            time range, after the copy. It may include values that were
            already there (merge).
        written (int): Values the source server reported as written by to().
    Returns:
        bool: Whether the copy is considered complete.
    '''
    # TODO: decide the success condition of the copy.
    raise NotImplementedError


class BucketCopier:  # pylint: disable=too-many-instance-attributes,too-few-public-methods
    '''
    Copies buckets from a source instance to a destination instance.

    Attributes:
        source (Instance): The instance holding the points.
        destination (Instance): The instance receiving the points.
        dst_host (str): The destination URL as seen from the source server.
        window (timedelta): Time range copied with a single query.
        dry_run (bool): Whether to only count, without changing anything.
    '''

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments
            self, src_client: InfluxDBClient, dst_client: InfluxDBClient,
            source: Instance, destination: Instance, dst_host: str,
            window: timedelta, dry_run: bool) -> None:
        self.source: Instance = source
        self.destination: Instance = destination
        self.dst_host: str = dst_host
        self.window: timedelta = window
        self.dry_run: bool = dry_run
        self.src_buckets = src_client.buckets_api()
        self.dst_buckets = dst_client.buckets_api()
        self.src_query = src_client.query_api()
        self.dst_query = dst_client.query_api()

    def copy(self, name: str) -> bool:
        '''
        Copies a bucket and checks the result.
        Args:
            name (str): The bucket name, the same in both instances.
        Returns:
            bool: Whether the copy is complete.
        '''
        print(f"\n== {name}")
        source = self.src_buckets.find_bucket_by_name(name)
        if source is None:
            print(f"'{name}' does not exist in the source instance")
            return False
        bounds = self._time_bounds(name)
        if bounds is None:
            print(f"'{name}' is empty, nothing to copy")
            return True
        start, stop = bounds
        print(f"Points from {start} to {stop}")
        if self.dry_run:
            print(
                f"'{name}' stores {self._count(self.src_query, self.source, name, bounds)} "
                "values, nothing changed (dry run)")
            return True
        self._ensure_destination(source)
        written = 0
        while start < stop:
            end = min(start + self.window, stop)
            copied = self._copy_window(name, (start, end))
            written += copied
            print(f"  {start} -> {end}: {copied} values (total {written})")
            start = end
        src_count = self._count(self.src_query, self.source, name, bounds)
        dst_count = self._count(self.dst_query, self.destination, name, bounds)
        print(f"'{name}': source {src_count} values, destination "
              f"{dst_count}, written {written}")
        return check_copy(src_count, dst_count, written)

    def _ensure_destination(self, source: Bucket) -> None:
        '''Creates the destination bucket if missing, like the source one.'''
        if self.dst_buckets.find_bucket_by_name(source.name) is not None:
            print(f"'{source.name}' exists in the destination, merging")
            return
        print(f"Creating '{source.name}' in the destination")
        self.dst_buckets.create_bucket(bucket_name=source.name,
                                       org=self.destination.org,
                                       description=source.description,
                                       retention_rules=source.retention_rules)

    def _time_bounds(self, bucket: str) -> tuple[datetime, datetime] | None:
        '''
        Returns the time of the first point and a microsecond after the last
        one, since the stop of a Flux range is exclusive.
        '''
        times: list[datetime] = []
        for selector in ("first", "last"):
            times.extend(record.get_time() for record in self._stream(
                self.src_query, self.source, f'''
                from(bucket: {flux_string(bucket)})
                  |> range(start: 0)
                  |> {selector}()
                  |> keep(columns: ["_time"])
            '''))
        if not times:
            return None
        return min(times), max(times) + timedelta(microseconds=1)

    def _copy_window(self, bucket: str, window: tuple[datetime,
                                                      datetime]) -> int:
        '''
        Makes the source server write a time window in the destination.
        Returns:
            int: The number of values written.
        '''
        return self._sum(
            self._stream(
                self.src_query, self.source, f'''
            from(bucket: {flux_string(bucket)})
              |> range(start: {flux_time(window[0])}, stop: {flux_time(window[1])})
              |> to(bucket: {flux_string(bucket)},
                    host: {flux_string(self.dst_host)},
                    org: {flux_string(self.destination.org)},
                    token: {flux_string(self.destination.token)})
              |> count()
              |> group()
              |> sum()
        '''))

    def _count(self, query_api: Any, instance: Instance, bucket: str,
               window: tuple[datetime, datetime]) -> int:
        '''Counts the values stored in a bucket in a time window.'''
        return self._sum(
            self._stream(
                query_api, instance, f'''
            from(bucket: {flux_string(bucket)})
              |> range(start: {flux_time(window[0])}, stop: {flux_time(window[1])})
              |> count()
              |> group()
              |> sum()
        '''))

    @staticmethod
    def _stream(query_api: Any, instance: Instance,
                query: str) -> Iterator[Any]:
        '''Runs a Flux query on an instance, streaming its records.'''
        return query_api.query_stream(query, org=instance.org)

    @staticmethod
    def _sum(records: Iterator[Any]) -> int:
        '''Sums the values of the records of a counting query.'''
        return sum(int(record.get_value() or 0) for record in records)


def instance_arguments(parser: argparse.ArgumentParser, prefix: str,
                       role: str) -> None:
    '''Adds the connection arguments of an instance.'''
    parser.add_argument(f"--{prefix}-url",
                        required=True,
                        help=f"URL of the {role} instance")
    parser.add_argument(f"--{prefix}-org",
                        required=True,
                        help=f"organization of the {role} instance")
    parser.add_argument(
        f"--{prefix}-token",
        default=os.environ.get(f"{prefix.upper()}_INFLUX_TOKEN"),
        help=f"token of the {role} instance (default "
        f"${prefix.upper()}_INFLUX_TOKEN)")


def main() -> None:
    '''Copies the buckets given on the command line.'''
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("buckets", nargs="+", help="names of the buckets")
    instance_arguments(parser, "src", "source")
    instance_arguments(parser, "dst", "destination")
    parser.add_argument("--dst-host-from-src",
                        help="destination URL as seen from the source "
                        "server (default --dst-url)")
    parser.add_argument("--window-hours",
                        type=float,
                        default=24,
                        help="hours of data copied with a single query")
    parser.add_argument("--dry-run",
                        action="store_true",
                        help="only count, without changing anything")
    options = parser.parse_args()
    for prefix in ("src", "dst"):
        if not getattr(options, f"{prefix}_token"):
            parser.error(f"missing --{prefix}-token or "
                         f"${prefix.upper()}_INFLUX_TOKEN")

    source = Instance(options.src_url, options.src_org, options.src_token)
    destination = Instance(options.dst_url, options.dst_org, options.dst_token)
    with InfluxDBClient(url=source.url, token=source.token, org=source.org,
                        timeout=TIMEOUT_MS) as src_client, \
         InfluxDBClient(url=destination.url, token=destination.token,
                        org=destination.org,
                        timeout=TIMEOUT_MS) as dst_client:
        copier = BucketCopier(src_client, dst_client, source, destination,
                              options.dst_host_from_src or destination.url,
                              timedelta(hours=options.window_hours),
                              options.dry_run)
        results: list[bool] = []
        for name in dict.fromkeys(options.buckets):
            try:
                results.append(copier.copy(name))
            except ApiException as error:
                print(f"'{name}' failed: {error.status} {error.reason}\n"
                      f"{error.body}")
                results.append(False)
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
