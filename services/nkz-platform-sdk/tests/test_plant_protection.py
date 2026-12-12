"""Plant protection products (AgriProductType ``cropProtection``) and the key of a use of treated seed."""
import pytest

from nkz_platform_sdk.crops import (
    CROP_PROTECTION, build_mapa_app, build_plant_protection_product, ensure_plant_protection_product,
    plant_protection_key, registry_number_of, seed_use_key,
)
from tests.test_crops import _Writer, _assert_example

APP = "urn:ngsi-ld:AgriApp:acme:mapa-rpf"


def test_with_a_number_the_key_and_the_source_come_from_it():
    p = build_plant_protection_product("acme", " HILEO NT ", " ES-00599 ")
    assert p["id"] == "urn:ngsi-ld:AgriProductType:acme:ppp-es-00599"
    assert p["name"]["value"] == "HILEO NT"
    assert p["category"]["value"] == [CROP_PROTECTION] and p["root"]["value"] is True
    assert p["relatedSource"]["value"] == [{"application": APP, "applicationEntityId": "ES-00599"}]


def test_free_text_is_keyed_by_name_and_has_no_source():
    p = build_plant_protection_product("acme", "Semilla Ñ tratada")
    assert p["id"] == "urn:ngsi-ld:AgriProductType:acme:ppp-x-semilla-n-tratada"
    assert "relatedSource" not in p


@pytest.mark.parametrize("name,number", [("", "ES-1"), ("  ", None), ("x", "--"), ("x", ""), ("!!", None), (None, "ES-1")])
def test_refuses_what_cannot_be_named(name, number):
    with pytest.raises(ValueError):
        build_plant_protection_product("acme", name, number)


def test_the_same_number_is_the_same_product_whatever_the_name():
    assert plant_protection_key("A", "ES-00599") == plant_protection_key("B", "es 00599") == "ppp-es-00599"


@pytest.mark.parametrize("source", [
    {"type": "Property", "value": [{"application": APP, "applicationEntityId": "ES-00599"}]},
    {"type": "Property", "value": {"application": APP, "applicationEntityId": "ES-00599"}},  # one-item list collapsed
    [{"application": APP, "applicationEntityId": "ES-00599"}],                              # keyValues
])
def test_registry_number_is_read_back(source):
    assert registry_number_of({"relatedSource": source}) == "ES-00599"


def test_registry_number_never_from_another_app_or_the_id():
    eppo = [{"application": "urn:ngsi-ld:AgriApp:acme:eppo-gd", "applicationEntityId": "TRZAX"}]
    assert registry_number_of({"relatedSource": eppo}) is None
    assert registry_number_of({"id": "urn:ngsi-ld:AgriProductType:acme:ppp-es-00599"}) is None
    assert registry_number_of(None) is None


def test_seed_use_key():
    assert seed_use_key("sow-1", "urn:ngsi-ld:AgriProductType:acme:ppp-es-00599") == "sow-1-seed-es-00599"
    assert seed_use_key("sow-1", "urn:ngsi-ld:AgriProductType:acme:ppp-x-semilla-z") == "sow-1-seed-x-semilla-z"


@pytest.mark.parametrize("sowing,product", [
    ("sow:1", "urn:ngsi-ld:AgriProductType:acme:ppp-es-1"),
    ("sow-1", "urn:ngsi-ld:AgriProductType:acme:TRZAX-marius"),   # a variety is not a plant protection product
    ("sow-1", None),
])
def test_seed_use_key_refuses(sowing, product):
    with pytest.raises(ValueError):
        seed_use_key(sowing, product)


@pytest.mark.asyncio
async def test_ensure_creates_the_app_then_the_product():
    w = _Writer()
    urn = await ensure_plant_protection_product(w, "acme", "HILEO NT", "ES-00599")
    assert urn == "urn:ngsi-ld:AgriProductType:acme:ppp-es-00599"
    assert [e["type"] for e in w.created] == ["AgriApp", "AgriProductType"] and w.created[0] == build_mapa_app("acme")


@pytest.mark.asyncio
async def test_ensure_free_text_creates_no_app():
    w = _Writer()
    await ensure_plant_protection_product(w, "acme", "Semilla Z")
    assert [e["type"] for e in w.created] == ["AgriProductType"]


@pytest.mark.asyncio
async def test_ensure_409_is_success_and_other_errors_raise():
    w = _Writer(fail={"AgriApp": 409, "AgriProductType": 409})
    assert await ensure_plant_protection_product(w, "acme", "HILEO NT", "ES-00599") == \
        "urn:ngsi-ld:AgriProductType:acme:ppp-es-00599"
    import httpx
    with pytest.raises(httpx.HTTPStatusError):
        await ensure_plant_protection_product(_Writer(fail={"AgriProductType": 500}), "acme", "HILEO NT", "ES-00599")
    with pytest.raises(ValueError):
        await ensure_plant_protection_product(_Writer(), "Acme!", "HILEO NT", "ES-00599")


def test_example_plant_protection_product():
    _assert_example("AgriProductType.plant-protection.json",
                    build_plant_protection_product("acme", "Example seed treatment", "ES-00000"))


def test_example_mapa_app():
    _assert_example("AgriApp.mapa.json", build_mapa_app("acme"))
