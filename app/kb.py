"""Policy retrieval from the Bedrock Knowledge Base (the agent's search_policy tool).

PROJECT 2 RETRIEVAL, kept only for comparison (RETRIEVAL=kb). The final project searches
its own index (app/retrieval.py). The Knowledge Base itself (790LMARFA7, CloudFormation
stack gde-project2-kb) belongs to Project 2: it is built and removed by that project's
scripts, not from this folder. See ..\project 2 (repair triage): README.md ("Knowledge Base sources",
deployment), docs/PLAN.md D4 and D16 (S3 Vectors; 200-token chunks, top 4), infra/kb.yaml,
infra/deploy-kb.ps1 and infra/teardown-kb.ps1.

Every passage gets a short ID (S1, S2, ...) for the case, so the summary can cite
passages and the output check can confirm each citation was actually retrieved.
"""
import re
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath

import boto3

from app import config

# Friendly names for the sources a reviewer sees, keyed by file name in kb/.
SOURCE_NAMES = {
    "riverside-homes-repairs-policy.md": "Riverside Homes repairs policy",
    "awaabs-law-phase-1-guidance.pdf": "GOV.UK Awaab's Law Phase 1 guidance",
    "awaabs-law-phase-2-guidance.pdf": "GOV.UK Awaab's Law Phase 2 guidance",
    "awaabs-law-phase-2-hazards-triage.pdf": "GOV.UK Awaab's Law Phase 2 hazards triage guidance",
}


@dataclass
class Passage:
    id: str                 # S1, S2 ... unique within one case
    source: str             # friendly document name
    uri: str                # s3://bucket/kb/...
    page: int | None        # PDF page, if Bedrock reports one
    score: float
    text: str

    def as_dict(self) -> dict:
        return asdict(self)


def source_name(uri: str) -> str:
    """Friendly name; Riverside section files (riverside-RHP-13-...md) name their section."""
    name = PurePosixPath(uri).name
    section = re.match(r"riverside-RHP-(\d+)-", name)
    if section:
        return f"Riverside Homes repairs policy, RHP-{int(section.group(1))}"
    return SOURCE_NAMES.get(name, name)


def resolve_kb_id(ssm_client=None) -> str:
    if config.KB_ID:
        return config.KB_ID
    ssm = ssm_client or boto3.client("ssm", region_name=config.AWS_REGION)
    return ssm.get_parameter(Name=config.KB_ID_PARAMETER)["Parameter"]["Value"]


class PolicySearch:
    """Searches the Knowledge Base and numbers passages S1, S2 ... across one case."""

    def __init__(self, client=None, kb_id: str | None = None, results: int | None = None):
        self.client = client or boto3.client("bedrock-agent-runtime", region_name=config.AWS_REGION)
        self.kb_id = kb_id or resolve_kb_id()
        self.results = results or config.KB_RESULTS
        self.passages: dict[str, Passage] = {}      # every passage retrieved for this case
        self.queries: list[str] = []

    def search(self, query: str) -> list[Passage]:
        self.queries.append(query)
        response = self.client.retrieve(
            knowledgeBaseId=self.kb_id,
            retrievalQuery={"text": query},
            retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": self.results}},
        )
        found = []
        for item in response.get("retrievalResults", []):
            uri = item.get("location", {}).get("s3Location", {}).get("uri", "")
            text = item.get("content", {}).get("text", "")
            # The same chunk can come back for two queries: reuse its ID.
            existing = next((p for p in self.passages.values() if p.uri == uri and p.text == text), None)
            if existing:
                found.append(existing)
                continue
            page = item.get("metadata", {}).get("x-amz-bedrock-kb-document-page-number")
            passage = Passage(id=f"S{len(self.passages) + 1}", source=source_name(uri), uri=uri,
                              page=int(page) if page is not None else None,
                              score=round(float(item.get("score", 0.0)), 4), text=text)
            self.passages[passage.id] = passage
            found.append(passage)
        return found
