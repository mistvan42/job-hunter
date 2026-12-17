"""Where the user looks for work, checked against an offline list of places (the city is sent nowhere)."""
from dataclasses import dataclass
from functools import cache

from geonamescache import GeonamesCache

SMALLEST_CITY_POPULATION = 500


@dataclass(frozen=True)
class Location:
    city: str  # empty: the whole country
    country: str

    @property
    def label(self) -> str:
        return f"{self.city}, {self.country}" if self.city else self.country

    @property
    def is_hungary(self) -> bool:
        return self.country == "Hungary"


@cache
def countries() -> dict[str, str]:
    """Country code -> name."""
    return {code: country["name"] for code, country in GeonamesCache().get_countries().items()}


@cache
def countries_by_city() -> dict[str, frozenset[str]]:
    """Every known spelling of a city, casefolded -> the countries that have one."""
    found: dict[str, set[str]] = {}
    for city in GeonamesCache(min_city_population=SMALLEST_CITY_POPULATION).get_cities().values():
        for name in (city["name"], *city["alternatenames"]):
            found.setdefault(name.casefold(), set()).add(countries()[city["countrycode"]])
    return {name: frozenset(names) for name, names in found.items()}


def parse_location(city: str, country: str) -> Location:
    """What the user typed as a Location; raises ValueError, saying why, for a place that does not exist."""
    city, typed = city.strip(), country.strip()
    if not typed:
        raise ValueError("The location needs a country.")
    name = next((n for n in countries().values() if n.casefold() == typed.casefold()), None)
    if not name:
        raise ValueError(f"Unknown country: {typed}. Pick one from the suggestions.")
    if city and name not in (found := countries_by_city().get(city.casefold(), frozenset())):
        hint = f"Found in: {', '.join(sorted(found))}." if found else "Check the spelling, or leave the city empty to search the whole country."
        raise ValueError(f"No {city} in {name}. {hint}")
    return Location(city=city, country=name)
