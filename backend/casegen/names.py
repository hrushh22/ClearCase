"""Invented names. Phone numbers use the 555-01xx fiction range and email domains are RFC 2606 example domains."""
from __future__ import annotations

FIRST_F = ["Maya", "Elena", "Priya", "Grace", "Sofia", "Amara", "Leila", "Nora", "Ines", "Hana", "Talia", "Rosa",
           "Keiko", "Zara", "Lucia", "Imani", "Freya", "Anya", "Celeste", "Mireille"]
FIRST_M = ["Daniel", "Marcus", "Tomas", "Rafael", "Owen", "Kofi", "Arjun", "Mateo", "Elias", "Jonah", "Kenji", "Idris",
           "Felix", "Andre", "Luca", "Samir", "Theo", "Dmitri", "Nikhil", "Callum"]
LAST = ["Alvarado", "Brannigan", "Castell", "Dorsey", "Ekwueme", "Farrow", "Galloway", "Hartigan", "Iverson", "Jansen",
        "Kaminski", "Lachance", "Mendel", "Navarro", "Oduya", "Pemberton", "Quaid", "Rasmussen", "Sandoval", "Tremaine",
        "Underhill", "Vasquez", "Whitcombe", "Yarborough", "Zielinski", "Ashby", "Bellamy", "Coulter", "Delgado", "Esposito"]

# provider surnames: distinctive, never an English word or a common substring
DOCTOR_LAST = ["Varga", "Okafor", "Lindqvist", "Castellano", "Nakamura", "Petrakis", "Adeyemi", "Moravec", "Quintero",
               "Halvorsen", "Kowalczyk", "Oyelaran", "Fairbairn", "Ishikawa", "Rostova", "Ferreira", "Szabados", "Achterberg"]

# first word of every provider name: 5+ letters and distinctive, so ClearCase can match documents to providers
PLACE = ["Ambervale", "Brightmoor", "Copperline", "Dunmore", "Elderglen", "Fernhollow", "Glenhaven", "Harrowgate",
         "Ivybrook", "Kestrel", "Larkspur", "Marlowe", "Northwind", "Oakridge", "Pinecrest", "Ravenwood", "Stonemere",
         "Thornbury", "Valemont", "Wrenfield", "Yarrowby", "Bayfront", "Cedarholm", "Halcyon"]

# the remaining words of each provider name are generic (see agents/share_policy.GENERIC)
PROVIDER_KIND = {
    "er": "Medical Center", "ortho": "Orthopedic Associates", "imaging": "Imaging", "pt": "Physical Therapy",
    "chiro": "Chiropractic", "urgent": "Medical Group", "pcp": "Family Medicine",
}

INSURERS = ["Harborline Mutual Insurance", "Ironwood Casualty Company", "Silverkey Indemnity", "Tidemark Insurance Group",
            "Lanternfield Mutual", "Graystone Casualty"]
HEALTH_PLANS = ["Cobaltcare Health Plan", "Verdant Health Plan", "Lumenshield Health", "Bluehaven Health Plan"]
EMPLOYERS = [("Calder Freight Logistics", "dispatcher"), ("Brightside Dental Studio", "dental hygienist"),
             ("Port Calder Unified School District", "teacher's aide"), ("Maple and Rye Bakery", "shift supervisor"),
             ("Northbank Credit Union", "member services representative"), ("Quayside Hardware", "warehouse associate"),
             ("Tessera Software", "QA analyst"), ("Saltmarsh Landscaping", "crew lead")]
STORES = ["Copperline Market", "Hollis Home Supply", "Freshway Grocers", "Ardent Fitness Club"]
DEFENSE_FIRMS = ["Ashgrove and Pell LLP", "Morrow Kittredge LLP", "Benning Saye LLP"]
STREETS = ["Harbor Avenue", "Linden Street", "Calder Boulevard", "Wexford Road", "Quarry Lane", "Mill Pond Road",
           "Seaview Drive", "Juniper Court", "Oriole Way", "Granary Street", "Bell Tower Road", "Fennel Avenue"]
INTERSECTIONS = [("Harbor Avenue", "Fifth Street"), ("Calder Boulevard", "Mill Pond Road"), ("Wexford Road", "Linden Street"),
                 ("Seaview Drive", "Granary Street"), ("Quarry Lane", "Bell Tower Road")]
VEHICLES = ["2019 Honda Civic", "2021 Toyota RAV4", "2017 Ford Fusion", "2020 Subaru Outback", "2018 Nissan Altima",
            "2022 Hyundai Tucson", "2016 Chevrolet Malibu", "2023 Kia Sportage"]
TRUCKS = ["2020 Ford F-150", "2018 Ram 1500", "2021 Chevrolet Silverado", "2019 GMC Sierra"]

CITY = "Port Calder"
COUNTY = "Calder County"
STATE = "CA"  # a fictional city; the state is only used in addresses
POLICE = "Port Calder Police Department"
COURT = "Superior Court of Calder County"
FIRM = "Ellery Whitlock Injury Law"
ATTORNEY = "Morgan Ellery"
PARALEGAL = "Dana Whitlock"
FIRM_DOMAIN = "example.com"
