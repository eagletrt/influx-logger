"""
Lookup of the standard names of the signals described by a library catalog.
"""

ANTENNA_PLACEHOLDER: str = "{antenna}"
'''Placeholder used by the gpslib catalog for the antenna category.'''


class Catalog:
    '''
    Standard names of the signals of one library version, as described by
    the catalog.json in the root of the library repository.

    Attributes:
        names (dict[tuple[str, str], dict[str, str]]): Lowercase
            (network, message) -> {signal: standard name}. A standard name
            may contain ANTENNA_PLACEHOLDER.
        antennas (dict[str, str]): Antenna name -> antenna category,
            used to resolve ANTENNA_PLACEHOLDER.
    '''

    def __init__(self,
                 names: dict[tuple[str, str], dict[str, str]],
                 antennas: dict[str, str] | None = None) -> None:
        self.names: dict[tuple[str, str], dict[str, str]] = {
            (network.lower(), message.lower()): signals
            for (network, message), signals in names.items()
        }
        '''Lowercase (network, message) -> {signal: standard name}'''
        self.antennas: dict[str, str] = antennas or {}
        '''Antenna name -> antenna category'''

    def standard_name(self,
                      network: str,
                      message: str,
                      signal: str,
                      antenna: str | None = None) -> str | None:
        '''
        Returns the standard name of a signal.
        Args:
            network (str): The network the message belongs to.
            message (str): The name of the message.
            signal (str): The name of the signal, as saved by the parser
                (multiplexed signals are flattened as
                <selector>_mux<value>_<name>).
            antenna (str | None): The antenna that produced the message,
                if any (e.g. "ANTENNA_MAIN").
        Returns:
            str | None: The standard name, or None if the signal has no
                standard name or the name cannot be fully resolved.
        '''
        template = self.names.get((network.lower(), message.lower()),
                                  {}).get(signal)
        if not template:
            return None
        if ANTENNA_PLACEHOLDER not in template:
            return template
        category = self.antennas.get(antenna) if antenna else None
        if not category:
            return None
        return template.replace(ANTENNA_PLACEHOLDER, category)

    def __len__(self) -> int:
        return sum(len(signals) for signals in self.names.values())


__all__ = ["Catalog", "ANTENNA_PLACEHOLDER"]
