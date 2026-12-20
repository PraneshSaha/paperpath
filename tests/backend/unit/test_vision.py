"""Can the reader send an image to the chosen model? pydantic-ai 2.x gives a model's profile as a dict; reading
it as an attribute raised, was swallowed, and turned vision off for every API-key model (deepseek-flash)."""

from __future__ import annotations

from types import SimpleNamespace

from pydantic_ai.models.deepseek import DeepSeekChatModel
from pydantic_ai.providers.deepseek import DeepSeekProvider

from paperpath.services import qa


def service(model):
    rt = SimpleNamespace(router=SimpleNamespace(for_role=lambda role: ("p", model)))
    s = qa.QAService.__new__(qa.QAService)
    s.rt = rt
    return s


def test_an_api_model_whose_profile_takes_images_is_offered_images():
    m = DeepSeekChatModel("deepseek-flash", provider=DeepSeekProvider(api_key="x"))
    assert m.profile.get("supports_image_input")  # what pydantic-ai says about this model
    assert service(m)._vision(SimpleNamespace(kind="api", provider="deepseek")) is True


def test_a_model_whose_profile_refuses_images_is_not():
    m = SimpleNamespace(profile={"supports_image_input": False})
    assert service(m)._vision(SimpleNamespace(kind="api", provider="x")) is False
