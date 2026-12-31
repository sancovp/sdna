"""A procedure written as a function holds the procedure's text as text, whatever is in it (lane L1)."""
import importlib
import sys

import pytest

from sdna.selfbot_extensions.domain.procedure import ArgSpec, Condition, Procedure, ProcedureStatus, Step, StepKind
from sdna.selfbot_extensions.domain.procedure_codegen import generate_all, generate_function, generate_site

ODD = 'says """so""" twice, with a back\\slash\nand a second line "'


def _procedure(description="lists one", arg="a title", default=None, returns="its number", **more):
    return Procedure(site="shop", action="list_item", description=description,
                     args=[ArgSpec("title", description=arg, required=default is None, default=default)],
                     steps=[Step(StepKind.FILL, selector="#t", value="$title"), Step(StepKind.EXTRACT, selector="#n", note="number")],
                     returns={"number": returns}, postcondition=Condition(selector="#ok"),
                     status=ProcedureStatus.GOLDEN, **{"promoted_by": "a person", **more})


@pytest.mark.parametrize("texts", [
    {}, {"description": ODD}, {"promoted_by": ODD}, {"arg": ODD}, {"returns": ODD}, {"default": ODD}, {"id": ODD}, {"arg": "one\rtwo"},
], ids=["plain", "description", "promoter", "argument", "return", "default", "id", "a line's end"])
def test_both_files_load_and_hold_the_procedure_as_it_was(tmp_path, monkeypatch, texts):
    procedure = _procedure(**texts)
    package = f"sdk_{abs(hash(str(texts)))}"
    (tmp_path / package).mkdir()
    generate_all([procedure], tmp_path / package)
    monkeypatch.syspath_prepend(str(tmp_path))
    module = importlib.import_module(f"{package}.shop.list_item")
    test = importlib.import_module(f"{package}.shop.test_list_item_replay")
    assert module.PROCEDURE_SPEC == procedure.to_dict()
    assert module.list_item.__kwdefaults__ == ({"title": texts["default"]} if "default" in texts else None)
    assert test.REPLAY_ARGS == {"title": texts.get("default", "REPLACE_ME")}
    names = {name for name in vars(module) if not name.startswith("__")}
    assert names == {"json", "Any", "Dict", "Optional", "Procedure", "run_procedure", "PROCEDURE_SPEC", "PROCEDURE", "CODE_POINTER", "list_item", "call"}
    for name in [n for n in sys.modules if n.startswith(package)]:
        del sys.modules[name]


def test_a_name_python_cannot_use_and_a_default_no_code_can_write_are_refused(tmp_path):
    keyword = _procedure()
    keyword.action = "class"
    for procedure in (keyword, _procedure(default=float("nan"))):
        with pytest.raises(ValueError):
            generate_function(procedure, tmp_path / "sdk")
    with pytest.raises(ValueError):
        generate_site([], "../elsewhere", tmp_path / "sdk")
    assert not (tmp_path / "sdk").exists() and not (tmp_path / "elsewhere").exists()
