from mc_mvp import CORE_TAG, VERSION
from mc_mvp.provenance import provenance, sha256_obj


def test_version_and_core_tag():
    assert VERSION.startswith("mvp-") and CORE_TAG == "freeze-core-1.0"


def test_provenance_hashes_inputs():
    p = provenance({"pairs": "mc_model/real_pairs.json"}, {"x": 1})
    assert len(p["inputs"]["pairs"]["sha256"]) == 64 and p["params"] == {"x": 1}
    assert sha256_obj({"b": 1, "a": 2}) == sha256_obj({"a": 2, "b": 1})
