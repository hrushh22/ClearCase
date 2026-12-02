"""The committed cases: one showcase case and three evaluation splits.

dev is for tuning. test is for reporting; its failures were inspected once (see docs/EVAL.md), so holdout was
added afterwards: cases generated after the last rule change and scored once, never used to choose anything.

Plants are the issues deliberately written into a case. Each plant appears in at least two cases of every
split, and each split has one case with no plants, to measure false alarms.
"""
from __future__ import annotations

from dataclasses import dataclass

PLANTS = {
    # contradictions
    "date_conflict": "the adjuster's email gives a different date of loss than the incident field",
    "amount_conflict": "a note states a provider total that differs from that provider's Clio charge entries",
    "limit_conflict": "the policy-limit field and the insurer's written confirmation state different per-person limits",
    "lien_conflict": "a note states the lien with transposed digits",
    "prior_injury": "the client denies prior injuries; pre-incident records show one (latent: nothing in the file says so)",
    "flagged_accounts": "a note records that the client gave different accounts of the incident",
    # gaps
    "missing_records": "a provider who treated and billed, with no records in the file",
    "bill_without_records": "a provider bill in the file with no treatment records",
    "records_without_bill": "treatment records with no bill or charge from that provider",
    "imaging_missing": "imaging discussed in the file, no imaging report",
    "procedure_pending": "a recommended procedure with no record it was scheduled or performed",
    "stated_absence": "the file itself says a document has not been obtained",
    "overdue_request": "an open request to a provider that is past due",
    "treatment_gap": "more than 150 days with no documented treatment",
}

STAGES = ["Treatment", "Demand sent", "Negotiation", "Litigation"]
MECHANISMS = ["rear_end", "intersection", "left_turn", "premises"]


@dataclass(frozen=True)
class Profile:
    case_id: str
    split: str
    mechanism: str
    stage: str
    plants: frozenset[str]
    size: str = "small"  # "full" for the showcase case

    def has(self, plant: str) -> bool:
        return plant in self.plants


def _p(case_id, split, mechanism, stage, plants, size="small") -> Profile:
    unknown = set(plants) - set(PLANTS)
    assert not unknown, unknown
    return Profile(case_id, split, mechanism, stage, frozenset(plants), size)


PROFILES: list[Profile] = [
    _p("demo", "demo", "intersection", "Negotiation",
       {"date_conflict", "amount_conflict", "limit_conflict", "lien_conflict", "prior_injury", "flagged_accounts",
        "missing_records", "bill_without_records", "records_without_bill", "procedure_pending", "overdue_request",
        "treatment_gap"}, size="full"),
    _p("dev-01", "dev", "rear_end", "Treatment",
       {"amount_conflict", "limit_conflict", "bill_without_records", "records_without_bill", "overdue_request"}),
    _p("dev-02", "dev", "intersection", "Demand sent",
       {"date_conflict", "lien_conflict", "flagged_accounts", "imaging_missing", "procedure_pending"}),
    _p("dev-03", "dev", "premises", "Negotiation",
       {"date_conflict", "flagged_accounts", "missing_records", "imaging_missing", "stated_absence", "treatment_gap"}),
    _p("dev-04", "dev", "left_turn", "Litigation",
       {"limit_conflict", "prior_injury", "missing_records", "bill_without_records", "procedure_pending", "overdue_request"}),
    _p("dev-05", "dev", "rear_end", "Demand sent", set()),
    _p("dev-06", "dev", "intersection", "Treatment",
       {"amount_conflict", "lien_conflict", "prior_injury", "records_without_bill", "stated_absence", "treatment_gap"}),
    _p("test-01", "test", "left_turn", "Negotiation",
       {"date_conflict", "amount_conflict", "missing_records", "records_without_bill", "procedure_pending", "treatment_gap"}),
    _p("test-02", "test", "rear_end", "Treatment",
       {"limit_conflict", "lien_conflict", "bill_without_records", "records_without_bill", "stated_absence"}),
    _p("test-03", "test", "premises", "Litigation",
       {"limit_conflict", "prior_injury", "flagged_accounts", "imaging_missing", "overdue_request"}),
    _p("test-04", "test", "intersection", "Demand sent",
       {"amount_conflict", "prior_injury", "bill_without_records", "stated_absence", "treatment_gap"}),
    _p("test-05", "test", "left_turn", "Treatment", set()),
    _p("test-06", "test", "rear_end", "Negotiation",
       {"date_conflict", "lien_conflict", "flagged_accounts", "missing_records", "imaging_missing", "procedure_pending",
        "overdue_request"}),
    _p("holdout-01", "holdout", "premises", "Demand sent",
       {"date_conflict", "prior_injury", "records_without_bill", "imaging_missing", "overdue_request", "treatment_gap"}),
    _p("holdout-02", "holdout", "rear_end", "Litigation",
       {"amount_conflict", "limit_conflict", "flagged_accounts", "missing_records", "procedure_pending"}),
    _p("holdout-03", "holdout", "left_turn", "Negotiation",
       {"lien_conflict", "prior_injury", "bill_without_records", "stated_absence", "imaging_missing"}),
    _p("holdout-04", "holdout", "intersection", "Treatment",
       {"date_conflict", "amount_conflict", "missing_records", "records_without_bill", "procedure_pending", "stated_absence"}),
    _p("holdout-05", "holdout", "premises", "Negotiation", set()),
    _p("holdout-06", "holdout", "rear_end", "Demand sent",
       {"limit_conflict", "lien_conflict", "prior_injury", "flagged_accounts", "bill_without_records", "overdue_request",
        "treatment_gap"}),
]

BY_ID = {p.case_id: p for p in PROFILES}
