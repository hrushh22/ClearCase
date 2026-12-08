"""Fact extraction with CaseTune (https://github.com/hrushh22/CaseTune), a small model post-trained for this job.

Set CASETUNE_URL to an OpenAI-compatible server (vLLM or llama.cpp) running it. Case text then goes only to that
server. The prompt below is the one the model was trained with, so it must not be reworded.
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from ..config import env

SYSTEM = """You read one source from a personal-injury case file and list the facts it states.

Reply with a JSON list and nothing else. Each element has:
  "field": one of the fields below
  "value": dates as YYYY-MM-DD, money as digits with two decimals, other values as written
  "quote": the exact words from the source that state the value, at most 40 words
  "source_id" and "page": copied from the source header

Fields:
- client_name: the firm's injured client
- defendant_name: the person or business said to be at fault
- provider_name: a medical provider that treated the client
- insurer_name: the liability insurer
- lienholder_name: a health plan or payer asserting a lien
- claim_number: the liability insurer's claim number for this incident
- incident_date: the date of the incident
- service_date: a date the client was actually seen or treated
- filing_deadline: the statute of limitations date
- billed_amount: total charges billed by a medical provider
- policy_limit: bodily-injury limit per person
- lien_amount: amount of the lien
- demand_amount: settlement amount the firm demanded
- offer_amount: settlement amount the insurer offered
- lost_wages: wages lost because of the incident
- icd10_code: an ICD-10 diagnosis code
- diagnosis: a diagnosed injury
- recommended_procedure: a procedure recommended but not yet reported as done
- performed_procedure: a procedure reported as done
- incident_description: how the incident happened
- prior_condition: an injury or condition from before the incident

List each distinct value once. Extract only what the source states. Dates of birth, letter dates, future appointments, fees, estimates and other amounts that match no field are not facts. If there is nothing, reply []."""

# CaseTune field -> (ClearCase fact type, label)
FIELDS: dict[str, tuple[str, str]] = {
    "client_name": ("contact", "Client"), "defendant_name": ("contact", "Defendant"),
    "provider_name": ("provider", "Provider"), "insurer_name": ("coverage", "Insurer"),
    "lienholder_name": ("lien", "Lienholder"), "claim_number": ("coverage", "Claim number"),
    "incident_date": ("client_event", "Incident date"), "service_date": ("treatment", "Date of service"),
    "filing_deadline": ("deadline", "Filing deadline"), "billed_amount": ("bill", "Billed"),
    "policy_limit": ("coverage", "Per-person policy limit"), "lien_amount": ("lien", "Lien"),
    "demand_amount": ("demand", "Demand"), "offer_amount": ("offer", "Offer"), "lost_wages": ("other", "Lost wages"),
    "icd10_code": ("injury", "ICD-10"), "diagnosis": ("injury", "Diagnosis"),
    "recommended_procedure": ("treatment", "Recommended"), "performed_procedure": ("treatment", "Performed"),
    "incident_description": ("client_event", "Account"), "prior_condition": ("risk", "Before the incident"),
}
MONEY = {"billed_amount", "policy_limit", "lien_amount", "demand_amount", "offer_amount", "lost_wages"}
DATES = {"incident_date", "service_date", "filing_deadline"}


def url() -> str:
    return env("CASETUNE_URL").rstrip("/")


def enabled() -> bool:
    return bool(url())


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()


def complete(source_type: str, source_id: str, page: int | None, text: str) -> str:
    user = f"source_id: {source_id}\npage: {json.dumps(page)}\nkind: {source_type}\n\n{text}"
    body = {"model": env("CASETUNE_MODEL") or "casetune", "temperature": 0, "max_tokens": 1500,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]}
    response = httpx.post(f"{url()}/chat/completions", json=body, timeout=120)
    response.raise_for_status()
    return response.json()["choices"][0]["message"].get("content") or ""


def parse(completion: str, text: str) -> list[dict[str, Any]]:
    """The model's items, keeping only known fields whose quote really is in the source."""
    cleaned = re.sub(r"(?s)<think>.*?</think>", "", completion).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned)
    try:
        items = json.loads(cleaned)
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []
    haystack = _flat(text)
    return [i for i in items if isinstance(i, dict) and i.get("field") in FIELDS and isinstance(i.get("quote"), str)
            and i.get("value") not in (None, "") and _flat(i["quote"]) and _flat(i["quote"]) in haystack]


def to_fact(item: dict[str, Any], source_type: str, source_id: str, page: int | None) -> dict[str, Any]:
    name, value = item["field"], str(item["value"])
    ftype, label = FIELDS[name]
    amount = date = None
    if name in MONEY:
        try:
            amount = float(value.replace("$", "").replace(",", ""))
        except ValueError:
            pass
    if name in DATES and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        date = value
    shown = f"${amount:,.2f}" if amount is not None else value
    return {"type": ftype, "text": f"{label}: {shown}", "date": date, "amount": amount,
            "entity": value if name in ("provider_name", "lienholder_name", "insurer_name") else None,
            "source_type": source_type, "source_id": source_id, "page": page,
            "quote": " ".join(item["quote"].split()[:25]), "confidence": 0.8}


def extract(source_type: str, source_id: str, page: int | None, text: str) -> list[dict[str, Any]]:
    items = parse(complete(source_type, source_id, page, text), text)
    return [to_fact(i, source_type, source_id, page) for i in items]
