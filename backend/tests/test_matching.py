from unittest.mock import AsyncMock

import pytest

from pricewatch.core.models import Offer, Product
from pricewatch.llm import matching


@pytest.mark.parametrize(
    "scores, expected_id", [([0.93, 0.98], 2), ([0.98, 0.93], 1), ([0.98, 0.98], 1)]
)
async def test_match_selects_highest_score_and_preserves_first_tie(
    monkeypatch, scores, expected_id
):
    products = [
        Product(id=i, title=f"candidate {i}", normalized_title=f"candidate {i}") for i in (1, 2)
    ]
    monkeypatch.setattr(matching, "_candidate_products", AsyncMock(return_value=products))
    monkeypatch.setattr(matching, "lexical_score", lambda a, b: scores[int(b[-1]) - 1])
    monkeypatch.setattr(matching, "model_code_overlap", lambda a, b: 0.0)
    offer = Offer(title="subject", normalized_title="subject", embedding=b"already embedded")

    result = await matching.match_offer(AsyncMock(), offer, use_llm=False)

    assert result.product_id == offer.product_id == expected_id
    assert result.score == max(scores)
    assert result.created is False
