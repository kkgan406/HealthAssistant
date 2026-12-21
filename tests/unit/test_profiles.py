import pytest

from healthassist.profiles import (
    AgeBand,
    ProfileFields,
    merge_profile_fields,
    supports_adult_evidence,
)


@pytest.mark.parametrize(
    ("age_band", "eligible"),
    [("18_64", True), ("65_plus", True), ("under_18", False), (None, False)],
)
def test_adult_reference_scope_requires_confirmed_adult_age(
    age_band: AgeBand | None, eligible: bool
) -> None:
    """FR-04, FR-08 / T17, T18."""
    assert (
        supports_adult_evidence(
            ProfileFields(age_band=age_band, allergy_status="reported")
        )
        is eligible
    )


def test_explicit_unknown_corrects_over_previous_report() -> None:
    """FR-08 / UC-07, T18."""
    previous = ProfileFields(age_band="18_64", allergy_status="reported")
    corrected = merge_profile_fields(previous, ProfileFields(allergy_status="unknown"))
    assert corrected == ProfileFields(age_band="18_64", allergy_status="unknown")


def test_explicit_null_clears_only_the_selected_field() -> None:
    """FR-08 / T18."""
    previous = ProfileFields(age_band="65_plus", allergy_status="none_reported")
    corrected = merge_profile_fields(previous, ProfileFields(age_band=None))
    assert corrected == ProfileFields(allergy_status="none_reported")
