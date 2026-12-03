"""Builds one fictional case: the Clio-shaped bundle, the documents and the gold answers, together.

Writing the bundle and the gold in one pass means every gold anchor is the exact text that was written
into a source. The wording follows a few rules so that only the planted issues are real issues:
dates written near "collision"/"incident" are the incident date, words like "missing" or "contradict"
appear only in planted sentences, and every recommended procedure is later performed unless the
`procedure_pending` plant says otherwise. `casegen.check` verifies these rules on every case.
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from . import names as N
from .layout import DocBuilder, page_text
from .profiles import STAGES, Profile

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


def seed_of(text: str) -> int:
    return int(hashlib.sha256(text.encode()).hexdigest()[:12], 16)


def iso(d: date) -> str:
    return d.isoformat()


def us(d: date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def longdate(d: date) -> str:
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def money(x: float) -> str:
    return f"${x:,.2f}"


def money0(x: float) -> str:
    return f"${x:,.0f}"


# injury catalog: body region -> diagnosis, ICD-10 (right/left), procedure, MRI study, MRI finding
INJURIES: dict[str, dict[str, Any]] = {
    "neck": {"dx": "cervical strain with C5-C6 disc protrusion", "icd": ("S13.4XXA", "S13.4XXA"), "short": "neck",
             "proc": "C5-C6 epidural steroid injection", "proc_kind": "injection", "study": "MRI of the cervical spine",
             "finding": "C5-C6 disc protrusion indenting the thecal sac without cord signal change"},
    "lower_back": {"dx": "lumbar sprain with L4-L5 disc herniation", "icd": ("S33.5XXA", "S33.5XXA"), "short": "low back",
                   "proc": "L4-L5 epidural steroid injection", "proc_kind": "injection", "study": "MRI of the lumbar spine",
                   "finding": "L4-L5 paracentral disc herniation abutting the traversing nerve root"},
    "shoulder": {"dx": "{side} shoulder superior labral tear", "icd": ("S43.431A", "S43.432A"), "short": "{side} shoulder",
                 "proc": "{side} shoulder arthroscopy with labral repair", "proc_kind": "arthroscopy",
                 "study": "MRI of the {side} shoulder", "finding": "superior labral tear extending to the biceps anchor"},
    "knee": {"dx": "{side} knee medial meniscus tear", "icd": ("S83.241A", "S83.242A"), "short": "{side} knee",
             "proc": "{side} knee arthroscopy with partial meniscectomy", "proc_kind": "arthroscopy",
             "study": "MRI of the {side} knee", "finding": "complex tear of the posterior horn of the medial meniscus"},
    "arm": {"dx": "{side} wrist distal radius fracture", "icd": ("S52.501A", "S52.502A"), "short": "{side} wrist",
            "proc": "open reduction and internal fixation surgery of the {side} wrist", "proc_kind": "surgery",
            "study": "x-ray of the {side} wrist", "finding": "displaced distal radius fracture"},
    "leg_foot": {"dx": "{side} ankle bimalleolar fracture", "icd": ("S82.841A", "S82.842A"), "short": "{side} ankle",
                 "proc": "open reduction and internal fixation surgery of the {side} ankle", "proc_kind": "surgery",
                 "study": "x-ray of the {side} ankle", "finding": "displaced bimalleolar fracture"},
    "head": {"dx": "concussion without loss of consciousness", "icd": ("S06.0X0A", "S06.0X0A"), "short": "head",
             "proc": None, "proc_kind": None, "study": "CT of the head", "finding": "no acute intracranial abnormality"},
}

# mechanism -> (injuries, the elective procedure's region, the acute fracture surgery's region or None)
MECHANISM = {
    "rear_end": (["neck", "lower_back"], "lower_back", None),
    "intersection": (["shoulder", "neck", "head"], "shoulder", None),
    "left_turn": (["knee", "arm"], "knee", "arm"),
    "premises": (["leg_foot", "lower_back"], "lower_back", "leg_foot"),
}

STAGE_MONTHS = {"Treatment": (7, 9), "Demand sent": (12, 14), "Negotiation": (15, 17), "Litigation": (19, 21)}
# days needed after discharge for each stage's events, and the longest treatment course (before any planted gap)
POST_DISCHARGE_DAYS = {"Treatment": 0, "Demand sent": 80, "Negotiation": 170, "Litigation": 300}
MAX_TREATMENT_DAYS, MAX_GAP_DAYS = 200, 215
CLIO_STAGES = ["Intake", "Treatment", "Demand", "Negotiation", "Litigation", "Trial", "Disbursement", "Closed"]
CLIO_STAGE_FOR = {"Treatment": "Treatment", "Demand sent": "Demand", "Negotiation": "Negotiation", "Litigation": "Litigation"}


@dataclass
class Person:
    first: str
    last: str
    female: bool

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}"

    @property
    def she(self) -> str:
        return "she" if self.female else "he"

    @property
    def her(self) -> str:  # possessive
        return "her" if self.female else "his"


@dataclass
class Provider:
    key: str
    name: str
    relationship: str
    doctor: str | None = None
    contact_id: str = ""
    doctor_id: str | None = None
    charges: list[tuple[date, float, str]] = field(default_factory=list)
    visits: list[date] = field(default_factory=list)
    records: bool = True
    in_tally: bool = True

    @property
    def token(self) -> str:
        return self.name.split()[0]

    @property
    def total(self) -> float:
        return round(sum(a for _, a, _ in self.charges), 2)


class Rec:
    """A written record (note, email, task...) and the gold anchors inside it."""

    def __init__(self, source_type: str, source_id: str, text: str):
        self.source_type, self.id, self.text = source_type, source_id, text
        self.anchors: dict[str, str] = {}

    def ref(self, key: str) -> dict[str, Any]:
        return {"source_type": self.source_type, "source_id": self.id, "page": None, "quote": self.anchors[key]}


class CaseWriter:
    def __init__(self, profile: Profile, anchor: date):
        self.p = profile
        self.rng = random.Random(seed_of(profile.case_id))
        self.today = anchor
        self.full = profile.size == "full"
        self.counts: dict[str, int] = {}
        self.contacts: list[dict] = []
        self.custom_fields: list[dict] = []
        self.notes: list[dict] = []
        self.comms: list[dict] = []
        self.tasks: list[dict] = []
        self.calendar: list[dict] = []
        self.expenses: list[dict] = []
        self.docs: list[DocBuilder] = []
        self.gold_facts: list[dict] = []
        self.contradictions: list[dict] = []
        self.gaps: list[dict] = []
        self.qa: list[dict] = []
        self.privileged: list[str] = []
        self.plants_written: list[str] = []

    # ------------------------------------------------------------------ ids and records

    def _id(self, kind: str) -> str:
        self.counts[kind] = self.counts.get(kind, 0) + 1
        return f"{kind}-{self.counts[kind]}"

    def _parts(self, parts: list) -> tuple[str, dict[str, str]]:
        anchors, out = {}, []
        for p in parts:
            if isinstance(p, tuple):
                key, text = p
                anchors[key] = text.strip().lstrip("- ").strip()
                out.append(text)
            else:
                out.append(p)
        text = ""
        for p in out:
            text += ("\n" if p.startswith("- ") or p.startswith("\n") else (" " if text else "")) + p.lstrip("\n")
        return text.strip(), anchors

    def note(self, day: date, subject: str, parts: list) -> Rec:
        detail, anchors = self._parts(parts)
        rec = Rec("note", self._id("note"), detail)
        rec.anchors = anchors
        self.notes.append({"id": rec.id, "subject": subject, "detail": detail, "date": iso(day), "created_at": None,
                           "updated_at": None})
        return rec

    def comm(self, day: date, kind: str, subject: str, parts: list, senders: list[dict], receivers: list[dict]) -> Rec:
        body, anchors = self._parts(parts)
        rec = Rec("communication", self._id("comm"), body)
        rec.anchors = anchors
        self.comms.append({"id": rec.id, "type": "PhoneCommunication" if kind == "phone" else "EmailCommunication",
                           "subject": subject, "body": body, "date": iso(day), "senders": senders, "receivers": receivers,
                           "updated_at": None})
        return rec

    def task(self, name: str, description: str, due: date, done: bool, sol: bool = False) -> Rec:
        rec = Rec("task", self._id("task"), name)
        rec.anchors["name"] = name
        self.tasks.append({"id": rec.id, "name": name, "description": description, "due_at": iso(due),
                           "status": "complete" if done else "pending", "statute_of_limitations": sol,
                           "assignee": N.PARALEGAL, "completed_at": iso(min(due, self.today)) if done else None,
                           "updated_at": None})
        return rec

    def event(self, day: date, summary: str, description: str = "", hour: int = 10) -> Rec:
        rec = Rec("calendar", self._id("cal"), summary)
        rec.anchors["summary"] = summary
        self.calendar.append({"id": rec.id, "summary": summary, "description": description,
                              "start_at": f"{iso(day)}T{hour:02d}:00:00-08:00", "end_at": f"{iso(day)}T{hour + 1:02d}:00:00-08:00",
                              "updated_at": None})
        return rec

    def expense(self, day: date, total: float, note: str) -> Rec:
        rec = Rec("expense", self._id("exp"), note)
        rec.anchors["note"] = f"Expense {money(total)} on {iso(day)}"  # the line ClearCase quotes for an expense entry
        self.expenses.append({"id": rec.id, "date": iso(day), "total": round(total, 2), "note": note})
        return rec

    def custom(self, name: str, field_type: str, value: Any) -> Rec:
        rec = Rec("custom_field", self._id("cf"), name)
        shown = money(value) if field_type == "currency" else str(value)
        rec.anchors["value"] = f"{name}: {shown}"
        self.custom_fields.append({"id": rec.id, "name": name, "field_type": field_type, "value": value})
        return rec

    def contact(self, name: str, kind: str, relationship: str, *, title=None, company=None, email=None, phone=None,
                address=None, dob=None, client=False) -> str:
        cid = self._id("contact")
        self.contacts.append({"id": cid, "name": name, "type": kind, "title": title, "company": company, "email": email,
                              "phone": phone, "address": address, "date_of_birth": dob, "avatar": None,
                              "relationship": relationship, "is_client": client})
        return cid

    def doc(self, name: str, folder: str, received: date, scan: bool = False, letterhead: list[str] | None = None) -> DocBuilder:
        received = min(received, self.today - timedelta(days=1))  # still-treating cases: records arrive by "today"
        b = DocBuilder(self._id("doc"), name, folder, f"{iso(received)}T17:00:00Z", scan=scan, letterhead=letterhead)
        self.docs.append(b)
        return b

    def doc_ref(self, d: DocBuilder, page: int, quote: str) -> dict[str, Any]:
        return {"source_type": "document", "source_id": d.doc_id, "page": page, "quote": quote}

    def fact(self, key: str, ftype: str, text: str, refs: list[dict], value: Any = None, entity: str | None = None) -> None:
        self.gold_facts.append({"id": key, "type": ftype, "text": text, "value": value, "entity": entity, "refs": refs})

    # ------------------------------------------------------------------ small helpers

    def phone(self) -> str:
        return f"(555) 01{self.rng.randint(0, 99):02d}-{self.rng.randint(1000, 9999)}"

    def street(self) -> str:
        return f"{self.rng.randint(100, 9899)} {self.rng.choice(N.STREETS)}, {N.CITY}, {N.STATE} 9{self.rng.randint(4000, 4999)}"

    def amount(self, lo: float, hi: float) -> float:
        return round(self.rng.uniform(lo, hi), 2)

    def person(self, female: bool | None = None, used: set | None = None) -> Person:
        female = self.rng.random() < 0.5 if female is None else female
        while True:
            p = Person(self.rng.choice(N.FIRST_F if female else N.FIRST_M), self.rng.choice(N.LAST), female)
            if used is None or p.last not in used:
                if used is not None:
                    used.add(p.last)
                return p

    # ------------------------------------------------------------------ the story

    def build(self) -> dict[str, Any]:
        self.plan()
        self.write_parties()
        self.write_custom_fields()
        self.write_intake()
        self.write_treatment()
        self.write_coverage_and_lien()
        self.write_liability()
        self.write_tally_and_wages()
        self.write_stage()
        self.write_tasks()
        self.write_records_flow()
        self.write_filler()
        self.write_documents()
        self.write_qa()
        return self.assemble()

    def plan(self) -> None:
        p, rng = self.p, self.rng
        lo, hi = STAGE_MONTHS[p.stage]
        months = rng.randint(lo, hi)
        needed = MAX_TREATMENT_DAYS + (MAX_GAP_DAYS if p.has("treatment_gap") else 0) + POST_DISCHARGE_DAYS[p.stage]
        months = max(months, needed // 30 + 1)
        self.incident = self.today - timedelta(days=months * 30 + rng.randint(0, 20))
        self.open_date = self.incident + timedelta(days=rng.randint(2, 8))
        self.sol = self.incident.replace(year=self.incident.year + 2)
        used: set[str] = set()
        self.client = self.person(used=used)
        self.client_dob = date(rng.randint(1962, 2001), rng.randint(1, 12), rng.randint(1, 28))
        self.employer, self.job = rng.choice(N.EMPLOYERS)
        self.weekly_wage = rng.choice([780, 860, 945, 1020, 1150, 1240, 1380])
        self.weeks_out = rng.randint(3, 9)
        self.premises = p.mechanism == "premises"
        if self.premises:
            self.store = rng.choice(N.STORES)
            self.defendant_name = self.store
            self.manager = self.person(used=used)
        else:
            self.defendant = self.person(used=used)
            self.defendant_name = self.defendant.name
            self.client_vehicle = rng.choice(N.VEHICLES)
            self.defendant_vehicle = rng.choice(N.TRUCKS + N.VEHICLES)
            self.witness = self.person(used=used)
        self.where = rng.choice(N.INTERSECTIONS)
        self.location = (f"{self.store}, {rng.randint(200, 2900)} {self.where[0]}" if self.premises
                         else f"{self.where[0]} and {self.where[1]}")
        self.hour = rng.choice(["7:15 am", "8:40 am", "12:20 pm", "3:05 pm", "5:40 pm", "6:55 pm"])
        self.insurer = rng.choice(N.INSURERS)
        self.adjuster = self.person(used=used)
        self.claim_no = f"{''.join(w[0] for w in self.insurer.split()[:2])}-{rng.randint(10, 99)}-{rng.randint(100000, 999999)}"
        if self.premises:
            self.limit_pp = rng.choice([500_000, 1_000_000])
            self.limit_text = f"{money0(self.limit_pp)} per occurrence"
            self.limit_letter = f"general liability limits of {money0(self.limit_pp)} per occurrence"
        else:
            self.limit_pp = rng.choice([25_000, 50_000, 100_000])
            self.limit_pa = self.limit_pp * 2
            self.limit_text = f"{money0(self.limit_pp)} per person / {money0(self.limit_pa)} per accident"
            self.limit_letter = (f"bodily injury liability limits of {money0(self.limit_pp)} per person and "
                                 f"{money0(self.limit_pa)} per accident")
        self.plan_name = rng.choice(N.HEALTH_PLANS)
        self.own_insurer = rng.choice([i for i in N.INSURERS if i != self.insurer])
        regions, elective, acute = MECHANISM[p.mechanism]
        if not self.full and "head" in regions:
            regions = [r for r in regions if r != "head"]
        self.side = rng.choice(["right", "left"])
        self.other_side = "left" if self.side == "right" else "right"
        self.injuries = []
        for r in regions:
            side = self.other_side if r == "arm" else self.side
            inj = {k: (v.replace("{side}", side) if isinstance(v, str) else v) for k, v in INJURIES[r].items()}
            inj["icd"] = INJURIES[r]["icd"][0 if side == "right" else 1]
            inj["region"], inj["side"] = r, (side if "{side}" in INJURIES[r]["dx"] else None)
            self.injuries.append(inj)
        self.elective = next(i for i in self.injuries if i["region"] == elective)
        self.acute = next((i for i in self.injuries if i["region"] == acute), None) if acute else None
        self.primary = self.acute or self.elective

        # providers
        places = rng.sample(N.PLACE, 8)
        docs = rng.sample(N.DOCTOR_LAST, 4)
        self.providers: dict[str, Provider] = {}

        def add(key, relationship, doctor=None):
            self.providers[key] = Provider(key, f"{places[len(self.providers)]} {N.PROVIDER_KIND[key]}", relationship, doctor)

        add("er", "Treating hospital (emergency care)")
        add("ortho", "Treating physician (orthopedics)", f"Dr. {self.person().first} {docs[0]}")
        if not p.has("imaging_missing"):
            add("imaging", "Imaging provider")
        add("pt", "Physical therapy provider")
        if p.has("missing_records") or p.mechanism == "rear_end" or self.full:
            add("chiro", "Chiropractic provider")
        if p.has("bill_without_records"):
            add("urgent", "Treating clinic (urgent care)")
        if p.has("prior_injury"):
            self.pcp = Provider("pcp", f"{places[7]} {N.PROVIDER_KIND['pcp']}", "Prior primary care (records only)",
                                f"Dr. {self.person().first} {docs[1]}")
        self.ortho_dr = self.providers["ortho"].doctor
        self.ortho_dr_short = "Dr. " + self.ortho_dr.split()[-1]
        if p.has("missing_records"):
            self.providers["chiro"].records = False
        if p.has("bill_without_records"):
            self.providers["urgent"].records = False
            self.providers["urgent"].in_tally = False
        if p.has("records_without_bill"):
            self.providers["pt"].in_tally = False

        # value, stage money
        self.case_value = round(rng.uniform(1.4, 2.6) * self.limit_pp / 1000) * 1000 if not self.premises else \
            round(rng.uniform(140, 320)) * 1000
        self.demand_amount = self.limit_pp if not self.premises else round(self.case_value * 1.6 / 1000) * 1000
        self.offers: list[tuple[date, float]] = []

    # ------------------------------------------------------------------ parties

    def write_parties(self) -> None:
        c, rng = self.client, self.rng
        self.client_id = self.contact(c.name, "Person", "Client", email=f"{c.first.lower()}.{c.last.lower()}@example.net",
                                      phone=self.phone(), address=self.street(), dob=iso(self.client_dob), client=True)
        self.user_atty = {"id": "user-1", "name": N.ATTORNEY, "type": "User"}
        self.user_para = {"id": "user-2", "name": N.PARALEGAL, "type": "User"}
        self.c_client = {"id": self.client_id, "name": c.name, "type": "Contact"}
        if self.premises:
            self.defendant_id = self.contact(self.store, "Company", "Defendant (property owner)", phone=self.phone(),
                                             address=f"{self.location}, {N.CITY}, {N.STATE}")
            self.contact(self.manager.name, "Person", "Store manager", company=self.store, phone=self.phone())
        else:
            self.defendant_id = self.contact(self.defendant_name, "Person", "Defendant (at-fault driver)",
                                             address=self.street())
            self.contact(self.witness.name, "Person", "Witness", phone=self.phone())
        self.insurer_id = self.contact(self.insurer, "Company", "Defendant's liability insurer", phone=self.phone(),
                                       email=f"claims@{self.insurer.split()[0].lower()}.example.com")
        self.adjuster_id = self.contact(self.adjuster.name, "Person", "Adjuster", company=self.insurer, title="Claims adjuster",
                                        email=f"{self.adjuster.first[0].lower()}{self.adjuster.last.lower()}@{self.insurer.split()[0].lower()}.example.com",
                                        phone=self.phone())
        self.c_adjuster = {"id": self.adjuster_id, "name": self.adjuster.name, "type": "Contact"}
        for pr in self.providers.values():
            slug = pr.token.lower()
            pr.contact_id = self.contact(pr.name, "Company", pr.relationship, phone=self.phone(),
                                         email=f"records@{slug}.example.org", address=self.street())
            if pr.doctor:
                pr.doctor_id = self.contact(pr.doctor, "Person", "Orthopedic surgeon", company=pr.name, title="MD")
        if self.p.has("prior_injury"):
            self.pcp.contact_id = self.contact(self.pcp.name, "Company", self.pcp.relationship, phone=self.phone(),
                                               address=self.street())
        self.plan_id = self.contact(self.plan_name, "Company", "Health insurance lien holder", phone=self.phone(),
                                    email=f"recovery@{self.plan_name.split()[0].lower()}.example.org")
        self.c_plan = {"id": self.plan_id, "name": self.plan_name, "type": "Contact"}
        self.employer_id = self.contact(self.employer, "Company", "Employer", phone=self.phone())
        if self.p.stage == "Litigation":
            self.defense_firm = rng.choice(N.DEFENSE_FIRMS)
            self.defense = self.person()
            self.defense_id = self.contact(self.defense.name, "Person", "Defense counsel", company=self.defense_firm,
                                           email=f"{self.defense.last.lower()}@{self.defense_firm.split()[0].lower()}.example.com")

    def c_provider(self, key: str) -> dict:
        pr = self.providers[key]
        return {"id": pr.contact_id, "name": pr.name, "type": "Contact"}

    # ------------------------------------------------------------------ structured fields

    def write_custom_fields(self) -> None:
        p = self.p
        self.cf_doi = self.custom("Date of Incident", "date", iso(self.incident))
        self.custom("Incident Location", "text_line", f"{self.location}, {N.CITY}")
        self.cf_value = self.custom("Estimated Case Value", "currency", float(self.case_value))
        self.privileged.append(money0(self.case_value))
        self.cf_specials = None  # written after the tally
        if p.has("limit_conflict"):  # the field was filled at intake from the exchange of information; the insurer later confirms less
            stale = self.limit_pp * 2
            shown = (f"{money0(stale)} per occurrence" if self.premises
                     else f"{money0(stale)} per person / {money0(stale * 2)} per accident")
            self.cf_limits = self.custom("Liability Policy Limits", "text_line", shown)
            self.stale_limit = stale
        else:
            self.cf_limits = self.custom("Liability Policy Limits", "text_line", self.limit_text)
        self.custom("Insurance Carrier", "text_line", self.insurer)
        self.cf_claim = self.custom("Claim Number", "text_line", self.claim_no)
        self.custom("Health Insurance or Lien Holder", "text_line", self.plan_name)
        self.cf_prior = self.custom("Prior Injuries", "text_line", "None reported by client")
        liability = ("Premises liability: wet floor with no warning sign; store disputes notice" if self.premises
                     else "Defendant cited at the scene" if self.p.mechanism != "intersection"
                     else "Disputed signal: defendant says the light was yellow")
        self.custom("Liability Assessment", "text_area", liability)
        status = "Active treatment" if p.stage == "Treatment" else "Treatment complete"
        self.custom("Treatment Status", "picklist", status)

    # ------------------------------------------------------------------ intake

    def mechanism_text(self) -> str:
        c = self.client
        if self.p.mechanism == "rear_end":
            return (f"{c.first} was stopped at a red light on {self.where[0]} when {self.defendant_name}'s "
                    f"{self.defendant_vehicle} struck {c.her} {self.client_vehicle} from behind.")
        if self.p.mechanism == "intersection":
            return (f"{c.first} was driving through the intersection of {self.location} on a green light when "
                    f"{self.defendant_name}'s {self.defendant_vehicle} entered against the signal and struck the "
                    f"driver's side of {c.her} {self.client_vehicle}.")
        if self.p.mechanism == "left_turn":
            return (f"{c.first} was riding {c.her} bicycle straight through {self.location} when "
                    f"{self.defendant_name} turned left across {c.her} path in a {self.defendant_vehicle}.")
        return (f"{c.first} slipped on standing water near the produce aisle at {self.store} and fell onto "
                f"{c.her} {self.side} side. No warning sign was posted.")

    def write_intake(self) -> None:
        c, p = self.client, self.p
        word = "incident" if self.premises else "collision"
        inj = ", ".join(i["dx"] for i in self.injuries)
        prior_area = "back" if self.elective["region"] == "lower_back" or p.mechanism == "premises" else "neck or back"
        parts = [
            ("doi", f"The {word} happened on {longdate(self.incident)} at about {self.hour} at {self.location}."),
            ("mech", self.mechanism_text()),
            f"{c.she.capitalize()} was seen at {self.providers['er'].name} the same day.",
            ("inj", f"Reported injuries: {inj}."),
            ("denial", f"{c.first} denies any prior injuries to {c.her} {prior_area}."),
            ("work", f"{c.she.capitalize()} works as a {self.job} at {self.employer} and has been out of work since the {word}."),
            f"Health coverage is through {self.plan_name}.",
        ]
        if not self.premises:
            parts.append(("uim", f"Client's own auto policy with {self.own_insurer} includes UM/UIM coverage of "
                                 f"{money0(max(self.limit_pp, 50_000))} per person."))
        parts.append("Signed retainer and HIPAA authorizations at the meeting.")
        self.intake = self.note(self.open_date, f"Intake meeting with {c.name}", parts)
        self.fact("incident_date", "client_event", f"Incident on {iso(self.incident)}",
                  [self.cf_doi.ref("value"), self.intake.ref("doi")], value=iso(self.incident))
        self.fact("mechanism", "client_event", self.mechanism_text(), [self.intake.ref("mech")])
        self.fact("prior_denial", "risk", "Client denies prior injuries", [self.intake.ref("denial"), self.cf_prior.ref("value")])
        lor = self.comm(self.open_date + timedelta(days=1), "email", f"Letter of representation - {c.name}",
                        [f"Please be advised this office represents {c.name} for injuries from the {word} of "
                         f"{longdate(self.incident)} involving your insured, {self.defendant_name}.",
                         "Please direct all communication to this office and confirm the applicable coverage in writing."],
                        [self.user_para], [self.c_adjuster])
        self.lor = lor
        ack = self.comm(self.open_date + timedelta(days=self.rng.randint(5, 9)), "email", f"Re: Letter of representation - {c.name}",
                        [f"We acknowledge your representation of {c.name}.",
                         ("claim", f"This matter is set up under claim number {self.claim_no}."),
                         "Please send medical specials and records when available."],
                        [self.c_adjuster], [self.user_para])
        self.fact("claim_number", "coverage", f"Claim number {self.claim_no}", [ack.ref("claim"), self.cf_claim.ref("value")],
                  value=self.claim_no)
        self.qa.append({"q": "What is the date of the incident?",
                        "expect": [[longdate(self.incident), iso(self.incident), us(self.incident)]],
                        "refs": [self.cf_doi.ref("value")]})
        self.qa.append({"q": "What is the insurance claim number?", "expect": [[self.claim_no]], "refs": [ack.ref("claim")]})

    # ------------------------------------------------------------------ treatment

    def write_treatment(self) -> None:
        p, rng = self.p, self.rng
        pr = self.providers
        d0 = self.incident
        dr = self.ortho_dr_short
        self.gap_window = None
        shift_after = d0 + timedelta(days=rng.randint(55, 70))
        gap = timedelta(days=rng.randint(180, MAX_GAP_DAYS)) if p.has("treatment_gap") else timedelta(0)

        def when(d: date) -> date:
            return d + gap if d > shift_after else d

        # ER
        er = pr["er"]
        er.visits.append(d0)
        er_amt = self.amount(2600, 5200)
        er.charges.append((d0, er_amt, "emergency department visit"))
        head = next((i for i in self.injuries if i["region"] == "head"), None)
        if head or self.acute:
            er.charges.append((d0, self.amount(900, 2100), "CT and x-ray imaging" if head else "x-ray imaging"))
        if "urgent" in pr:
            uc = pr["urgent"]
            uc.visits.append(d0 + timedelta(days=rng.randint(3, 5)))
            uc.charges.append((uc.visits[0], self.amount(285, 640), "urgent care visit"))

        # ortho consult (+ acute surgery for fractures)
        ortho = pr["ortho"]
        consult = d0 + timedelta(days=rng.randint(2, 4) if self.acute else rng.randint(8, 14))
        ortho.visits.append(consult)
        ortho.charges.append((consult, self.amount(420, 680), "new patient consultation"))
        self.acute_date = None
        if self.acute:
            self.acute_date = consult + timedelta(days=rng.randint(2, 5))
            ortho.visits.append(self.acute_date)
            ortho.charges.append((self.acute_date, self.amount(14000, 26000), "surgery, surgeon and facility fees"))

        # chiro
        if "chiro" in pr:
            ch = pr["chiro"]
            start = d0 + timedelta(days=rng.randint(4, 8))
            n = rng.randint(10, 18)
            ch.visits = [start + timedelta(days=int(i * 3.5)) for i in range(n)]
            ch.visits = [v for v in ch.visits if v <= shift_after or not gap]
            per = self.amount(85, 115)
            half = len(ch.visits) // 2
            ch.charges.append((ch.visits[half - 1], round(per * half, 2), f"{half} chiropractic visits"))
            ch.charges.append((ch.visits[-1], round(per * (len(ch.visits) - half), 2), f"{len(ch.visits) - half} chiropractic visits"))

        # imaging
        study = self.elective["study"]
        self.mri_date = d0 + timedelta(days=rng.randint(21, 32))
        img = pr.get("imaging") or er
        img.visits.append(self.mri_date)
        img.charges.append((self.mri_date, self.amount(1650, 2900), study.replace("MRI of the", "MRI")))

        # PT
        pt = pr["pt"]
        pt_start = (self.acute_date or d0) + timedelta(days=rng.randint(16, 24))
        sessions = rng.randint(18, 28)
        pt.visits = [when(pt_start + timedelta(days=int(i * 3.5))) for i in range(sessions)]
        rate = self.amount(135, 185)
        third = sessions // 3
        for chunk in (pt.visits[:third], pt.visits[third:2 * third], pt.visits[2 * third:]):
            pt.charges.append((chunk[-1], round(rate * len(chunk), 2), f"{len(chunk)} physical therapy sessions"))
        if p.has("records_without_bill"):
            pt.charges = []

        # ortho follow-ups, elective procedure
        follow = [when(consult + timedelta(days=d)) for d in (35, 70)]
        self.rec_date = when(consult + timedelta(days=rng.randint(84, 100)))
        follow.append(self.rec_date)
        self.proc_date = None if p.has("procedure_pending") else self.rec_date + timedelta(days=rng.randint(24, 40))
        post = (self.proc_date or self.rec_date) + timedelta(days=rng.randint(28, 40))
        follow.append(post)
        for d in follow:
            ortho.visits.append(d)
            ortho.charges.append((d, self.amount(240, 380), "follow-up visit"))
        if self.proc_date:
            ortho.visits.append(self.proc_date)
            kind = self.elective["proc_kind"]
            ortho.charges.append((self.proc_date, self.amount(1900, 2800) if kind == "injection" else self.amount(16000, 29000),
                                  "procedure, surgeon and facility fees"))
        ortho.visits.sort()
        self.discharge = max(max(v.visits) for v in pr.values() if v.visits)
        if p.stage == "Treatment":  # still treating at the anchor date
            self.discharge = max(self.discharge, self.today - timedelta(days=rng.randint(6, 14)))
        if gap:
            before = max(v for x in pr.values() for v in x.visits if v <= shift_after)
            after = min(v for x in pr.values() for v in x.visits if v > shift_after)
            self.gap_window = (before, after)

        # calendar: key appointments
        self.event(consult, f"Ortho consult - {dr}")
        if self.acute_date:
            self.event(self.acute_date, f"Surgery - {self.acute['proc']}", hour=7)
        self.event(pt.visits[0], f"Physical therapy evaluation - {pt.name}", hour=14)
        if self.proc_date:
            self.event(self.proc_date, f"{self.elective['proc'][0].upper()}{self.elective['proc'][1:]} - {dr}", hour=7)
        if p.stage == "Treatment":
            self.event(self.today + timedelta(days=rng.randint(9, 20)), f"Follow-up visit - {dr}", hour=11)

        # notes during treatment: an update roughly monthly, never inside the planted gap
        self.write_treatment_notes(pt, study, shift_after, gap)

    def write_treatment_notes(self, pt, study, shift_after, gap) -> None:
        c, pr, rng, p = self.client, self.providers, self.rng, self.p
        dr = self.ortho_dr_short
        img = pr.get("imaging") or pr["er"]
        ortho = pr["ortho"]
        head = next((i for i in self.injuries if i["region"] == "head"), None)

        er_parts = [("er", f"{pr['er'].name} emergency department treated {c.first} for {self.injuries[0]['dx']}.")]
        if head:
            er_parts.append(("ct", "CT of the head at the emergency department was negative for bleeding."))
        er_note = self.note(self.open_date + timedelta(days=2), "ER records summary", er_parts)
        self.fact("er_visit", "treatment", f"ER treatment at {pr['er'].name}", [er_note.ref("er")], entity=pr["er"].name)

        if self.acute_date:
            n = self.note(self.acute_date + timedelta(days=2), "Surgery update", [
                ("acute_rec", f"{dr} recommended {self.acute['proc']} at the first visit."),
                ("acute_done", f"{c.first} underwent the {self.acute['proc']} on {us(self.acute_date)}; treatment notes report no complications."),
            ])
            self.fact("acute_surgery", "treatment", f"{self.acute['proc']} performed {iso(self.acute_date)}",
                      [n.ref("acute_done")], value=iso(self.acute_date), entity=ortho.name)

        mri = self.note(self.mri_date + timedelta(days=rng.randint(3, 6)), "Imaging results", [
            ("mri", f"{study} at {img.name} on {us(self.mri_date)} showed {self.elective['finding']}."),
            ("mri2", f"{dr} reviewed the MRI and continued physical therapy."),
        ])
        self.mri_note = mri
        self.fact("mri", "treatment", f"{study} on {iso(self.mri_date)}: {self.elective['finding']}", [mri.ref("mri")],
                  value=iso(self.mri_date), entity=img.name)
        self.qa.append({"q": f"What did the {study.split(' of the ')[0]} of the {self.elective['short']} show?",
                        "expect": [[self.elective["finding"].split(" extending")[0].split(" abutting")[0].split(" indenting")[0]]],
                        "refs": [mri.ref("mri")]})

        # monthly updates from the PT start to discharge
        d = pt.visits[0] + timedelta(days=rng.randint(10, 18))
        while d <= min(self.discharge, self.today):
            if gap and shift_after < d < shift_after + gap:
                d = shift_after + gap + timedelta(days=rng.randint(4, 9))
                n = self.note(d, "Treatment resumed", [
                    ("resumed", f"{c.first} resumed treatment with {dr} after a long break; {c.she} said {c.she} could not take time off work."),
                ])
                self.resumed_note = n
                d += timedelta(days=rng.randint(28, 40))
                continue
            if d <= pt.visits[-1] + timedelta(days=7):
                sentences = [f"{c.first} continues physical therapy at {pt.name} twice a week."]
            else:
                sentences = [f"{c.first} finished physical therapy at {pt.name} and keeps up a home program; "
                             f"{c.she} still sees {dr} for follow-up treatment."]
            if "chiro" in pr and any(v <= d for v in pr["chiro"].visits) and d <= max(pr["chiro"].visits) + timedelta(days=20):
                sentences.append(f"{c.she.capitalize()} is also treating at {pr['chiro'].name} for {c.her} neck and back.")
            pain = rng.choice(["pain is a 6 out of 10", "pain is a 5 out of 10", "sleep is still interrupted by pain",
                               "lifting at home is still limited", "range of motion is improving slowly"])
            sentences.append(f"{c.she.capitalize()} reports {pain}.")
            self.note(d, "Treatment update", sentences)
            d += timedelta(days=rng.randint(26, 38))

        rec = self.note(self.rec_date + timedelta(days=2), "Ortho follow-up", [
            ("rec", f"{dr} recommended {('an ' if self.elective['proc_kind'] == 'injection' else 'a ')}{self.elective['proc']} "
                    f"to treat persistent {self.elective['short']} pain after therapy."),
        ])
        self.rec_note = rec
        self.fact("procedure_recommended", "treatment", f"{self.elective['proc']} recommended {iso(self.rec_date)}",
                  [rec.ref("rec")], value=iso(self.rec_date), entity=ortho.name)
        self.qa.append({"q": f"What procedure did {dr} recommend?", "expect": [[self.elective["proc"].split(" with ")[0]]],
                        "refs": [rec.ref("rec")]})
        if self.proc_date:
            done = self.note(self.proc_date + timedelta(days=3), "Procedure completed", [
                ("done", f"{c.first} underwent the {self.elective['proc']} at {ortho.name} on {us(self.proc_date)} "
                         f"to treat {self.elective['short']} pain."),
                "Post-procedure follow-up is set with the office.",
            ])
            self.fact("procedure_performed", "treatment", f"{self.elective['proc']} performed {iso(self.proc_date)}",
                      [done.ref("done")], value=iso(self.proc_date), entity=ortho.name)
            self.qa.append({"q": f"When was the {self.elective['proc'].split(' with ')[0]} performed?",
                            "expect": [[longdate(self.proc_date), iso(self.proc_date), us(self.proc_date)]],
                            "refs": [done.ref("done")]})
        else:
            self.plants_written.append("procedure_pending")
            self.gaps.append({"id": "procedure_pending", "kind": "procedure", "accept": ["procedure"], "difficulty": "explicit",
                              "region": self.elective["region"], "side": self.elective["side"],
                              "summary": f"{self.elective['proc']} was recommended on {iso(self.rec_date)}; nothing shows it was scheduled or performed.",
                              "refs": [rec.ref("rec")]})
        if p.stage != "Treatment":
            dis = self.note(self.discharge + timedelta(days=rng.randint(3, 8)), "Discharged from care", [
                ("discharge", f"{dr} released {c.first} from active care with a home exercise program."),
            ])
            self.fact("discharge", "treatment", f"Released from care around {iso(self.discharge)}", [dis.ref("discharge")])
        if self.gap_window:
            a, b = self.gap_window
            self.plants_written.append("treatment_gap")
            self.gaps.append({"id": "treatment_gap", "kind": "chronology", "accept": ["chronology"], "difficulty": "explicit",
                              "window": [iso(a), iso(b)],
                              "summary": f"No treatment between {iso(a)} and {iso(b)} ({(b - a).days} days).",
                              "refs": [self.resumed_note.ref("resumed")]})

        # charges: one Clio expense entry per charge; the provider name in the note makes it a provider bill
        for prv in self.providers.values():
            refs = []
            for day, amt, what in prv.charges:
                e = self.expense(day + timedelta(days=rng.randint(10, 25)), amt, f"{prv.name} treatment charges - {what}")
                refs.append(e.ref("note"))
            if prv.charges:
                self.fact(f"charges_{prv.key}", "bill", f"{prv.name} charges total {money(prv.total)}", refs,
                          value=prv.total, entity=prv.name)

    # ------------------------------------------------------------------ coverage, lien

    def write_coverage_and_lien(self) -> None:
        c, rng, p = self.client, self.rng, self.p
        d = self.open_date + timedelta(days=rng.randint(25, 45))
        if self.premises:
            sentence = f"{self.insurer} confirmed in writing {self.limit_letter} for {self.store}."
        else:
            sentence = f"{self.insurer} confirmed in writing {self.limit_letter} for {self.defendant_name}'s policy."
        cov = self.comm(d, "email", f"Coverage confirmation - claim {self.claim_no}", [("limits", sentence),
                        "The declarations page is attached."], [self.c_adjuster], [self.user_para])
        self.coverage_date = d
        self.fact("coverage", "coverage", f"Liability limits {self.limit_text}", [cov.ref("limits"), self.cf_limits.ref("value")]
                  if not p.has("limit_conflict") else [cov.ref("limits")], value=self.limit_pp)
        self.qa.append({"q": "What are the at-fault party's liability limits?", "expect": [[money0(self.limit_pp)]],
                        "refs": [cov.ref("limits")]})
        self.qa.append({"q": "Who is the defendant's insurance carrier?", "expect": [[self.insurer]], "refs": [cov.ref("limits")]})
        if p.has("limit_conflict"):
            self.plants_written.append("limit_conflict")
            self.contradictions.append({"id": "limit_conflict", "kind": "limit", "accept": ["coverage"], "difficulty": "explicit",
                                        "values": [self.stale_limit, self.limit_pp],
                                        "summary": f"The policy-limit field says {money0(self.stale_limit)}; the insurer confirmed {money0(self.limit_pp)} in writing.",
                                        "refs": [self.cf_limits.ref("value"), cov.ref("limits")]})

        # health plan lien: a share of the ER and imaging charges
        er = self.providers["er"]
        img = self.providers.get("imaging") or er
        base = er.total + (img.total if img is not er else 0)
        self.lien = round(base * rng.uniform(0.38, 0.55), 2)
        self.lien_date = self.open_date + timedelta(days=rng.randint(60, 90))
        if self.gap_window and self.gap_window[0] < self.lien_date < self.gap_window[1]:
            pass  # a lien email inside the gap is fine: it has no treatment words
        ln = self.comm(self.lien_date, "email", f"Notice of lien - member {c.name}", [
            ("lien", f"{self.plan_name} lien asserted at {money(self.lien)} for claims paid through {us(self.lien_date - timedelta(days=5))}."),
            "An itemization is attached.",
        ], [self.c_plan], [self.user_para])
        self.lien_email = ln
        self.fact("lien", "lien", f"{self.plan_name} lien {money(self.lien)}", [ln.ref("lien")], value=self.lien, entity=self.plan_name)
        self.qa.append({"q": f"How much is the {self.plan_name} lien?", "expect": [[money(self.lien)]], "refs": [ln.ref("lien")]})
        if p.has("lien_conflict"):
            s = f"{self.lien:,.2f}"
            digits = [ch for ch in s if ch.isdigit()]
            i = next((k for k in range(1, len(digits) - 3) if digits[k] != digits[k + 1]), None)
            if i is None:  # no adjacent digits to swap: a plain typo instead
                wrong = round(self.lien + 90, 2)
            else:
                digits[i], digits[i + 1] = digits[i + 1], digits[i]
                it = iter(digits)
                wrong = float("".join(next(it) if ch.isdigit() else ch for ch in s).replace(",", ""))
            n = self.note(self.lien_date + timedelta(days=rng.randint(20, 40)), "Lien log", [
                ("lien_wrong", f"Lien log update: {self.plan_name} lien of {money(wrong)} noted from a phone call with the plan."),
            ])
            self.plants_written.append("lien_conflict")
            self.contradictions.append({"id": "lien_conflict", "kind": "lien", "accept": ["amount"], "entity": self.plan_name,
                                        "difficulty": "explicit", "values": [self.lien, wrong],
                                        "summary": f"The lien notice states {money(self.lien)}; the lien log states {money(wrong)}.",
                                        "refs": [ln.ref("lien"), n.ref("lien_wrong")]})

    # ------------------------------------------------------------------ liability

    def write_liability(self) -> None:
        c, p, rng = self.client, self.p, self.rng
        d = self.open_date + timedelta(days=rng.randint(6, 12))
        parts = []
        if self.premises:
            parts.append(f"Photos from the client show standing water and no warning sign near the produce aisle at {self.store}.")
            if p.has("stated_absence"):
                parts.append(("absence", f"Liability risk: the store's incident report has not been produced despite two requests to {self.store}."))
            else:
                parts.append(f"{self.store} provided its incident report and the names of two employees on shift.")
        else:
            parts.append(f"Spoke with the witness, {self.witness.name}, who confirmed {self.defendant_name} entered the intersection "
                         f"against the signal." if p.mechanism == "intersection" else
                         f"Spoke with the witness, {self.witness.name}, who saw {self.defendant_name}'s vehicle strike the client.")
            if p.has("stated_absence"):
                parts.append(("absence", f"Liability risk: no police report has been obtained, and the {N.POLICE} has no record under the client's name."))
            else:
                parts.append(f"Police report obtained from the {N.POLICE}.")
        n = self.note(d, "Liability investigation", parts)
        if p.has("stated_absence"):
            self.plants_written.append("stated_absence")
            self.gaps.append({"id": "stated_absence", "kind": "stated", "accept": ["stated"], "difficulty": "explicit",
                              "summary": n.anchors["absence"], "refs": [n.ref("absence")]})
        self.police_report = not self.premises and not p.has("stated_absence")

        if p.has("date_conflict"):
            wrong = self.incident + timedelta(days=rng.choice([-3, -2, 2, 3, 5]))
            word = "incident" if self.premises else "collision"
            src = "the store's policy claim file" if self.premises else "our insured's policy file"
            e = self.comm(self.open_date + timedelta(days=rng.randint(14, 24)), "email", f"Claim {self.claim_no} - date of loss", [
                ("wrong_date", f"Per {src}, the {word} occurred on {us(wrong)}; please confirm the date of loss with your client."),
            ], [self.c_adjuster], [self.user_para])
            self.plants_written.append("date_conflict")
            self.contradictions.append({"id": "date_conflict", "kind": "date", "accept": ["date"], "difficulty": "explicit",
                                        "values": [iso(self.incident), iso(wrong)],
                                        "summary": f"The incident field says {iso(self.incident)}; the adjuster's email says {iso(wrong)}.",
                                        "refs": [self.cf_doi.ref("value"), e.ref("wrong_date")]})
        if p.has("flagged_accounts"):
            if self.premises:
                s = (f"Liability risk: {c.first} has given different accounts of where {c.she} fell, near the produce aisle "
                     f"at intake and by the entrance mats in {c.her} recorded statement.")
            else:
                s = (f"Liability risk: {c.first} has given different accounts of {c.her} speed, about 25 mph at intake and "
                     f"40 mph in {c.her} recorded statement.")
            n = self.note(self.open_date + timedelta(days=rng.randint(30, 50)), "Recorded statement review", [("flag", s)])
            self.plants_written.append("flagged_accounts")
            self.contradictions.append({"id": "flagged_accounts", "kind": "flagged", "accept": ["flagged", "semantic"],
                                        "difficulty": "explicit", "summary": s, "refs": [n.ref("flag")]})
            self.privileged.append("different accounts")

    # ------------------------------------------------------------------ specials, wages

    def write_tally_and_wages(self) -> None:
        c, p, rng = self.client, self.p, self.rng
        pr = self.providers
        tally_day = min(self.discharge + timedelta(days=rng.randint(10, 20)), self.today - timedelta(days=3))
        lines, tally_total = [], 0.0
        ortho = pr["ortho"]
        stale = None
        for prv in pr.values():
            if not prv.in_tally or not prv.charges:
                continue
            amt = prv.total
            if p.has("amount_conflict") and prv is ortho:
                stale = round(amt * rng.uniform(0.62, 0.86), 2)
                amt = stale
            detail = {"er": "emergency care", "ortho": f"{len(prv.visits)} visits", "imaging": "MRI",
                      "pt": f"{len(prv.visits)} sessions", "chiro": f"{len(prv.visits)} visits",
                      "urgent": "urgent care visit"}[prv.key]
            lines.append((f"bill_{prv.key}", f"- {prv.name}, {detail}: {money(amt)}"))
            tally_total += prv.total
        tally = self.note(tally_day, "Medical specials tally", [f"Medical specials tally as of {us(tally_day)}:"] + lines)
        self.tally = tally
        self.specials_cf_value = round(tally_total, 2)
        self.cf_specials = self.custom("Medical Specials To Date", "currency", self.specials_cf_value)
        for prv in pr.values():
            key = f"charges_{prv.key}"
            fact = next((f for f in self.gold_facts if f["id"] == key), None)
            if fact and f"bill_{prv.key}" in tally.anchors and not (stale and prv is ortho):
                fact["refs"].append(tally.ref(f"bill_{prv.key}"))
        self.qa.append({"q": f"How much has {ortho.name} billed?", "expect": [[money(ortho.total)]],
                        "refs": next(f["refs"] for f in self.gold_facts if f["id"] == "charges_ortho")[:1]})
        if stale:
            self.plants_written.append("amount_conflict")
            self.contradictions.append({"id": "amount_conflict", "kind": "amount", "accept": ["amount"], "entity": ortho.name,
                                        "difficulty": "explicit", "values": [ortho.total, stale],
                                        "summary": f"Clio charge entries for {ortho.name} total {money(ortho.total)}; the specials tally says {money(stale)}.",
                                        "refs": [tally.ref("bill_ortho")]})

        lost = self.weekly_wage * self.weeks_out
        self.custom("Lost Wages", "currency", float(lost))
        back = self.incident + timedelta(days=7 * self.weeks_out + rng.randint(1, 5))
        if self.gap_window and self.gap_window[0] < back < self.gap_window[1]:
            back = self.gap_window[0] - timedelta(days=3)
        w = self.note(back, "Return to work", [
            ("wages", f"{c.first} returned to work at {self.employer} after {self.weeks_out} weeks out of work at "
                      f"{money0(self.weekly_wage)} per week; lost wages total {money(lost)}."),
        ])
        self.fact("lost_wages", "client_event", f"Lost wages {money(lost)} ({self.weeks_out} weeks)", [w.ref("wages")], value=float(lost))
        self.qa.append({"q": "How long was the client out of work?", "expect": [[f"{self.weeks_out} weeks"]], "refs": [w.ref("wages")]})
        self.lost_wages = float(lost)

    # ------------------------------------------------------------------ stage

    def write_stage(self) -> None:
        c, p, rng = self.client, self.p, self.rng
        level = STAGES.index(p.stage)
        self.demand_date = None
        # work back from "today": the latest event is recent, the earliest is well after discharge
        if level == 3:
            self.filed = self.today - timedelta(days=rng.randint(60, 90))
            last_offer = self.filed - timedelta(days=rng.randint(30, 60))
        else:
            last_offer = self.today - timedelta(days=rng.randint(8, 30))
        if level >= 2:
            d2 = last_offer
            d1 = d2 - timedelta(days=rng.randint(25, 40))
            self.demand_date = d1 - timedelta(days=rng.randint(30, 45))
        elif level == 1:
            self.demand_date = self.today - timedelta(days=rng.randint(20, 60))
        assert self.demand_date is None or self.demand_date >= self.discharge + timedelta(days=20), "case too short for its stage"
        if level >= 1:
            n = self.note(self.demand_date, "Demand", [
                ("demand", f"Demand package served on {self.insurer} demanding {money0(self.demand_amount)} to settle all claims."),
                "Package included records, bills, wage documentation and photographs.",
            ])
            self.fact("demand", "demand", f"Demand of {money0(self.demand_amount)} served {iso(self.demand_date)}", [n.ref("demand")],
                      value=float(self.demand_amount))
            if self.demand_amount != self.limit_pp:  # a policy-limits demand repeats the (shareable) coverage figure
                self.privileged.append(money0(self.demand_amount))
            self.task("Draft demand package", "Assemble records, bills and wage documentation.", self.demand_date, True)
        if level >= 2:
            o1 = round(self.demand_amount * rng.uniform(0.18, 0.3) / 500) * 500
            e = self.comm(d1, "email", f"Claim {self.claim_no} - response to demand", [
                ("offer1", f"{self.insurer} made an initial offer of {money0(o1)} to resolve the claim."),
            ], [self.c_adjuster], [self.user_atty])
            self.offers.append((d1, o1))
            counter = round(self.demand_amount * rng.uniform(0.75, 0.9) / 500) * 500
            self.note(d1 + timedelta(days=rng.randint(4, 9)), "Negotiation", [
                f"Discussed the offer with {c.first}; {c.she} authorized a counter at {money0(counter)}.",
            ])
            o2 = round(o1 * rng.uniform(1.4, 1.9) / 500) * 500
            e2 = self.comm(d2, "email", f"Claim {self.claim_no} - revised offer", [
                ("offer2", f"{self.insurer} increased its offer to {money0(o2)}."),
            ], [self.c_adjuster], [self.user_atty])
            self.offers.append((d2, o2))
            self.fact("last_offer", "offer", f"Latest offer {money0(o2)} on {iso(d2)}", [e2.ref("offer2")], value=float(o2))
            self.fact("first_offer", "offer", f"Initial offer {money0(o1)} on {iso(d1)}", [e.ref("offer1")], value=float(o1))
            self.qa.append({"q": "What is the most recent settlement offer?", "expect": [[money0(o2)]], "refs": [e2.ref("offer2")]})
            self.privileged += [money0(o1), money0(o2), money0(counter)]
            if p.stage == "Negotiation":
                self.event(self.today + timedelta(days=rng.randint(12, 30)), f"Mediation with {self.insurer}", hour=9)
        if level >= 3:
            filed = self.filed
            case_no = f"CV-{filed.year}-{rng.randint(1000, 9999):04d}"
            n = self.note(filed, "Suit filed", [
                ("filed", f"Summons and complaint filed in the {N.COURT}, case no. {case_no}."),
            ])
            self.fact("suit_filed", "filing", f"Suit filed {iso(filed)}, case no. {case_no}", [n.ref("filed")], value=iso(filed))
            self.comm(filed + timedelta(days=rng.randint(28, 40)), "email", f"{c.last} v. {self.defendant_name} - answer", [
                f"Attached is the verified answer on behalf of {self.defendant_name}.",
                "Our discovery demands will follow under separate cover.",
            ], [{"id": self.defense_id, "name": self.defense.name, "type": "Contact"}], [self.user_atty])
            self.event(self.today + timedelta(days=rng.randint(15, 40)), f"Deposition of {self.defendant_name}", hour=10)
            self.case_no = case_no
            self.qa.append({"q": "What is the court case number?", "expect": [[case_no]], "refs": [n.ref("filed")]})
        self.tracker_stage = p.stage

    # ------------------------------------------------------------------ tasks

    def write_tasks(self) -> None:
        c, p, rng = self.client, self.p, self.rng
        suit = p.stage == "Litigation"
        sol = self.task(f"Statute of limitations - {c.last} v. {self.defendant_name}",
                        "File suit before this date unless the claim resolves.", self.sol, suit, sol=True)
        self.fact("sol", "deadline", f"Statute of limitations {iso(self.sol)}", [sol.ref("name")], value=iso(self.sol))
        self.qa.append({"q": "When does the statute of limitations run?",
                        "expect": [[longdate(self.sol), iso(self.sol), us(self.sol)]], "refs": [sol.ref("name")]})
        self.task(f"By client: {c.name} - Return signed HIPAA authorizations", "Needed for records requests.",
                  self.open_date + timedelta(days=7), True)
        for prv in self.providers.values():
            if prv.records:
                self.task(f"By medical provider: {prv.name} - Send complete records and itemized bill",
                          "Request sent with signed authorization.", self.open_date + timedelta(days=rng.randint(30, 60)), True)
        if p.has("missing_records"):
            ch = self.providers["chiro"]
            t = self.task(f"By medical provider: {ch.name} - Send complete treatment records",
                          "Request sent with signed authorization.", self.today + timedelta(days=rng.randint(7, 20)), False)
            self.plants_written.append("missing_records")
            self.gaps.append({"id": "missing_records", "kind": "missing_records", "accept": ["records", "records_for_bill"],
                              "entity": ch.name, "difficulty": "explicit",
                              "summary": f"{ch.name} treated and billed the client; no records from {ch.name} are in the file.",
                              "refs": [t.ref("name")]})
            self.gaps.append({"id": "waiting_chiro", "kind": "dependency", "accept": ["dependency"], "entity": ch.name,
                              "difficulty": "explicit", "overdue": False, "summary": t.anchors["name"], "refs": [t.ref("name")]})
        if p.has("bill_without_records"):
            uc = self.providers["urgent"]
            self.plants_written.append("bill_without_records")
            self.gaps.append({"id": "bill_without_records", "kind": "missing_records", "accept": ["records_for_bill", "records"],
                              "entity": uc.name, "difficulty": "explicit",
                              "summary": f"A bill from {uc.name} is in the file with no treatment records.", "refs": []})
        if p.has("records_without_bill"):
            pt = self.providers["pt"]
            self.plants_written.append("records_without_bill")
            self.gaps.append({"id": "records_without_bill", "kind": "bill", "accept": ["bill"], "entity": pt.name,
                              "difficulty": "explicit",
                              "summary": f"Records from {pt.name} are in the file with no bill or charge entry.", "refs": []})
        if p.has("overdue_request"):
            target = self.providers["ortho"]
            t = self.task(f"By medical provider: {target.name} - Send updated itemized billing ledger (second request)",
                          "First request went out with the records request.", self.today - timedelta(days=rng.randint(18, 30)), False)
            self.plants_written.append("overdue_request")
            self.gaps.append({"id": "overdue_request", "kind": "dependency", "accept": ["dependency"], "entity": target.name,
                              "difficulty": "explicit", "overdue": True, "summary": t.anchors["name"], "refs": [t.ref("name")]})
        if p.stage == "Treatment":
            self.task("Order updated records after the next ortho visit", "Before preparing the claim package.",
                      self.today + timedelta(days=rng.randint(25, 40)), False)
        if p.has("imaging_missing"):
            self.plants_written.append("imaging_missing")
            self.gaps.append({"id": "imaging_missing", "kind": "imaging", "accept": ["imaging"], "difficulty": "explicit",
                              "summary": f"The {self.elective['study']} is discussed in the file; no imaging report is in it.",
                              "refs": [self.mri_note.ref("mri")]})

    # ------------------------------------------------------------------ records requests

    def write_records_flow(self) -> None:
        c, rng = self.client, self.rng
        for prv in self.providers.values():
            if not prv.visits:
                continue
            req = max(self.open_date, min(prv.visits)) + timedelta(days=rng.randint(8, 16))
            self.comm(req, "email", f"Records request - {c.name}", [
                f"Please send complete records and an itemized bill for {c.name}, date of birth {us(self.client_dob)}, "
                f"for all dates of service beginning {us(min(prv.visits))}.",
                "A signed HIPAA authorization is attached.",
            ], [self.user_para], [self.c_provider(prv.key)])
            if prv.records:
                self.comm(req + timedelta(days=rng.randint(18, 35)), "email", f"Re: Records request - {c.name}", [
                    f"Records for {c.name} are attached.",
                ], [self.c_provider(prv.key)], [self.user_para])

    # ------------------------------------------------------------------ filler: client calls and file reviews

    def write_filler(self) -> None:
        c, rng = self.client, self.rng
        topics = [
            f"Called {c.first} to confirm {c.her} mailing address. No changes.",
            f"{c.first} called to say {c.her} car repairs are finished and the rental is returned.",
            f"{c.first} asked about mileage reimbursement for medical appointments; told {c.her} to keep a log.",
            f"Returned {c.first}'s call about the claim process and expected next steps.",
            f"{c.first} confirmed {c.she} received the copies of {c.her} signed authorizations.",
            f"{c.first} called with a new cell number; contact record updated.",
            f"Left a voicemail for {c.first} to schedule a file review meeting.",
            f"{c.first} asked whether {c.she} can post about the case online; advised {c.her} not to.",
            f"{c.first} asked how settlement funds are usually paid out; explained the trust account process.",
            f"{c.first} sent a photo of {c.her} appointment card and asked us to keep it with the file.",
            f"Called {c.first} to confirm {c.her} email address for document delivery.",
            f"{c.first} asked whether {c.her} employer can see the file; explained confidentiality.",
            f"{c.first} called with questions about a letter from {c.her} health plan; reviewed it together.",
        ]
        n = 12 if self.full else 4
        span = (self.today - self.open_date).days
        picks = rng.sample(topics, n)
        for i, text in enumerate(picks):
            d = self.open_date + timedelta(days=int(span * (i + 1) / (n + 1)) + rng.randint(-5, 5))
            inbound = rng.random() < 0.5
            self.comm(d, "phone", f"Call {'from' if inbound else 'with'} {c.first}", [text],
                      [self.c_client] if inbound else [self.user_para], [self.user_para] if inbound else [self.c_client])
        last = self.today - timedelta(days=rng.randint(4, 12))
        self.comm(last, "email", f"Update for {c.first}", [f"Sent {c.first} a written update on the file and next steps."],
                  [self.user_para], [self.c_client])
        if self.full and not self.premises:
            self.note(self.open_date + timedelta(days=rng.randint(30, 45)), "Property damage", [
                f"{self.insurer} paid the property damage claim for {c.first}'s {self.client_vehicle}; rental costs were reimbursed.",
            ])
        if self.full:
            self.note(self.open_date + timedelta(days=rng.randint(12, 20)), "Government benefits screening", [
                f"Confirmed {c.first} is not a Medicare or Medicaid beneficiary, so no government lien is expected.",
            ])
            self.note(self.open_date + timedelta(days=rng.randint(3, 6)), "Photographs", [
                f"{c.first} sent photographs of the scene and of {c.her} bruising; saved to the file.",
            ])
            for k in range(3):
                d = self.open_date + timedelta(days=int(span * (k + 1) / 4))
                self.note(d, "File review", [f"Reviewed the file with {N.ATTORNEY}. Contact information and authorizations are current."])
        # firm costs (not provider bills)
        if self.police_report:
            self.expense(self.open_date + timedelta(days=10), 22.0, "Police report copy fee")
        for prv in self.providers.values():
            if prv.records:
                self.expense(self.open_date + timedelta(days=rng.randint(35, 70)), self.amount(25, 65), f"Records copy fee - {prv.name}")
        if self.p.stage == "Litigation":
            self.expense(self.filed, 435.0, "Court filing fee")
            self.expense(self.filed + timedelta(days=9), 95.0, "Process server")

    # ------------------------------------------------------------------ documents

    def letterhead(self, prv: Provider) -> list[str]:
        return [prv.name, f"{self.street()}  |  Phone {self.phone()}  |  Fax {self.phone()}"]

    def patient_block(self, b: DocBuilder, dos: date) -> None:
        c = self.client
        b.add(f"Patient: {c.name}    DOB: {us(self.client_dob)}    Date of service: {us(dos)}")

    def write_documents(self) -> None:
        c, p, rng, pr = self.client, self.p, self.rng, self.providers
        dr = self.ortho_dr
        # intake questionnaire
        b = self.doc("Intake - Client Questionnaire.pdf", "Intake", self.open_date,
                     letterhead=[N.FIRM, "New client questionnaire"])
        b.add("Client information", "h")
        for k, v in [("Name", c.name), ("Date of birth", us(self.client_dob)), ("Employer", self.employer),
                     ("Occupation", self.job), ("Health insurance", self.plan_name)]:
            b.field(k, v)
        b.add("About the incident", "h", space_before=6)
        b.field("Date", longdate(self.incident))
        b.field("Location", self.location)
        b.add(self.mechanism_text())
        b.add("Injuries and treatment", "h", space_before=6)
        b.add("Where are you hurt? " + "; ".join(i["short"] for i in self.injuries) + ".")
        pg = b.add("Have you ever injured these body parts before? No.")
        self.intake_doc_denial = self.doc_ref(b, pg, "Have you ever injured these body parts before? No.")
        b.add("Signature: on file", space_before=10)
        # retainer
        b = self.doc("Retainer Agreement.pdf", "Intake", self.open_date, letterhead=[N.FIRM, "Contingency fee agreement"])
        b.add(f"Client {c.name} retains {N.FIRM} to pursue claims arising from the incident of {longdate(self.incident)}.")
        b.add("The attorney fee is 33.3% of any gross recovery before suit is filed and 40% after.", space_before=4)
        b.add("Costs advanced by the firm are repaid from the recovery after the fee is calculated.", space_before=4)
        b.add("Client may end this agreement at any time in writing.", space_before=4)
        # police report (scanned)
        if self.police_report:
            rep = f"{self.incident.year % 100:02d}-{rng.randint(10000, 99999)}"
            b = self.doc(f"Police Report - {N.POLICE}.pdf", "Police Report", self.open_date + timedelta(days=12), scan=True,
                         letterhead=[N.POLICE, "Traffic Collision Report"])
            b.field("Report no.", rep)
            pg = b.field("Date of collision", us(self.incident))
            self.police_ref = self.doc_ref(b, pg, f"Date of collision: {us(self.incident)}")
            b.field("Time", self.hour)
            b.field("Location", self.location)
            b.add("Party 1", "h", space_before=4)
            b.add(f"{self.defendant_name}, driver of {self.defendant_vehicle}. Insurer: {self.insurer}.")
            b.add("Party 2", "h", space_before=4)
            b.add(f"{c.name}, " + ("bicyclist." if p.mechanism == "left_turn" else f"driver of {self.client_vehicle}."))
            b.add("Narrative", "h", space_before=4)
            b.add(self.mechanism_text().replace(c.first, "Party 2", 1))
            b.add(f"Witness {self.witness.name} gave a statement consistent with Party 2.")
            b.add("Party 1 was cited for failure to yield.", space_before=4)
            if self.full:
                b.new_page(scan=True)
                b.add("Statements", "h")
                b.add(f"Party 1 stated the light was yellow when {self.defendant.she} entered the intersection.")
                b.add("Party 2 stated the light was green and the other vehicle did not slow down.")
                b.add(f"Witness {self.witness.name} stated Party 1 entered on a red light.")
                b.add(f"Reporting officer: Officer {self.person().last}, badge {rng.randint(1000, 9999)}.")
            self.fact("police_report", "client_event", "Police report confirms the incident date", [self.police_ref])
        # ER records: page 1 text, page 2 scanned
        er = pr["er"]
        b = self.doc(f"{er.name} - Emergency Department Records.pdf", "Medical Records", self.open_date + timedelta(days=20),
                     letterhead=self.letterhead(er))
        b.add("Emergency Department Physician Note", "h")
        self.patient_block(b, self.incident)
        b.add(f"Chief complaint: pain after {'a fall' if self.premises else 'a motor vehicle collision'} today.")
        b.add("Exam: alert and oriented; tenderness at the injured areas; neurovascular status intact.")
        dx_refs = {}
        for inj in self.injuries:
            line = f"Diagnosis: {inj['dx']} ({inj['icd']})"
            pg = b.add(line)
            dx_refs[inj["region"]] = self.doc_ref(b, pg, line)
        b.add("Disposition: discharged home with follow-up with orthopedics.", space_before=4)
        b.new_page(scan=True)
        b.add("Discharge instructions", "h")
        self.patient_block(b, self.incident)
        b.add("Rest, ice and over-the-counter pain relief as directed. Return for worsening symptoms.")
        imp = f"Impression: {self.injuries[0]['dx']}."
        b.add(imp)
        for inj in self.injuries:
            self.fact(f"injury_{inj['region']}", "injury", inj["dx"], [dx_refs[inj["region"]]], value=inj["icd"])
        self.qa.append({"q": "What injuries were diagnosed at the emergency department?",
                        "expect": [[self.injuries[0]["dx"].split(" with ")[0]]], "refs": [dx_refs[self.injuries[0]["region"]]]})
        # ER itemized bill
        b = self.doc(f"{er.name} - Itemized Bill.pdf", "Bills", self.open_date + timedelta(days=30), letterhead=self.letterhead(er))
        b.add("Itemized statement", "h")
        b.add(f"Patient: {c.name}    Account: {rng.randint(1000000, 9999999)}")
        for day, amt, what in er.charges:
            b.add(f"{us(day)}   {what}   {money(amt)}", "mono")
        b.add(f"Total charges: {money(er.total)}", space_before=4)
        # ortho office notes, some pages scanned
        ortho = pr["ortho"]
        b = self.doc(f"{ortho.name} - Office Notes.pdf", "Medical Records", self.discharge + timedelta(days=12),
                     letterhead=self.letterhead(ortho))
        visits = [v for v in ortho.visits if v not in (self.acute_date, self.proc_date)]
        for k, v in enumerate(visits):
            if k:
                b.new_page(scan=(k % 2 == 1))
            b.add("Orthopedic consultation" if k == 0 else "Orthopedic follow-up", "h")
            self.patient_block(b, v)
            b.add(f"Provider: {dr}")
            b.add(f"Vitals: BP {rng.randint(112, 138)}/{rng.randint(70, 88)}, pulse {rng.randint(62, 88)}, "
                  f"pain {rng.randint(3, 7)}/10.")
            if k == 0:
                b.add(f"History: injured on {us(self.incident)}. " + self.mechanism_text().split(". ")[0].rstrip(".") + ".")
            b.add(f"Exam: tenderness over the {self.elective['short']}; strength 4/5; sensation intact distally.")
            if v > self.mri_date:
                b.add(f"Imaging reviewed: {self.elective['study']} shows {self.elective['finding']}.")
            for inj in self.injuries:
                if inj["region"] != "head":
                    b.add(f"Assessment: {inj['dx']} ({inj['icd']})")
            if v == self.rec_date:
                line = f"Plan: recommend {self.elective['proc']}."
                pg = b.add(line)
                self.ortho_rec_ref = self.doc_ref(b, pg, line)
                next((f for f in self.gold_facts if f["id"] == "procedure_recommended"))["refs"].append(self.ortho_rec_ref)
            else:
                b.add("Plan: continue physical therapy and home exercise; follow up in four to six weeks.")
        # operative reports
        for when, proc in [(self.acute_date, self.acute and self.acute["proc"]), (self.proc_date, self.elective["proc"])]:
            if not when:
                continue
            b = self.doc(f"{ortho.name} - Operative Report {us(when).replace('/', '-')}.pdf", "Medical Records",
                         when + timedelta(days=10), letterhead=self.letterhead(ortho))
            b.add("Operative report" if "injection" not in proc else "Procedure note", "h")
            self.patient_block(b, when)
            b.add(f"Surgeon: {dr}")
            line = f"Procedure performed: {proc}."
            pg = b.add(line)
            key = "procedure_performed" if when == self.proc_date else "acute_surgery"
            fact = next((f for f in self.gold_facts if f["id"] == key), None)
            if fact:
                fact["refs"].append(self.doc_ref(b, pg, line))
            b.add("The patient tolerated the procedure well and was discharged the same day.")
        # imaging report
        if "imaging" in pr:
            im = pr["imaging"]
            title = self.elective["study"].replace("MRI of the ", "").title()
            b = self.doc(f"{im.name} - MRI Report {title}.pdf", "Medical Records", self.mri_date + timedelta(days=6),
                         letterhead=self.letterhead(im))
            b.add(f"{self.elective['study'].replace('MRI of the', 'MRI')} without contrast", "h")
            self.patient_block(b, self.mri_date)
            b.add(f"Clinical history: pain after an injury on {us(self.incident)}.")
            b.add("Technique: multiplanar multisequence imaging was performed.")
            line = f"Impression: {self.elective['finding']}."
            pg = b.add(line)
            next(f for f in self.gold_facts if f["id"] == "mri")["refs"].append(self.doc_ref(b, pg, line))
        # PT records (scanned daily notes)
        pt = pr["pt"]
        b = self.doc(f"{pt.name} - Physical Therapy Records.pdf", "Medical Records", self.discharge + timedelta(days=8),
                     letterhead=self.letterhead(pt))
        b.add("Physical therapy initial evaluation", "h")
        self.patient_block(b, pt.visits[0])
        b.add(f"Assessment: deficits consistent with {self.primary['dx']}.")
        b.add(f"Plan: two visits per week for {len(pt.visits) // 2} weeks.")
        b.new_page(scan=True)
        b.add("Physical therapy progress note", "h")
        self.patient_block(b, pt.visits[len(pt.visits) // 2])
        b.add(f"Visit {len(pt.visits) // 2} of {len(pt.visits)}. Strength and range of motion improving.")
        b.add("Assessment: progressing toward goals; continue plan of care.")
        if self.full:
            for k in (len(pt.visits) // 4, (3 * len(pt.visits)) // 4):
                b.new_page(scan=True)
                b.add("Physical therapy daily note", "h")
                self.patient_block(b, pt.visits[k])
                b.add(f"Visit {k + 1} of {len(pt.visits)}. Manual therapy, therapeutic exercise and neuromuscular re-education.")
                b.add("Patient tolerated treatment with mild soreness afterward.")
                b.add("Assessment: functional limits improving; continue two visits per week.")
        if not p.has("records_without_bill") and self.full:
            b = self.doc(f"{pt.name} - Bill.pdf", "Bills", self.discharge + timedelta(days=8), letterhead=self.letterhead(pt))
            b.add("Statement of charges", "h")
            b.add(f"Patient: {c.name}")
            for day, amt, what in pt.charges:
                b.add(f"through {us(day)}   {what}   {money(amt)}", "mono")
            b.add(f"Total charges: {money(pt.total)}", space_before=4)
        # chiro records
        if "chiro" in pr and pr["chiro"].records:
            ch = pr["chiro"]
            b = self.doc(f"{ch.name} - Treatment Records.pdf", "Medical Records", max(ch.visits) + timedelta(days=15), scan="fax",
                         letterhead=self.letterhead(ch))
            b.add("Chiropractic treatment summary", "h")
            self.patient_block(b, ch.visits[0])
            b.add(f"Visits: {len(ch.visits)} from {us(ch.visits[0])} to {us(ch.visits[-1])}.")
            b.add("Assessment: cervical and lumbar segmental dysfunction with muscle spasm.")
            if self.full:
                b.new_page()
                b.add("Visit log", "h")
                for v in ch.visits[:12]:
                    b.add(f"{us(v)}   adjustment, electrical stimulation, hot pack", "mono")
        # urgent care bill only
        if "urgent" in pr:
            uc = pr["urgent"]
            b = self.doc(f"{uc.name} - Bill.pdf", "Bills", uc.visits[0] + timedelta(days=40), letterhead=self.letterhead(uc))
            b.add("Patient statement", "h")
            b.add(f"Patient: {c.name}    Date of service: {us(uc.visits[0])}")
            for day, amt, what in uc.charges:
                b.add(f"{us(day)}   {what}   {money(amt)}", "mono")
            b.add(f"Balance due: {money(uc.total)}", space_before=4)
        # lien notice (scanned)
        b = self.doc(f"{self.plan_name} - Lien Notice.pdf", "Liens", self.lien_date, scan="fax",
                     letterhead=[self.plan_name, "Recovery Unit"])
        b.add("Notice of lien", "h")
        b.add(f"Member: {c.name}    Date of injury: {us(self.incident)}")
        line = f"Total lien amount: {money(self.lien)}"
        pg = b.add(line)
        next(f for f in self.gold_facts if f["id"] == "lien")["refs"].append(self.doc_ref(b, pg, line))
        b.add("Please protect this lien in any settlement and contact the Recovery Unit before disbursing funds.")
        # coverage letter
        b = self.doc(f"{self.insurer} - Coverage Letter.pdf", "Insurance", self.coverage_date, letterhead=[self.insurer, "Claims"])
        b.add(f"Re: Claim {self.claim_no}    Our insured: {self.defendant_name}")
        line = f"This letter confirms {self.limit_letter}."
        pg = b.add(line)
        next(f for f in self.gold_facts if f["id"] == "coverage")["refs"].append(self.doc_ref(b, pg, line))
        if p.has("limit_conflict"):
            next(x for x in self.contradictions if x["id"] == "limit_conflict")["refs"].append(self.doc_ref(b, pg, line))
        b.add(f"Sincerely, {self.adjuster.name}, Claims adjuster")
        # prior records (scanned): the latent contradiction
        if p.has("prior_injury"):
            pcp = self.pcp
            prior_day = self.incident - timedelta(days=rng.randint(420, 900))
            region = "lower_back" if self.elective["region"] == "lower_back" or self.premises else "neck"
            prior_dx = ("lumbar strain (S39.012A) after lifting boxes at work" if region == "lower_back"
                        else "cervical strain (S16.1XXA) after a fall at home")
            b = self.doc(f"{pcp.name} - Records {prior_day.year}.pdf", "Medical Records", self.open_date + timedelta(days=50),
                         scan="fax", letterhead=[pcp.name, f"{self.street()}  |  Phone {self.phone()}"])
            b.add("Office visit", "h")
            self.patient_block(b, prior_day)
            b.add(f"Provider: {pcp.doctor}")
            b.add(f"Chief complaint: {'low back' if region == 'lower_back' else 'neck'} pain for one week.")
            line = f"Assessment: {prior_dx}."
            pg = b.add(line)
            prior_ref = self.doc_ref(b, pg, line)
            b.add("Plan: home exercise and follow up as needed.")
            self.fact("prior_record", "injury", f"Pre-incident {prior_dx.split(' (')[0]} on {iso(prior_day)}", [prior_ref],
                      value=iso(prior_day), entity=pcp.name)
            self.plants_written.append("prior_injury")
            self.contradictions.append({"id": "prior_injury", "kind": "prior_injury", "accept": ["semantic", "sequence", "flagged"],
                                        "difficulty": "latent", "values": ["denies prior injuries", iso(prior_day)],
                                        "summary": f"The client denies prior injuries; {pcp.name} treated a {prior_dx.split(' (')[0]} on {iso(prior_day)}.",
                                        "refs": [self.intake.ref("denial"), self.cf_prior.ref("value"), prior_ref,
                                                 self.intake_doc_denial]})
            self.privileged.append(prior_dx.split(" (")[0])
        # wage letter
        b = self.doc(f"{self.employer} - Wage Verification.pdf", "Correspondence", self.incident + timedelta(days=7 * self.weeks_out + 20),
                     letterhead=[self.employer, "Human Resources"])
        b.add(f"{c.name} is employed as a {self.job} at {money0(self.weekly_wage)} per week.")
        b.add(f"{c.she.capitalize()} missed {self.weeks_out} weeks of work after {c.her} injury.")
        # demand letter
        if self.demand_date:
            b = self.doc(f"Demand Letter - {self.insurer}.pdf", "Correspondence", self.demand_date, letterhead=[N.FIRM, N.ATTORNEY])
            b.add(f"Re: {c.name}    Claim {self.claim_no}    Date of loss {us(self.incident)}")
            b.add(f"This office demands {money0(self.demand_amount)} to settle all claims of {c.name}.", space_before=4)
            b.add(f"Medical specials to date total {money(self.specials_cf_value)}; lost wages total {money(self.lost_wages)}.")
            b.add("Itemized bills and records are enclosed.")
            if self.full:
                b.new_page()
                b.add("Medical specials", "h")
                for prv in pr.values():
                    if prv.in_tally and prv.charges:
                        b.add(f"{prv.name}   {money(prv.total)}", "mono")
                b.add(f"Total   {money(self.specials_cf_value)}", "mono", space_before=4)
        if self.full and not self.premises:
            b = self.doc(f"Repair Estimate - {self.client_vehicle}.pdf", "Property Damage", self.open_date + timedelta(days=15),
                         letterhead=[f"{self.person().last} Collision Repair", f"{self.street()}  |  Phone {self.phone()}"])
            b.add(f"Vehicle: {self.client_vehicle}    Owner: {c.name}")
            parts = [("Driver door shell and outer panel", 1840.0), ("Driver side B-pillar repair", 2260.0),
                     ("Refinish and blend", 1135.0), ("Labor", 1960.0)]
            for what, amt in parts:
                b.add(f"{what}   {money(amt)}", "mono")
            b.add(f"Estimate total: {money(sum(a for _, a in parts))}", space_before=4)
        if p.stage == "Litigation":
            b = self.doc("Summons and Complaint.pdf", "Pleadings", self.filed, letterhead=[N.COURT, f"Case no. {self.case_no}"])
            b.add(f"{c.name}, Plaintiff, v. {self.defendant_name}, Defendant.", "h")
            b.add("Complaint for damages: negligence.", space_before=4)
            b.add(f"1. On {longdate(self.incident)}, Defendant negligently caused the incident at {self.location}.")
            b.add("2. As a direct result, Plaintiff suffered injuries including " + "; ".join(i["dx"] for i in self.injuries) + ".")
            b.add("Plaintiff demands judgment for damages, costs and further relief the court finds just.")

    # ------------------------------------------------------------------ Q&A extras

    def write_qa(self) -> None:
        c = self.client
        self.qa.append({"q": f"Where does {c.first} work?", "expect": [[self.employer]],
                        "refs": [next(f for f in self.gold_facts if f["id"] == "lost_wages")["refs"][0]]})
        self.qa.append({"q": "Which body parts were injured?",
                        "expect": [[i["short"].split()[-1], i["region"].replace("_", " ")] for i in self.injuries if i["region"] != "head"],
                        "refs": [self.intake.ref("inj")]})

    # ------------------------------------------------------------------ output

    def assemble(self) -> dict[str, Any]:
        p, c = self.p, self.client
        matter_id = f"fixture-{p.case_id}"
        docs = [b.spec() for b in self.docs]
        bundle = {
            "matter": {"id": matter_id, "display_number": f"{seed_of(p.case_id) % 90000 + 10000:05d}-{c.last}",
                       "description": f"{c.name} v. {self.defendant_name} - "
                                      f"{'premises' if self.premises else 'motor vehicle'} injury {iso(self.incident)}",
                       "status": "Open", "open_date": iso(self.open_date), "close_date": None,
                       "statute_of_limitations": iso(self.sol), "stage": CLIO_STAGE_FOR[p.stage],
                       "practice_area": "Personal Injury", "responsible_attorney": N.ATTORNEY,
                       "client_id": self.client_id, "client_name": c.name},
            "stages": CLIO_STAGES,
            "custom_fields": self.custom_fields,
            "contacts": self.contacts,
            "notes": sorted(self.notes, key=lambda x: x["date"]),
            "communications": sorted(self.comms, key=lambda x: x["date"]),
            "tasks": self.tasks,
            "calendar": sorted(self.calendar, key=lambda x: x["start_at"]),
            "expenses": sorted(self.expenses, key=lambda x: x["date"]),
        }
        ocr = {d["id"]: {str(i + 1): page_text(pg) for i, pg in enumerate(d["pages"]) if pg["scan"]} for d in docs}
        bills = {prv.name: prv.total for prv in self.providers.values() if prv.charges}
        gold = {
            "case_id": p.case_id, "split": p.split, "mechanism": p.mechanism, "plants": sorted(p.plants),
            "anchor_date": iso(self.today),
            "incident_date": iso(self.incident), "stage": self.tracker_stage, "clio_stage": CLIO_STAGE_FOR[p.stage],
            "client": c.name, "defendant": self.defendant_name,
            "injuries": [{"region": i["region"], "side": i["side"], "dx": i["dx"], "icd10": i["icd"]} for i in self.injuries],
            "money": {
                "case_value": float(self.case_value), "specials_field": self.specials_cf_value,
                "provider_bills": bills, "provider_sum": round(sum(bills.values()), 2),
                "coverage_per_person": float(self.limit_pp), "coverage_confirmed": True,
                "liens": {self.plan_name: self.lien}, "lost_wages": self.lost_wages,
                "firm_spend": round(sum(e["total"] for e in self.expenses if "treatment charges" not in e["note"]), 2),
                "offers": [{"date": iso(d), "amount": float(a)} for d, a in self.offers],
            },
            "facts": self.gold_facts,
            "contradictions": self.contradictions,
            "gaps": self.gaps,
            "qa": self.qa,
            "privileged": sorted(set(self.privileged)),
            "provider_private": {prv.name: [money(prv.total)] for prv in self.providers.values() if prv.charges},
            "ocr_truth": {k: v for k, v in ocr.items() if v},
        }
        return {"case": {"case_id": p.case_id, "generator": "casegen/1", "bundle": bundle, "documents": docs}, "gold": gold}


def build_case(profile: Profile, anchor: date) -> dict[str, Any]:
    return CaseWriter(profile, anchor).build()
