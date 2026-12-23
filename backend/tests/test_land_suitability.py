import pytest
from fastapi import HTTPException

from app.services.land_suitability import classify_suitability, require_suitable_for_analysis


def _proportions(**changes):
    values = {"water": .02, "trees": .2, "grass": .15, "flooded_vegetation": .01,
              "crops": .3, "shrub_and_scrub": .05, "built": .02, "bare_ground": .25,
              "snow_and_ice": 0.0}
    values.update(changes)
    return values


def test_agricultural_cover_allows_orchard_fallow_and_bare_soil():
    for proportions in (_proportions(), _proportions(trees=.65, crops=.05, bare_ground=.2),
                        _proportions(bare_ground=.7, crops=.02, trees=.05)):
        result = classify_suitability(observations=8, valid_coverage_pct=91, proportions=proportions)
        assert result["status"] == "compatible"


@pytest.mark.parametrize("proportions,reason", [
    (_proportions(built=.72, crops=.05, bare_ground=.04, trees=.05, grass=.04, shrub_and_scrub=.04), "predominantly_built_up"),
    (_proportions(water=.7, crops=.05, bare_ground=.04, trees=.05, grass=.04, shrub_and_scrub=.04), "predominantly_water"),
])
def test_built_and_water_dominated_plots_are_incompatible(proportions, reason):
    result = classify_suitability(observations=8, valid_coverage_pct=92, proportions=proportions)
    assert result["status"] == "incompatible" and result["reason"] == reason
    with pytest.raises(HTTPException) as error:
        require_suitable_for_analysis(result, confirmed_uncertain=True)
    assert error.value.status_code == 422


def test_low_observation_quality_is_uncertain_and_requires_explicit_confirmation():
    result = classify_suitability(observations=1, valid_coverage_pct=30, proportions=_proportions())
    assert result["status"] == "uncertain"
    with pytest.raises(HTTPException) as error:
        require_suitable_for_analysis(result, confirmed_uncertain=False)
    assert error.value.status_code == 409
    require_suitable_for_analysis(result, confirmed_uncertain=True)


def test_unavailable_is_not_fabricated_as_compatible():
    result = classify_suitability(observations=0, valid_coverage_pct=None, proportions=None)
    assert result["status"] == "unavailable"
    with pytest.raises(HTTPException):
        require_suitable_for_analysis(result, confirmed_uncertain=False)


def test_incompatible_land_can_be_saved_but_not_analyzed():
    urban = classify_suitability(observations=9, valid_coverage_pct=95,
                                 proportions=_proportions(built=.8, water=.01, crops=.02, bare_ground=.02, trees=.05, grass=.05, shrub_and_scrub=.05))
    require_suitable_for_analysis(urban, confirmed_uncertain=False, block_incompatible=False)
