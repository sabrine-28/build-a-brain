"""The built-in AiiDA export, against a temporary AiiDA database (skipped without aiida-core)."""

import pytest

aiida = pytest.importorskip("aiida")


@pytest.fixture(scope="module")
def profile():
    from aiida import load_profile
    from aiida.storage.sqlite_temp import SqliteTempBackend
    load_profile(SqliteTempBackend.create_profile("brain-test"), allow_switch=True)


def test_collect_lists_processes_with_outputs(profile):
    from aiida.engine import calcfunction
    from aiida.orm import Dict, Float, Group, StructureData

    @calcfunction
    def relax(structure: StructureData, scale: Float):
        return {"energy": Float(-5.4 * scale.value),
                "results": Dict({"gap": 1.1, "converged": True, "notes": "ok", "forces": [1, 2]})}

    s = StructureData(cell=[[5.4, 0, 0], [0, 5.4, 0], [0, 0, 5.4]])
    s.append_atom(position=(0, 0, 0), symbols="Si")
    s.append_atom(position=(1.35, 1.35, 1.35), symbols="Si")
    _, node = relax.run_get_node(s, Float(1.0))
    node.label = "Si bulk"
    group = Group(label="my-runs").store()
    group.add_nodes(node)

    from brain import aiida_export
    data = aiida_export.collect({"user": "Ada", "profile": "brain-test", "machine": "ws1"}, ["group:my-runs"])
    assert data["user"] == "Ada" and data["source"]["groups"] == ["my-runs"]
    (row,) = data["processes"]
    assert row["label"] == "Si bulk" and row["status"] == "finished" and row["formula"] == "Si2"
    assert row["process_type"].endswith("relax") and row["group"] == "my-runs"
    assert row["energy"] == pytest.approx(-5.4)
    assert row["results.gap"] == 1.1 and row["results.converged"] is True
    assert "results.forces" not in row   # only scalar values


def test_only_groups_are_shared(profile):
    from brain import aiida_export
    with pytest.raises(ValueError, match="groups only"):
        aiida_export.collect({"user": "Ada", "profile": "x"}, ["dir:/tmp"])
