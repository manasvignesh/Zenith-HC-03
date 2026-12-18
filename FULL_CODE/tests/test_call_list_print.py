from h3_readmission.call_list import compact_call_reasons


def test_print_reasons_are_short_deduplicated_and_not_cut_mid_reason():
    drivers = (
        "Discharge disposition: LAMA / DAMA (left against medical advice); Left against medical advice (LAMA/DAMA); "
        "6 prior admission(s) and 1 ED visit(s) in 12m; No follow-up appointment scheduled; 7 medications"
    )
    assert compact_call_reasons(drivers) == (
        "Left against advice; 6 admissions + 1 ED visits in 12m; No follow-up booked; 7 meds"
    )
    assert compact_call_reasons(drivers, max_chars=30) == "Left against advice; 7 meds"
