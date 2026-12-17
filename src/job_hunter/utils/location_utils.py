"""Where the user looks for work."""
from dataclasses import dataclass

HUNGARY_NAMES = ("hungary", "magyarország")


@dataclass(frozen=True)
class Location:
    city: str  # empty: the whole country
    country: str

    @property
    def label(self) -> str:
        return f"{self.city}, {self.country}" if self.city else self.country

    @property
    def is_hungary(self) -> bool:
        return self.country.casefold() in HUNGARY_NAMES
