"""An automation written as a class holds its schema's text as text, whatever is in it (SB6)."""
import importlib.util
import json

import pytest

from sdna.selfbot_extensions.domain.automation_codegen import generate_class

ODD = 'It says """so""", "twice", with a back\\slash\nand {{ braces }} on a second line "'


def _class_of(tmp_path, folder="schemas", **schema):
    (tmp_path / folder).mkdir()
    source = tmp_path / folder / "weekly_note.json"
    source.write_text(json.dumps({"name": "weekly_note", **schema}))
    written = generate_class(source, tmp_path / "out")
    spec = importlib.util.spec_from_file_location("made_up_weekly_note", written)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.WeeklyNote, written.read_text()


PLAIN = {"description": "A weekly note", "schedule": "0 9 * * 1", "prompt_template": "Write about {topic}\nin two lines",
         "template_vars": {"topic": "tea"}, "session_mode": "resume", "session_id": "abc", "priority": 3, "tags": ["note"]}


@pytest.mark.parametrize("schema", [
    PLAIN,
    {field: ODD for field in ("description", "schedule", "prompt_template", "code_pointer", "session_mode", "session_id")},
    {"template_vars": {"topic": ODD}, "code_pointer": "a.b", "code_args": {ODD: [ODD, None, True]}, "tags": [ODD], "prompt_template": "x"},
    {"priority": ODD, "tags": ODD},
], ids=["plain", "odd texts", "odd texts within", "a text where a number or a list stands"])
def test_every_field_reads_back_as_the_schema_gave_it(tmp_path, schema):
    made, _ = _class_of(tmp_path, **schema)
    kept = made().schema.to_dict()
    assert {field: kept[field] for field in schema} == schema


def test_a_plain_schema_gives_what_it_always_gave(tmp_path):
    made, text = _class_of(tmp_path, **PLAIN)
    assert (made.NAME, made.SCHEDULE, made.SESSION_MODE, made.PRIORITY, made.TAGS) == ("weekly_note", "0 9 * * 1", "resume", 3, ["note"])
    assert made().build_context().topic == "tea"
    assert made().build_context(topic="rain").topic == "rain"
    assert '"""Write about {topic}\nin two lines"""' in text


def test_the_class_names_its_schemas_file_whatever_its_folder_is_called(tmp_path):
    odd = 'a "quoted" """folder"""'
    made, _ = _class_of(tmp_path, folder=odd, prompt_template="x")
    assert made.SOURCE_JSON == tmp_path / odd / "weekly_note.json"


@pytest.mark.parametrize("schema", [{"name": "two words"}, {"name": "../elsewhere"}, {"name": "none"},
                                    {"name": "note", "template_vars": {"two words": "x"}}, {"name": "note", "template_vars": {"class": "x"}}])
def test_what_python_cannot_name_is_refused_and_nothing_is_written(tmp_path, schema):
    source = tmp_path / "schema.json"
    source.write_text(json.dumps(schema))
    with pytest.raises(ValueError, match="not a name Python can use"):
        generate_class(source, tmp_path / "out" / "deep")
    assert [p for p in tmp_path.rglob("*.py")] == []
