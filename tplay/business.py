"""Business types of the Talio Enterprise Suite, and the words and zone ideas that go with each."""

# key -> (name, one place, several places, zone ideas)
TYPES = {
    "hotel": ("Hotel", "outlet", "outlets",
              ["Lobby", "Restaurant", "Pool", "Bar", "Spa", "Gym", "Corridors", "Lift"]),
    "business": ("Business", "site", "sites",
                 ["Reception", "Office", "Meeting rooms", "Canteen", "Lounge", "Waiting area"]),
    "retail": ("Retail Shop", "store", "stores",
               ["Shop floor", "Entrance", "Checkout", "Fitting rooms", "Stockroom"]),
    "restaurant": ("Restaurant / Bar", "venue", "venues",
                   ["Dining room", "Bar", "Terrace", "Private room", "Restrooms"]),
    "spa": ("Spa", "location", "locations",
            ["Reception", "Treatment rooms", "Relaxation lounge", "Sauna and steam", "Changing rooms"]),
    "fitness": ("Fitness & Gym", "club", "clubs",
                ["Gym floor", "Studio", "Spin room", "Changing rooms", "Reception"]),
    "other": ("Other Service", "location", "locations",
              ["Reception", "Waiting area", "Main room"]),
}
DEFAULT = "other"


def info(kind):
    return TYPES.get(kind) or TYPES[DEFAULT]


def name(kind):
    return info(kind)[0]


def place(kind, plural=False, capital=False):
    """"outlet" / "outlets" / "Outlet" for a hotel, "store" for a retail shop, …"""
    word = info(kind)[2 if plural else 1]
    return word[:1].upper() + word[1:] if capital else word


def zone_ideas(kind):
    return list(info(kind)[3])
