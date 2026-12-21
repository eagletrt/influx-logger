"""
Utility classes for interacting with the Library repositories 
to check commit existence and download protobuf descriptors.
"""

import json
import os
from abc import ABC, abstractmethod

# pylint: disable=no-name-in-module
from requests import get

from src.parser.catalog import Catalog
from src.utils.logger_utils import logger


class LibManager(ABC):
    '''
    A utility class for interacting with the CAN and GPS repositories
    to check commit existence and download protobuf descriptors.
    '''
    CACHE_DIR: str = "cache"
    '''Base cache directory used for storing .proto files and descriptor sets.'''
    TOKEN: str = None
    '''GitHub personal access token used for authentication, if any.'''
    CATALOG_URL: str = None
    '''URL to the raw catalog.json of the library, None if it has none.'''
    CATALOG_FILENAME: str = "catalog.json"
    '''Filename used to cache the catalog of a library version.'''

    @staticmethod
    def proto_cache_path(proto_path: str) -> str:
        """Map a repository proto path to its path beneath a version cache."""
        cache_path = proto_path
        if not cache_path.endswith(".proto"):
            cache_path += ".proto"
        if cache_path.startswith("proto/"):
            cache_path = cache_path.removeprefix("proto/")
        return cache_path

    @staticmethod
    def check(commit_hash: str,
              urls: str | list[str],
              token: str = None) -> bool:
        '''
        Checks if a given commit hash exists in the repository.
        Args:
            commit_hash (str): The commit hash to check.
            urls (str|list[str]): The URL or list of URLs to check.
            token (str): The GitHub personal access token for authentication.
        Returns:
            bool: True if the commit exists, False otherwise.
        '''
        headers: json = {}
        # If a GitHub token is provided, include it in the request headers for authentication
        if token and token != "":
            headers: json = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            }
        # Check the existence of the commit hash in the CAN repository
        # by sending a GET request to the commit URLs
        for repo_url in urls if isinstance(urls, list) else [urls]:
            check_url = repo_url.replace("hash", commit_hash)
            try:
                resp = get(check_url, headers=headers, timeout=10)
                logger.info("protobuf_manager: url: %s, headers: %s",
                            check_url, headers)
                if resp.ok:
                    return True
                # If the request fails, log a warning with the status code and response text
                logger.warning(
                    "protobuf_manager: Request to %s failed with status code %s: %s",
                    check_url, resp.status_code, resp.text)
            except Exception as e:  # pylint: disable=broad-exception-caught
                logger.error(
                    "protobuf_manager: " \
                    "Failed to check commit existence for hash '%s' at URL '%s'",
                    commit_hash,
                    check_url
                )
                logger.error("protobuf_manager: %s", e)
        return False

    @staticmethod
    @abstractmethod
    def check_commit_existence(commit_hash: str) -> bool:
        '''
        Checks if a given commit hash exists in the repository.
        Args:
            commit_hash (str): The commit hash to check.
        Returns:
            bool: True if the commit exists, False otherwise.
        '''
        raise NotImplementedError(
            "Subclasses must implement the check_commit_existence method.")

    @staticmethod
    def download(  # pylint: disable=too-many-locals
            commit_hash: str,
            network: str,
            in_url: str | list[str],
            cache: str,
            token: str = None) -> bool:
        '''
        Downloads the protobuf descriptor for a given commit hash and network from the repository.
        Args:
            commit_hash (str): The commit hash for which to download the protobuf descriptor
            network (str): The network for which to download the protobuf descriptor
            url (str|list[str]): URL or list of URLs from which to download the protobuf descriptor
            cache (str): Path to the cache directory where the downloaded proto file will be stored
            token (str): The GitHub personal access token for authentication
        Returns:
            bool: True if the download is successful, False otherwise
        '''
        headers: json = {}
        # If a GitHub token is provided, include it in the request headers for authentication
        if token and token != "":
            headers: json = {
                "Authorization": f"Bearer {token}",
            }
        # Directory in the cache where the .proto file for the specified commit hash will be stored
        version_dir: str = os.path.join(cache, commit_hash)
        # List of URLs to check for the protobuf descriptor
        urls: list[str] = []
        # If in_url is a list, use it directly; if it's a string, convert it to a list
        if isinstance(in_url, list):
            urls = in_url
        elif isinstance(in_url, str):
            urls.append(in_url)
        resp = None
        for url_sample in urls:
            try:
                remote_proto_path = network.removesuffix(".proto")
                url: str = url_sample.replace("hash", commit_hash).replace(
                    "network", remote_proto_path)
                logger.info("protobuf_manager: URL: %s", url)
                resp = get(url, headers=headers, timeout=10)
                if resp and resp.ok:
                    break
            except Exception:  # pylint: disable=broad-exception-caught
                logger.error(
                    "protobuf_manager: "
                    "Error while downloading proto for network '%s' (version %s)",
                    network, commit_hash)
        if not resp or not resp.ok:
            logger.warning(
                "protobuf_manager: Proto for network '%s' (version %s) not downloaded: %s.",
                network, commit_hash,
                str(resp.status_code) if resp else 'No response')

            return False
        try:
            proto_dir: str = LibManager.create_cache_directories(
                cache, version_dir)
            proto_file = os.path.join(proto_dir,
                                      LibManager.proto_cache_path(network))
            os.makedirs(os.path.dirname(proto_file), exist_ok=True)
            with open(proto_file, "w", encoding="utf-8") as fh:
                fh.write(resp.text)
            return True
        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.error(
                "protobuf_manager: "
                "Failed to save downloaded proto for network '%s' (version %s)",
                network, commit_hash)
            logger.error("Exception %s: %s", type(e).__name__, e)
            return False
        return False

    @staticmethod
    def create_cache_directories(cache, version_dir) -> str:
        """
        Creates the necessary cache directories for
        storing .proto files and descriptor sets.
        Args:
            cache (str): Path to the cache directory.
            version_dir (str): Path to the version-specific directory within the cache.
        Returns:
            str: Path to the proto directory where .proto files will be stored.
        """
        if not os.path.exists(LibManager.CACHE_DIR):
            os.makedirs(LibManager.CACHE_DIR)
        if not os.path.exists(cache):
            os.makedirs(cache)
        if not os.path.exists(version_dir):
            os.makedirs(version_dir)
        proto_dir = os.path.join(version_dir, "proto")
        if not os.path.exists(proto_dir):
            os.makedirs(proto_dir)
        return proto_dir

    @staticmethod
    @abstractmethod
    def download_proto_version(commit_hash: str, network: str) -> bool:
        '''
        Downloads the protobuf descriptor for a given commit hash and network from the repository.
        Args:
            commit_hash (str): The commit hash for which to download the protobuf descriptor.
            network (str): The network for which to download the protobuf descriptor.
        Returns:
            bool: True if the download is successful, False otherwise.
        '''
        raise NotImplementedError(
            "Subclasses must implement the download_proto_version method.")

    @classmethod
    def catalog_path(cls, commit_hash: str) -> str:
        """Return the cached catalog path for a library version."""
        return os.path.join(cls.CACHE_DIR, commit_hash,
                            LibManager.CATALOG_FILENAME)

    @classmethod
    def download_catalog(cls, commit_hash: str) -> bool:
        '''
        Downloads the catalog of the given library commit and caches it.
        The catalog is cached only if it is valid JSON.
        Args:
            commit_hash (str): The library commit hash.
        Returns:
            bool: True if the catalog has been downloaded and cached.
        '''
        if not cls.CATALOG_URL:
            return False
        headers: json = {}
        if cls.TOKEN:
            headers = {"Authorization": f"Bearer {cls.TOKEN}"}
        try:
            url = cls.CATALOG_URL.replace("hash", commit_hash)
            logger.info("protobuf_manager: URL: %s", url)
            response = get(url, headers=headers, timeout=10)
            if not response.ok:
                logger.warning(
                    "protobuf_manager: Catalog for version %s not downloaded: %s",
                    commit_hash, response.status_code)
                return False
            json.loads(response.text)
            catalog_file = cls.catalog_path(commit_hash)
            os.makedirs(os.path.dirname(catalog_file), exist_ok=True)
            with open(catalog_file, "w", encoding="utf-8") as fh:
                fh.write(response.text)
            return True
        except Exception as e:  # pylint: disable=broad-exception-caught
            logger.warning(
                "protobuf_manager: Failed to download catalog for version %s: %s",
                commit_hash, e)
            return False

    @classmethod
    def load_catalog(cls, commit_hash: str) -> dict | None:
        """Load a cached catalog, if one is available and valid."""
        catalog_file = cls.catalog_path(commit_hash)
        try:
            with open(catalog_file, encoding="utf-8") as fh:
                catalog = json.load(fh)
            if isinstance(catalog, dict):
                return catalog
            logger.warning("protobuf_manager: Invalid catalog in %s",
                           catalog_file)
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("protobuf_manager: Failed to load catalog '%s': %s",
                           catalog_file, e)
        return None

    @classmethod
    def get_catalog(cls, commit_hash: str) -> Catalog | None:
        '''
        Returns the catalog of a library version.
        The cached catalog is used if valid, otherwise it is downloaded.
        Args:
            commit_hash (str): The library commit hash.
        Returns:
            Catalog | None: The catalog, None if it is not available or invalid.
        '''
        if not cls.CATALOG_URL:
            return None
        raw = cls.load_catalog(commit_hash)
        if raw is None and cls.download_catalog(commit_hash):
            raw = cls.load_catalog(commit_hash)
        if raw is None:
            return None
        try:
            return cls._parse_catalog(raw)
        except (AttributeError, KeyError, TypeError) as e:
            logger.warning(
                "protobuf_manager: Unexpected catalog format for version %s: %s",
                commit_hash, e)
            return None

    @classmethod
    def _parse_catalog(cls, raw: dict) -> Catalog:
        '''
        Builds the Catalog from the content of a catalog.json.
        Libraries with a catalog override it according to their format.
        Args:
            raw (dict): The content of the catalog.json.
        Returns:
            Catalog: The standard names described by the catalog,
                none for a library without a catalog format.
        '''
        del raw
        return Catalog({})


class LibcanManager(LibManager):
    '''
    A utility class for interacting with the CAN repository to 
    check commit existence and download protobuf descriptors.
    '''

    TOKEN: str = None
    '''GitHub personal access token used for authentication when accessing the CAN repository.'''
    CAN_COMMIT_URL: str = "https://api.github.com/repos/eagletrt/can/commits/hash"
    '''URL to the commit page in the can repository'''
    LIBCAN_COMMIT_URL: str = CAN_COMMIT_URL.replace("can", "libcan-sw")
    '''URL to the commit page in the libcan-sw repository'''
    CAN_COMMIT_URLS: list[str] = [
        CAN_COMMIT_URL,
        LIBCAN_COMMIT_URL,
    ]
    '''URLs to the commit pages in the can and libcan-sw repositories'''

    CAN_PROTO_URL: str = "https://raw.githubusercontent.com" \
    "/eagletrt/can/hash/proto/network/network.proto"
    '''URL to the raw .proto file in the can repository'''
    LIBCAN_PROTO_URL: str = CAN_PROTO_URL.replace("can", "libcan-sw")
    '''URL to the raw .proto file in the libcan-sw repository'''
    CAN_PROTO_URLS: list[str] = [
        CAN_PROTO_URL,
        LIBCAN_PROTO_URL,
    ]
    '''URLs to the raw .proto files in the can and libcan-sw repositories'''

    CATALOG_URL: str = "https://raw.githubusercontent.com" \
    "/eagletrt/libcan-sw/hash/catalog.json"
    '''URL to the field catalog in the libcan-sw repository'''

    CACHE_DIR: str = os.path.join(LibManager.CACHE_DIR, "can")
    '''Cache directory used for storing .proto files and descriptor sets for CAN.'''

    @staticmethod
    def check_commit_existence(commit_hash: str) -> bool:
        '''
        Checks if a given commit hash exists in the CAN repository.
        Args:
            commit_hash (str): The commit hash to check.
        Returns:
            bool: True if the commit exists, False otherwise.
        '''
        return LibManager.check(commit_hash,
                                LibcanManager.CAN_COMMIT_URLS,
                                token=LibcanManager.TOKEN)

    @staticmethod
    def download_proto_version(commit_hash: str, network: str) -> bool:
        '''
        Downloads the protobuf descriptor for a given 
        commit hash and network from the CAN repository.
        Args:
            commit_hash (str): The commit hash for which to download the protobuf descriptor.
            network (str): The network for which to download the protobuf descriptor.
        Returns:
            bool: True if the download is successful, False otherwise.
        '''
        return LibManager.download(commit_hash,
                                   network,
                                   LibcanManager.CAN_PROTO_URLS,
                                   cache=LibcanManager.CACHE_DIR,
                                   token=LibcanManager.TOKEN)

    @classmethod
    def _parse_catalog(cls, raw: dict) -> Catalog:
        '''
        Builds the Catalog from the libcan catalog.json:
        networks[].messages[].fields[] -> (network, message) -> {field: name}.
        Args:
            raw (dict): The content of the catalog.json.
        Returns:
            Catalog: The standard names described by the catalog.
        '''
        return Catalog({
            (network["name"], message["name"]): {
                LibcanManager._saved_field_name(field): field["standard_name"]
                for field in message["fields"] if field.get("standard_name")
            }
            for network in raw["networks"]
            for message in network["messages"]
        })

    @staticmethod
    def _saved_field_name(field: dict) -> str:
        """
        Return the name a catalog field is saved with. Multiplexed fields are
        nested in the proto, so they are saved as <selector>_mux<value>_<name>.
        """
        mux = field.get("mux")
        if mux:
            return f"{mux['selector']}_mux{mux['value']}_{field['name']}"
        return field["name"]


class LibgpsManager(LibManager):
    '''
    A utility class for interacting with the GPS repository to check commit existence.
    '''
    GPS_COMMIT_URL: str = "https://api.github.com" \
        "/repos/eagletrt/gpslib/commits/hash"
    '''URL to the commit page in the gps repository'''
    GPS_PROTO_URL: str = "https://raw.githubusercontent.com" \
        "/eagletrt/gpslib/hash/network.proto"
    '''URL to the raw .proto file in the gps repository'''
    CATALOG_URL: str = "https://raw.githubusercontent.com" \
        "/eagletrt/gpslib/hash/catalog.json"
    '''URL to the field catalog in the gps repository'''
    NETWORK: str = "gps"
    '''Name of the network the GPS messages are published on.'''

    CACHE_DIR: str = os.path.join(LibManager.CACHE_DIR, "gps")
    '''Cache directory used for storing .proto files and descriptor sets for GPS.'''

    @classmethod
    def _parse_catalog(cls, raw: dict) -> Catalog:
        '''
        Builds the Catalog from the gpslib catalog.json:
        messages[].pack_field + fields[] -> ("gps", pack field) -> {field: name},
        antennas[] -> {antenna name: category}.
        Standard names may contain the antenna placeholder.
        Args:
            raw (dict): The content of the catalog.json.
        Returns:
            Catalog: The standard names described by the catalog.
        '''
        names = {
            (cls.NETWORK, message["pack_field"]): {
                field["name"]: field["standard_name"]
                for field in message["fields"] if field.get("standard_name")
            }
            for message in raw["messages"]
        }
        antennas = {
            antenna["name"]: antenna["category"]
            for antenna in raw.get("antennas", [])
        }
        return Catalog(names, antennas)

    @staticmethod
    def check_commit_existence(commit_hash: str) -> bool:
        '''
        Checks if a given commit hash exists in the GPS repository.
        Args:
            commit_hash (str): The commit hash to check.
        Returns:
            bool: True if the commit exists, False otherwise.
        '''
        return LibManager.check(commit_hash, LibgpsManager.GPS_COMMIT_URL)

    @staticmethod
    def download_proto_version(commit_hash: str, network: str) -> bool:
        '''
        Downloads the protobuf descriptor for a given 
        commit hash and network from the GPS repository.
        Args:
            commit_hash (str): The commit hash for which to download the protobuf descriptor.
            network (str): The network for which to download the protobuf descriptor.
        Returns:
            bool: True if the download is successful, False otherwise.
        '''
        logger.info(
            "protobuf_manager: Downloading GPS proto for network '%s' (version %s),",
            network, commit_hash)
        return LibManager.download(commit_hash,
                                   network,
                                   LibgpsManager.GPS_PROTO_URL,
                                   cache=LibgpsManager.CACHE_DIR)


class LibSerializersManager(LibManager):
    '''
    A utility class for interacting with the Serializers repository to check commit existence.
    '''
    SERIALIZERS_COMMIT_URL: str = "https://api.github.com" \
            "/repos/eagletrt/telemetry-serializers/commits/hash"
    '''URL to the commit page in the serializers repository'''
    SERIALIZERS_PROTO_URL: str = "https://raw.githubusercontent.com" \
        "/eagletrt/telemetry-serializers/hash/network.proto"
    '''URL to the raw .proto file in the serializers repository'''

    TELEMETRY_STATUS_PROTO_PATH: str = "proto/telemetry/status.proto"
    '''Repository path to the telemetry status proto.'''

    CACHE_DIR: str = os.path.join(LibManager.CACHE_DIR, "serializers")
    '''Cache directory used for storing .proto files and descriptor sets for Serializers.'''

    @staticmethod
    def check_commit_existence(commit_hash: str) -> bool:
        '''
        Checks if a given commit hash exists in the Seralizers repository.
        Args:
            commit_hash (str): The commit hash to check.
        Returns:
            bool: True if the commit exists, False otherwise.
        '''
        return LibManager.check(commit_hash,
                                LibSerializersManager.SERIALIZERS_COMMIT_URL)

    @staticmethod
    def download_proto_version(commit_hash: str, network: str) -> bool:
        '''
        Downloads the protobuf descriptor for a given 
        commit hash and network from the Seralizers repository.
        Args:
            commit_hash (str): The commit hash for which to download the protobuf descriptor.
            network (str): The network for which to download the protobuf descriptor.
        Returns:
            bool: True if the download is successful, False otherwise.
        '''
        logger.info(
            "protobuf_manager: Downloading Serializers proto for network '%s' (version %s),",
            network, commit_hash)
        return LibManager.download(commit_hash,
                                   network,
                                   LibSerializersManager.SERIALIZERS_PROTO_URL,
                                   cache=LibSerializersManager.CACHE_DIR)
