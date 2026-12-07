"""Claim-aligned cloud/local calibration comparison and agreement values."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def compute_cohens_kappa(
    compared: int,
    agreed: int,
    judge1_positive: int,
    judge2_positive: int,
) -> float | None:
    """Return chance-corrected Cohen's kappa for binary traceable/untraceable verdicts.

    Returns ``None`` when ``compared <= 0`` or when expected chance agreement
    ``p_e`` equals 1 (kappa is undefined when both judges assign the same
    verdict to every claim).
    """
    if compared <= 0:
        return None
    p_o = agreed / compared
    p1 = judge1_positive / compared
    p2 = judge2_positive / compared
    p_e = (p1 * p2) + ((1.0 - p1) * (1.0 - p2))
    if abs(1.0 - p_e) < 1e-12:
        return None
    return (p_o - p_e) / (1.0 - p_e)


def format_kappa(kappa: float | None) -> str:
    """Format Cohen's kappa for compact informational display."""
    return f"{kappa:.2f}" if kappa is not None else "n/a"


def summarize_judge_agreement(
    manifest: dict[str, object],
    counts: dict[str, int],
) -> dict[str, object]:
    """Summarize pooled raw judge agreement and Cohen's kappa for a baseline."""
    compared = int(counts.get("judge_agreement_compared", 0) or 0)
    agreed = int(counts.get("judge_agreement_agreed", 0) or 0)
    kappa_compared = int(counts.get("judge_agreement_kappa_compared", 0) or 0)
    cloud_traceable = int(counts.get("judge_agreement_cloud_traceable", 0) or 0)
    local_traceable = int(counts.get("judge_agreement_local_traceable", 0) or 0)
    source = "sidecars" if compared else "none"
    kappa: float | None = None
    if compared == 0:
        manifest_agreement = manifest.get("judge_agreement")
        if isinstance(manifest_agreement, dict):
            compared = int(manifest_agreement.get("compared", 0) or 0)
            agreed = int(manifest_agreement.get("agreed", 0) or 0)
            if compared:
                source = "manifest"
            raw_cloud = manifest_agreement.get("cloud_traceable")
            raw_local = manifest_agreement.get("local_traceable")
            if isinstance(raw_cloud, int) and isinstance(raw_local, int):
                kappa_compared = compared
                cloud_traceable = raw_cloud
                local_traceable = raw_local
            elif isinstance(manifest_agreement.get("cohens_kappa"), int | float):
                kappa = round(float(manifest_agreement["cohens_kappa"]), 3)
    if kappa is None and kappa_compared == compared and compared > 0:
        raw_kappa = compute_cohens_kappa(compared, agreed, cloud_traceable, local_traceable)
        kappa = round(raw_kappa, 3) if raw_kappa is not None else None
    rate = round(agreed / compared, 3) if compared else None
    return {
        "compared": compared,
        "agreed": agreed,
        "agreement_rate": rate,
        "cohens_kappa": kappa,
        "source": source,
    }


@dataclass(frozen=True)
class JudgeDisagreement:
    """Body-free pointer to one cloud-vs-local verdict disagreement."""

    claim_index: int
    cloud_verdict: str
    local_verdict: str

    def to_dict(self) -> dict[str, int | str]:
        """Serialize without copying claim text or source material."""
        return {
            "claim_index": self.claim_index,
            "cloud_verdict": self.cloud_verdict,
            "local_verdict": self.local_verdict,
        }


@dataclass(frozen=True)
class JudgeAgreement:
    """Cloud-vs-local agreement over claims both judges could decide."""

    compared: int
    agreed: int
    local_model: str
    disagreements: tuple[JudgeDisagreement, ...] = ()
    cloud_traceable: int | None = None
    local_traceable: int | None = None

    @property
    def agreement(self) -> float | None:
        """Return the agreement fraction, or no value without comparisons."""
        if not self.compared:
            return None
        return self.agreed / self.compared

    @property
    def cloud_traceable_rate(self) -> float | None:
        """Return the cloud judge's traceable share over compared claims."""
        if not self.compared or self.cloud_traceable is None:
            return None
        return self.cloud_traceable / self.compared

    @property
    def local_traceable_rate(self) -> float | None:
        """Return the local judge's traceable share over compared claims."""
        if not self.compared or self.local_traceable is None:
            return None
        return self.local_traceable / self.compared

    @property
    def cohens_kappa(self) -> float | None:
        """Return Cohen's kappa when per-judge traceable counts are available."""
        if self.cloud_traceable is None or self.local_traceable is None:
            return None
        return compute_cohens_kappa(
            self.compared,
            self.agreed,
            self.cloud_traceable,
            self.local_traceable,
        )


def compare_calibration_reports(
    cloud_report: Any,
    local_report: Any,
    *,
    local_model: str,
) -> JudgeAgreement:
    """Compare verdicts only when both reports describe the same sampled claims."""
    compared = agreed = cloud_traceable = local_traceable = 0
    disagreements: list[JudgeDisagreement] = []
    for index, (cloud, local) in enumerate(
        zip(cloud_report.results, local_report.results, strict=True)
    ):
        if cloud.claim != local.claim:
            raise ValueError("Judge comparison requires identical sampled claims")
        if cloud.verdict not in {"traceable", "untraceable"} or local.verdict not in {
            "traceable",
            "untraceable",
        }:
            continue
        compared += 1
        if cloud.verdict == "traceable":
            cloud_traceable += 1
        if local.verdict == "traceable":
            local_traceable += 1
        if cloud.verdict == local.verdict:
            agreed += 1
        else:
            disagreements.append(JudgeDisagreement(index, cloud.verdict, local.verdict))
    return JudgeAgreement(
        compared,
        agreed,
        local_model,
        tuple(disagreements),
        cloud_traceable=cloud_traceable,
        local_traceable=local_traceable,
    )
