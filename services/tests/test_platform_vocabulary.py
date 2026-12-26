"""Invariants for the platform NGSI-LD @context.

The platform vocabulary had fragmented into four self-namespaces:

  https://nekazari.io/vocab       72 terms — the domain was never registered (NXDOMAIN),
                                   so anyone could claim it and define semantics there
  https://nkz-os.org/sdm-proposals  20 terms
  nkz: -> a deployment hostname   82 terms — a vocabulary pinned to where it happens to run
  smart-data-models.github.io       8 terms — a URL shape that 404s, some pointing at a
                                   JSON Schema rather than the type IRI

Consolidated onto one: https://nkz-os.org/ns/ (prefix nkz:).

These are not style rules. An entity's type and attribute names are stored *expanded* in
Orion-LD, so changing a term's IRI orphans everything already written under the old one.
A second self-namespace means a second migration.
"""

import json
import pathlib
from urllib.parse import urlsplit

import pytest

CONTEXT_FILE = pathlib.Path(__file__).resolve().parents[2] / "config" / "ngsi-ld-context.json"
PLATFORM_NS = "https://nkz-os.org/ns/"

# (host, path prefix) pairs that must never appear again, and why. Matched on the parsed
# host, not as substrings: "nkz-os.org" in a URL also matches evil-nkz-os.org.example.net.
BANNED = {
    ("nekazari.io", ""): "unregistered domain (NXDOMAIN) — anyone could claim the vocabulary",
    ("smart-data-models.github.io", ""): "returns 404; the canonical host is smartdatamodels.org",
    ("nkz-os.org", "/sdm-proposals"): "second self-namespace — platform terms live under /ns/",
}

PLATFORM_HOST = "nkz-os.org"
PLATFORM_PATH = "/ns/"

# Terms that have an official Smart Data Model IRI and must use it.
OFFICIAL = {
    "WeatherObserved": "https://smartdatamodels.org/dataModel.Weather/WeatherObserved",
    "AgriParcelOperation": "https://smartdatamodels.org/dataModel.Agrifood/AgriParcelOperation",
    "Alert": "https://smartdatamodels.org/dataModel.Alert/Alert",
    "AgriCrop": "https://smartdatamodels.org/dataModel.Agrifood/AgriCrop",
    "EOProduct": "https://smartdatamodels.org/dataModel.SatelliteImagery/EOProduct",
    "EOSatelliteImagery": "https://smartdatamodels.org/dataModel.SatelliteImagery/EOSatelliteImagery",
    "analysisType": "https://smartdatamodels.org/dataModel.SatelliteImagery/analysisType",
    "provider": "https://smartdatamodels.org/dataModel.SatelliteImagery/provider",
    "productID": "https://smartdatamodels.org/dataModel.SatelliteImagery/productID",
    "productURL": "https://smartdatamodels.org/dataModel.SatelliteImagery/productURL",
    "productFormat": "https://smartdatamodels.org/dataModel.SatelliteImagery/productFormat",
    "platformName": "https://smartdatamodels.org/dataModel.SatelliteImagery/platformName",
    "orbitNumber": "https://smartdatamodels.org/dataModel.SatelliteImagery/orbitNumber",
    "operationalMode": "https://smartdatamodels.org/dataModel.SatelliteImagery/operationalMode",
    "productBbox": "https://smartdatamodels.org/dataModel.SatelliteImagery/productBbox",
    "processedBbox": "https://smartdatamodels.org/dataModel.SatelliteImagery/processedBbox",
    "resultDescription": "https://smartdatamodels.org/dataModel.SatelliteImagery/resultDescription",
    "localServerPath": "https://smartdatamodels.org/dataModel.SatelliteImagery/localServerPath",
    "storageFormat": "https://smartdatamodels.org/dataModel.SatelliteImagery/storageFormat",
    "contentInformation": "https://smartdatamodels.org/dataModel.SatelliteImagery/contentInformation",
    "analytics": "https://smartdatamodels.org/dataModel.SatelliteImagery/analytics",
    "sensingDate": "https://smartdatamodels.org/dataModel.SatelliteImagery/sensingDate",
    "productType": "https://smartdatamodels.org/dataModel.SatelliteImagery/productType",
    "hasAgriParcel": "https://smartdatamodels.org/dataModel.Agrifood/hasAgriParcel",
    "Device": "https://smartdatamodels.org/dataModel.Device/Device",
    "DeviceMeasurement": "https://smartdatamodels.org/dataModel.Device/DeviceMeasurement",
    "DeviceModel": "https://smartdatamodels.org/dataModel.Device/DeviceModel",
    "refDeviceModel": "https://smartdatamodels.org/dataModel.Device/refDeviceModel",
    "dateInstalled": "https://smartdatamodels.org/dataModel.Device/dateInstalled",
    "deviceCategory": "https://smartdatamodels.org/dataModel.Device/deviceCategory",
    "manufacturerName": "https://smartdatamodels.org/dataModel.Device/manufacturerName",
    "brandName": "https://smartdatamodels.org/dataModel.Device/brandName",
    "modelName": "https://smartdatamodels.org/dataModel.Device/modelName",
    "ManufacturingMachine": "https://smartdatamodels.org/dataModel.ManufacturingMachine/ManufacturingMachine",
    "controlledAsset": "https://smartdatamodels.org/dataModel.Device/controlledAsset",
    "controlledProperty": "https://smartdatamodels.org/dataModel.Device/controlledProperty",
    "measurementType": "https://smartdatamodels.org/dataModel.Device/measurementType",
    "deviceType": "https://smartdatamodels.org/dataModel.Device/deviceType",
    "WaterQualityObserved": "https://smartdatamodels.org/dataModel.WaterQuality/WaterQualityObserved",
    "NO3": "https://smartdatamodels.org/dataModel.WaterQuality/NO3",
}

# Deprecated ref<Type> spellings kept as aliases during the migration window. Each must
# expand to exactly the same IRI as its canonical partner, or the two stop being the same
# attribute in the broker.
ALIASES = [
    ("refTenant", "belongsTo"),
    ("refParcel", "locatedAt"),
    ("refDeviceProfile", "hasDeviceProfile"),
    ("refWeatherStation", "observes"),
    ("refEquipment", "usesEquipment"),
    ("refTractor", "usesTractor"),
    ("refImplement", "usesImplement"),
    ("refTrialSite", "hasTrialSite"),
    ("refArticleSource", "hasArticleSource"),
    ("refSoilSample", "hasSoilSample"),
    ("refSourceOperation", "derivedFrom"),
    ("refVegetationIndex", "hasVegetationIndex"),
]

# Entity types the platform actually writes to the broker. A type missing from the
# context does not fail loudly: NGSI-LD silently expands it against the default
# vocabulary, so it lands as uri.etsi.org/ngsi-ld/default-context/<Type> and stops
# matching anything the platform queries for. Three of these were absent and covered
# most of the entities in the broker.
WRITTEN_TYPES = [
    "AgriParcel", "AgriCrop", "AgriSoil", "AgriSoilExtended", "AgriParcelRecord",
    "AgriParcelOperation", "AgriGreenhouse", "AgriParcelZone", "AgriCropSeason",
    "WeatherObserved", "WeatherAlert", "EOProduct", "EOSatelliteImagery", "VegetationIndex",
    "CropHealthAssessment", "CropHealthZoneAssessment", "CropAdvisory",
    "DiseaseRiskAssessment", "CarbonStock", "CarbonAssessment",
    "CarbonCalculationRun", "BaselineScenario", "ProjectScenario", "CompostRecipe",
    "SoilSamplingPoint", "SoilSurvey", "SoilDerivedRaster", "ElevationSource",
    "DataProcessingJob", "DeviceProfile", "DeviceCommand", "AgriSensor",
    "WaterStorage", "OpenChannelFlow", "AgriCropDeclaration", "SigpacEnclosure",
    "AgriPest", "AgriFertilize", "Alert",
    "Device", "DeviceMeasurement", "DeviceModel", "ManufacturingMachine", "WaterQualityObserved",
    "AgriPlant", "AgriPlantSample", "AgriSoilSample",
]


VALID_TERM_KEYS = {
    "@id", "@type", "@container", "@context", "@language", "@reverse",
    "@prefix", "@protected", "@nest", "@index", "@direction",
}


@pytest.fixture(scope="module")
def ctx():
    doc = json.loads(CONTEXT_FILE.read_text())
    return doc["@context"][0]


def _host_and_path(iri: str):
    """Split an absolute IRI into (host, path). Non-absolute IRIs yield ("", "")."""
    parsed = urlsplit(iri)
    if parsed.scheme not in ("http", "https"):
        return "", ""
    return parsed.hostname or "", parsed.path


def _iri(v):
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return v.get("@id", "")
    return ""


def test_context_file_is_valid_json(ctx):
    assert len(ctx) > 100


def test_context_has_no_duplicate_keys():
    """A repeated key in a JSON object silently overrides the earlier one."""
    duplicates = []

    def collect(pairs):
        seen = set()
        for key, _ in pairs:
            if key in seen:
                duplicates.append(key)
            seen.add(key)
        return dict(pairs)

    json.loads(CONTEXT_FILE.read_text(), object_pairs_hook=collect)
    assert not duplicates, f"duplicate keys in the @context: {duplicates}"


def test_prefix_points_at_the_platform_namespace(ctx):
    assert ctx["nkz"] == PLATFORM_NS


@pytest.mark.parametrize("banned,reason", sorted(BANNED.items()))
def test_banned_namespace_is_absent(ctx, banned, reason):
    host, path_prefix = banned
    offenders = []
    for term, v in ctx.items():
        h, path = _host_and_path(_iri(v))
        if h == host and path.startswith(path_prefix):
            offenders.append(term)
    assert not offenders, f"{host}{path_prefix}: {reason}\nterms: {offenders[:10]}"


def test_exactly_one_self_namespace(ctx):
    """Every platform-owned IRI must sit under the single namespace.

    Host is compared exactly. A substring test would both miss a lookalike host and
    accept one, which is how vocabularies quietly fork in the first place.
    """
    stray = {}
    for term, v in ctx.items():
        iri = _iri(v)
        host, path = _host_and_path(iri)
        if host == PLATFORM_HOST and not path.startswith(PLATFORM_PATH):
            stray[term] = iri
    assert not stray, f"platform IRIs outside {PLATFORM_NS}: {stray}"


@pytest.mark.parametrize("term,expected", sorted(OFFICIAL.items()))
def test_official_sdm_terms_use_the_official_iri(ctx, term, expected):
    assert _iri(ctx[term]) == expected


@pytest.mark.parametrize("deprecated,canonical", ALIASES)
def test_ref_aliases_still_match_their_canonical_term(ctx, deprecated, canonical):
    assert _iri(ctx[deprecated]) == _iri(ctx[canonical]), (
        f"{deprecated} and {canonical} must expand to the same IRI while the "
        "ref<Type> migration window is open"
    )


def test_term_definitions_use_only_jsonld_keywords(ctx):
    """The defect that made the cue context invalid: made-up keys in a term definition."""
    bad = []
    for term, v in ctx.items():
        if not isinstance(v, dict):
            continue
        for key in v:
            if key not in VALID_TERM_KEYS:
                bad.append(f"{term}.{key}")
    assert not bad, f"invalid term-definition keys: {bad}"


def test_every_term_maps_to_an_iri_or_keyword(ctx):
    """JSON-LD 1.1: a term maps to an absolute IRI, a compact IRI on a defined prefix,
    or a keyword. Free text (an annotation stored as a term) makes strict processors
    reject the whole context; notes live in ngsi-ld-context.notes.json instead."""
    bad = []
    for term, v in ctx.items():
        iri = _iri(v)
        if iri.startswith("@"):
            continue
        prefix, sep, _ = iri.partition(":")
        if not sep or " " in iri:
            bad.append(term)
        elif prefix not in ("http", "https", "urn") and prefix not in ctx:
            bad.append(term)
    assert not bad, f"terms that do not map to an IRI: {bad}"


def test_no_unit_codes_in_term_definitions(ctx):
    """unitCode belongs on the attribute instance, never in the vocabulary."""
    bad = [k for k, v in ctx.items() if isinstance(v, dict) and "unitCode" in v]
    assert not bad, bad


def test_relationship_terms_declare_id_typing(ctx):
    """A term whose @type is set must use a JSON-LD-legal value."""
    legal = {"@id", "@vocab", "@json", "@none"}
    bad = []
    for term, v in ctx.items():
        if not isinstance(v, dict) or "@type" not in v:
            continue
        t = v["@type"]
        if t not in legal and not (isinstance(t, str) and (t.startswith("http") or ":" in t)):
            bad.append(f"{term}: @type={t!r}")
    assert not bad, bad


@pytest.mark.parametrize("entity_type", WRITTEN_TYPES)
def test_written_type_is_defined(ctx, entity_type):
    """Every type the platform writes must map to a real IRI.

    An undefined type is not an error at write time — it expands against the default
    vocabulary and is stored under uri.etsi.org/ngsi-ld/default-context/<Type>, where
    nothing that queries with this context will find it.
    """
    assert entity_type in ctx, (
        f"{entity_type} is written to the broker but absent from the context; "
        "it would be stored under the default vocabulary"
    )
    iri = _iri(ctx[entity_type])
    assert iri and not iri.startswith("https://uri.etsi.org/ngsi-ld/default-context/"), iri


# Atributos del modelo IoT canónico. Un atributo ausente del contexto no falla al escribir:
# expande contra el vocabulario por defecto, así que la entidad se guarda con el tipo correcto
# y los campos en otro namespace, invisibles para quien consulte con este contexto.
IOT_ATTRIBUTES = [
    "controlledAsset", "controlledProperty", "measurementType",
    "numValue", "textValue", "outlier",
    "serialNumber", "deviceState", "machineModel",
]


@pytest.mark.parametrize("attribute", IOT_ATTRIBUTES)
def test_iot_attribute_is_defined(ctx, attribute):
    assert attribute in ctx, (
        f"{attribute} forma parte del modelo IoT canónico pero no está en el contexto; "
        "expandiría contra el vocabulario por defecto"
    )
    iri = _iri(ctx[attribute])
    assert iri and not iri.startswith("https://uri.etsi.org/ngsi-ld/default-context/"), iri


def test_controlled_asset_is_not_id_typed(ctx):
    """`controlledAsset` es una Relationship (lista de EntityIdentifierType en SDM).

    Con `"@type": "@id"` Orion-LD solo acepta el atributo como cadena suelta y rechaza con
    400 `{"type": "Relationship", "object": urn}`. El contexto oficial de SDM Device lo mapea
    como IRI plano, sin `@type`.
    """
    term = ctx["controlledAsset"]
    assert not (isinstance(term, dict) and "@type" in term), term


def test_unit_is_not_repurposed_as_a_measurement_unit(ctx):
    """`unit` está ocupado por saref:Unit, que es una clase, no una unidad de medida.

    La unidad de una medida viaja en el `unitCode` nativo de la Property NGSI-LD. Rebindar
    `unit` cambiaría el significado de un término ya en uso.
    """
    assert _iri(ctx["unit"]) == "saref:Unit"


# Field-operations attributes a nutrient plan reads. No SDM property carries a
# product's nutrient content: AgriParcelOperation has none, and AgriFertilize only
# nests it in an opaque subtype array.
FIELD_OPERATION_TERMS = [
    "nitrogenContent", "phosphorusPentoxideContent", "potassiumOxideContent", "nitrogenForm",
    "fertilizerType", "fertilizerRate", "fertilizerComposition", "organicFertilizer",
    "harvestedWeight",
]


@pytest.mark.parametrize("term", FIELD_OPERATION_TERMS)
def test_field_operation_term_is_a_platform_extension(ctx, term):
    iri = _iri(ctx.get(term))
    if iri.startswith("nkz:"):
        iri = PLATFORM_NS + iri[len("nkz:"):]
    assert iri == PLATFORM_NS + term


# --- attributes the writers actually emit -----------------------------------
# An attribute name absent from the @context is not an error: Orion expands it
# against the default vocabulary, stores it under
# https://uri.etsi.org/ngsi-ld/default-context/<name>, and every read that does
# send the platform context then misses it. That is how `et0` ended up written
# by six call sites and invisible to all of them. Orion never re-expands an
# attribute once stored, so a term added later does not rescue the old rows.

WRITER_FILES = [
    "entity-manager/orion_writer.py",
    "weather-worker/weather_worker/storage/orion_writer.py",
]

# Keys these writers set that are NGSI-LD envelope, not domain attributes.
ENVELOPE = {"id", "type", "@context", "value", "object", "unitCode", "observedAt"}
# Attribute names the NGSI-LD core context defines; the platform context must not repeat them.
CORE_ATTRIBUTES = {"location"}


def _emitted_attribute_names(rel_path):
    """Attribute names assigned as entity["x"] / update_payload["x"] in a writer."""
    import ast

    src = (pathlib.Path(__file__).resolve().parents[1] / rel_path).read_text()
    names = set()
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Name)
                and target.value.id in {"entity", "update_payload"}
                and isinstance(target.slice, ast.Constant)
                and isinstance(target.slice.value, str)
            ):
                names.add(target.slice.value)
    return names - ENVELOPE


@pytest.mark.parametrize("rel_path", WRITER_FILES)
def test_every_emitted_attribute_is_in_the_context(rel_path):
    raw = json.loads(CONTEXT_FILE.read_text())["@context"]
    terms = set()
    for part in raw if isinstance(raw, list) else [raw]:
        if isinstance(part, dict):
            terms |= set(part)

    emitted = _emitted_attribute_names(rel_path)
    assert emitted, f"no attribute assignments found in {rel_path} — parser drifted"
    missing = sorted(emitted - terms - CORE_ATTRIBUTES)
    assert not missing, (
        f"{rel_path} writes attributes the platform @context does not define: {missing}. "
        "They land under the default vocabulary and become invisible to context-aware reads."
    )

# --- plant and soil sampling (smart-data-models/incubated#283) ---------------
# Every attribute the sampling writers emit (plants, soil) must resolve through
# the platform context.
SAMPLING_TERMS = [
    "activeLime", "ammoniumN", "analysisMethod", "boron", "bulkDensity", "calcium",
    "carbonates", "cationExchangeCapacity", "chloride", "clay", "coarseFragments",
    "copper", "crownDiameter", "dateAnalysed", "datePlanted", "dateSampled", "dateZoned", "electricalConductivity", "hasAgriManagementZone", "hasAgriPlant", "hasAgriPlantReplacement", "height",
    "iron", "laboratory", "magnesium", "manganese", "nitrateN", "nitrogen",
    "numberOfSubsamples", "organicCarbon", "organicMatter", "otherResults", "penetrationResistance", "phenologicalStage",
    "phosphorus", "phosphorusAvailable", "phosphorusMethod", "plantCode", "plantStatus", "plantTissue",
    "positionInRow", "potassium", "potassiumExchangeable", "potassiumMethod", "rowNumber", "sampleCode",
    "sand", "silt", "sodium", "soilPh", "sulphur", "totalNitrogen",
    "trunkPerimeter", "trunkPerimeterHeight", "zinc", "zoneLabel", "zoningMethod",
]

SAMPLING_RELATIONSHIPS = ["hasAgriPlant", "hasAgriPlantReplacement", "hasAgriManagementZone"]

# vegetation already stores these under the default vocabulary. Orion never
# re-expands a stored attribute or type, so declaring them before the zone
# entities are rewritten would hide existing zones (false zero on type queries)
# and make these attributes unreadable by name. They are declared together with
# that rewrite, not before.
UNDECLARED_UNTIL_ZONE_MIGRATION = [
    "AgriManagementZone", "zoneClass", "meanValue", "zoningRunId", "variableAttribute",
    # soil already writes these on SoilDerivedRaster, also under the default vocabulary
    "depthFrom", "depthTo",
]


@pytest.mark.parametrize("term", SAMPLING_TERMS)
def test_sampling_term_is_defined(ctx, term):
    assert term in ctx


@pytest.mark.parametrize("term", SAMPLING_RELATIONSHIPS)
def test_sampling_relationships_are_plain_iris(ctx, term):
    """Relationship terms must not be "@type": "@id": with it Orion-LD only accepts a bare
    string and rejects {"type": "Relationship", "object": ...} with 400 (the controlledAsset
    bug). Official SDM contexts map relationships as plain IRIs."""
    assert term in ctx
    assert not (isinstance(ctx[term], dict) and ctx[term].get("@type") == "@id")


def test_no_attribute_term_is_id_typed(ctx):
    """No attribute term (Property or Relationship) may be "@type": "@id" (the controlledAsset
    bug): Orion-LD then refuses {"type": "Relationship", "object": ...} with 400. Entity type
    terms start with a capital letter and are not attributes."""
    offenders = sorted(
        name for name, term in ctx.items()
        if name[:1].islower() and isinstance(term, dict) and term.get("@type") == "@id"
    )
    assert offenders == [], offenders


@pytest.mark.parametrize("term", UNDECLARED_UNTIL_ZONE_MIGRATION)
def test_legacy_zone_terms_stay_undeclared(ctx, term):
    assert term not in ctx
