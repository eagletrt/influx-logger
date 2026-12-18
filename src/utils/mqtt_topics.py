"""
Exposes the MQTT topic helpers generated in the telemetry-mqtt-topics submodule.

The submodule directory name contains hyphens, so it cannot be imported with a
regular import statement: the generated ``inc/topics.py`` is loaded from its
file path and exposed as ``topics``.
"""

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

TOPICS_PATH: Path = (Path(__file__).resolve().parents[2] /
                     "telemetry-mqtt-topics" / "inc" / "topics.py")
'''Path of the generated Python topics file inside the submodule.'''

MODULE_NAME: str = "mqtt_topics"
'''Name under which the generated topics module is registered.'''

ANY: str = "+"
'''MQTT single-level wildcard.'''


def _load_topics() -> ModuleType:
    '''
    Loads the generated topics module from the telemetry-mqtt-topics submodule.
    Returns:
        ModuleType: The loaded topics module.
    Raises:
        ImportError: If the submodule has not been checked out.
    '''
    if MODULE_NAME in sys.modules:
        return sys.modules[MODULE_NAME]
    if not TOPICS_PATH.is_file():
        raise ImportError(
            f"MQTT topics not found at '{TOPICS_PATH}'. "
            "Run 'git submodule update --init' to fetch telemetry-mqtt-topics."
        )
    spec = spec_from_file_location(MODULE_NAME, TOPICS_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load MQTT topics from '{TOPICS_PATH}'")
    module = module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    # Avoid writing __pycache__ inside the submodule, leaving it dirty.
    dont_write_bytecode: bool = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = dont_write_bytecode
    return module


topics: ModuleType = _load_topics()
'''Generated MQTT topics module (get_topic_* helpers, Topic and Role enums).'''


def data_network_topic(vehicle_id: str, device_id: str) -> str:
    '''
    Builds the topic matching data messages of every network of a device,
    i.e. <vehicleId>/<deviceId>/data/+ (no generated helper covers it).
    Args:
        vehicle_id (str): The vehicle ID, or a wildcard.
        device_id (str): The device ID, or a wildcard.
    Returns:
        str: The data topic with a wildcard on the network level.
    '''
    return f"{topics.get_topic_data(vehicle_id, device_id)}/{ANY}"


__all__ = ["ANY", "topics", "data_network_topic"]
