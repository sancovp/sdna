"""With no address named, a MiniMax model goes to MiniMax and any other to its own maker."""
import pytest

pytest.importorskip("heaven_base", reason="needs HEAVEN (heaven-framework), which is not installed")

from sdna.config import HeavenAgentArgs, HeavenInputs, HermesConfig
from sdna.heaven_runner import MINIMAX_BASE_URL, _build_heaven_agent_config


def _address(model, **args):
    built = _build_heaven_agent_config(HermesConfig(name="probe", system_prompt="p", goal="g", model=model, backend="heaven",
                                                    heaven_inputs=HeavenInputs(agent=HeavenAgentArgs(**args))))
    return (built.extra_model_kwargs or {}).get("anthropic_api_url")


@pytest.mark.parametrize("model, address", [("", MINIMAX_BASE_URL), ("MiniMax-M3", MINIMAX_BASE_URL), ("minimax-m2.5", MINIMAX_BASE_URL),
                                            ("claude-sonnet-4-6", None)])
def test_a_model_goes_to_its_own_maker(model, address):
    assert _address(model) == address


@pytest.mark.parametrize("model, among_the_extra, address", [("", "claude-sonnet-4-6", None), ("claude-sonnet-4-6", "MiniMax-M3", MINIMAX_BASE_URL)])
def test_a_model_named_among_the_extra_fields_goes_to_its_own_maker(model, among_the_extra, address):
    assert _address(model, extra_agent_kwargs={"model": among_the_extra}) == address


def test_an_address_that_is_named_is_kept():
    assert _address("claude-sonnet-4-6", extra_model_kwargs={"anthropic_api_url": "http://localhost:4000"}) == "http://localhost:4000"
