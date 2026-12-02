"""Small Monte-Carlo (new seeds, fixed for reproducibility): modelling the cross-baseline correlation is calibrated."""
from ctrlnet.corr_validation import validate_correlation


def test_modelled_correlation_is_calibrated_and_ignoring_it_is_not():
    r = validate_correlation([8201, 8202, 8203, 8204], trials=300, alpha=0.01)
    c = r["by_truth"]["correlated"]["procedures"]
    assert abs(c["model"]["s02"]["mean"] - 1.0) < 0.06
    assert abs(c["model"]["cover95_all_coords"]["mean"] - 0.95) < 0.03
    assert abs(c["model"]["fa_baseline"]["mean"] - 0.01) < 0.004 and abs(c["model"]["fa_session"]["mean"] - 0.01) < 0.004
    assert c["ignore"]["s02"]["mean"] < 0.95 and c["ignore"]["cover95_all_coords"]["mean"] < 0.90
    assert c["model"]["rmse_mm"]["mean"] < c["ignore"]["rmse_mm"]["mean"]
    d = r["by_truth"]["correlated"]["detection_rate"]["1.0"]
    assert abs(d["model"]["baseline"]["mean"] - 0.80) < 0.05 and abs(d["model"]["session"]["mean"] - 0.80) < 0.05
    u = r["by_truth"]["uncorrelated"]["procedures"]  # modelling a correlation that is not there is wrong too
    assert abs(u["ignore"]["s02"]["mean"] - 1.0) < 0.06 and u["model"]["s02"]["mean"] > 1.15
