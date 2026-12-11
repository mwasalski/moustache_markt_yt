"""Reference data shared by every domain: people's names, e-mail domains, New England cities.

Accented names (José, Zoë) are intentional: they surface encoding bugs (cp1252 vs UTF-8).
"""

from __future__ import annotations

from dataclasses import dataclass

MALE_FIRST_NAMES = (
    "James",
    "Michael",
    "Robert",
    "John",
    "David",
    "William",
    "Richard",
    "Joseph",
    "Thomas",
    "Christopher",
    "Daniel",
    "Matthew",
    "Anthony",
    "Mark",
    "Steven",
    "Andrew",
    "Kevin",
    "Brian",
    "José",
    "Andrés",
)
FEMALE_FIRST_NAMES = (
    "Mary",
    "Patricia",
    "Jennifer",
    "Linda",
    "Elizabeth",
    "Barbara",
    "Susan",
    "Jessica",
    "Sarah",
    "Karen",
    "Emily",
    "Ashley",
    "Michelle",
    "Amanda",
    "Megan",
    "Rachel",
    "María",
    "Sofía",
    "Zoë",
    "Renée",
)
SURNAMES = (
    "Smith",
    "Johnson",
    "Williams",
    "Brown",
    "Jones",
    "Garcia",
    "Miller",
    "Davis",
    "Rodriguez",
    "Martinez",
    "Hernández",
    "López",
    "González",
    "Wilson",
    "Anderson",
    "Thomas",
    "Taylor",
    "Moore",
    "Jackson",
    "Martin",
    "Lee",
    "Pérez",
    "Thompson",
    "White",
    "Sullivan",
    "O'Brien",
    "Murphy",
    "Nguyen",
    "Peña",
    "Muñoz",
)
EMAIL_DOMAINS = (
    ("gmail.com", 0.40),
    ("yahoo.com", 0.14),
    ("icloud.com", 0.10),
    ("outlook.com", 0.10),
    ("hotmail.com", 0.08),
    ("comcast.net", 0.08),
    ("aol.com", 0.04),
    ("verizon.net", 0.03),
    ("me.com", 0.03),
)
AREA_CODES = (
    "617",
    "508",
    "781",
    "978",
    "413",
    "401",
    "860",
    "203",
    "475",
    "603",
    "207",
    "802",
)


@dataclass(frozen=True)
class City:
    name: str
    state: str
    zip_prefix: (
        str  # first three digits of the ZIP code - New England ZIPs start with 0
    )
    latitude: float
    longitude: float
    weight: float  # relative share of customers


CITIES = (
    City("Boston", "MA", "021", 42.3601, -71.0589, 1.86),
    City("Worcester", "MA", "016", 42.2626, -71.8023, 0.60),
    City("Providence", "RI", "029", 41.8240, -71.4128, 0.55),
    City("Hartford", "CT", "061", 41.7658, -72.6734, 0.50),
    City("Springfield", "MA", "011", 42.1015, -72.5898, 0.45),
    City("New Haven", "CT", "065", 41.3083, -72.9279, 0.45),
    City("Bridgeport", "CT", "066", 41.1792, -73.1894, 0.42),
    City("Stamford", "CT", "069", 41.0534, -73.5387, 0.40),
    City("Manchester", "NH", "031", 42.9956, -71.4548, 0.35),
    City("Cambridge", "MA", "021", 42.3736, -71.1097, 0.33),
    City("Lowell", "MA", "018", 42.6334, -71.3162, 0.32),
    City("Brockton", "MA", "023", 42.0834, -71.0184, 0.30),
    City("Nashua", "NH", "030", 42.7654, -71.4676, 0.30),
    City("Quincy", "MA", "021", 42.2529, -71.0023, 0.28),
    City("New Bedford", "MA", "027", 41.6362, -70.9342, 0.28),
    City("Portland", "ME", "041", 43.6591, -70.2568, 0.25),
    City("Waterbury", "CT", "067", 41.5582, -73.0515, 0.25),
    City("Framingham", "MA", "017", 42.2793, -71.4162, 0.22),
    City("Warwick", "RI", "028", 41.7001, -71.4162, 0.22),
    City("Norwalk", "CT", "068", 41.1177, -73.4082, 0.20),
    City("Portsmouth", "NH", "038", 43.0718, -70.7626, 0.15),
    City("Burlington", "VT", "054", 44.4759, -73.2121, 0.15),
    City("Concord", "NH", "033", 43.2081, -71.5376, 0.13),
    City("Pittsfield", "MA", "012", 42.4501, -73.2454, 0.10),
    City("Hyannis", "MA", "026", 41.6525, -70.2881, 0.10),
    City("Bangor", "ME", "044", 44.8012, -68.7778, 0.10),
)
CITY_BY_NAME = {city.name: city for city in CITIES}
