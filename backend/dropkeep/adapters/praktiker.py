"""Praktiker.bg adapter (Videolux Angular SSR storefront, same ng-state schema as Technopolis)."""

from __future__ import annotations

from dropkeep.adapters.base import SourceSpec
from dropkeep.adapters.technopolis import TechnopolisAdapter
from dropkeep.core.enums import FetchTier, SourceKind


class PraktikerAdapter(TechnopolisAdapter):
    spec = SourceSpec(
        country="BG",
        slug="praktiker",
        name="Praktiker",
        kind=SourceKind.RETAILER,
        base_url="https://praktiker.bg",
        default_tier=FetchTier.HTTP,
        rate_limit_rps=0.2,
        schedule_minutes=180,
        cache_ttl_seconds=3600,
        notes=(
            "Angular SSR storefront (Videolux platform, same ng-state TransferState "
            "JSON schema as Technopolis). Search route is /bg/search/<query>, "
            "pagination is ?currentPage=<0-indexed>."
        ),
    )
