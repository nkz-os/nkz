#!/usr/bin/env python3
# =============================================================================
# SDM Integration API - Production Service
# =============================================================================

import os
import sys
import logging
import hashlib
import uuid
from flask import Flask, request, jsonify, g
from flask_cors import CORS
import requests
from datetime import datetime
import pymongo
from pymongo import MongoClient

# Add common directory to path for imports
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'common'))
from auth_middleware import require_auth, inject_fiware_headers, log_entity_operation, require_entity_ownership
from api_errors import internal_error
from entity_utils import generate_entity_id
from common.csrf_guard import install_csrf_guard
from common.entity_type_guard import EntityTypeGuard
from common.installer_roles import is_installer
from parcel_guard import declares_device, local_name
from route_identifiers import install_identifier_check
from ngsi_read_guard import valid_identifier
from ngsi_write_guard import attribute_problem
from parcel_guard import creates_parcel_id, creates_plant_id, declares_parcel, declares_plant, is_parcel_id

# Configure logging to stdout for kubernetes
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)

app = Flask(__name__)
# Direct ingress routes reach this app without the gateway's same-site check.
install_csrf_guard(app, "sdm-integration")
install_identifier_check(app, ("entity_id", "entity_type"))


PLANT_CREATION_REFUSED = {
    "error": "AgriPlant entities must be created through entity-manager API",
    "hint": "Use POST /api/entities/plants",
}
PARCEL_WRITE_REFUSED = {
    "error": "AgriParcel writes must go through entity-manager API",
    "hint": "Use POST/PATCH/DELETE /api/entities/parcels",
}


@app.before_request
def refuse_parcel_writes():
    """Parcels have one writer, entity-manager: the same rule as the gateway's."""
    if request.method not in ("POST", "PUT", "PATCH", "DELETE") or not request.path.startswith("/sdm/entities/"):
        return None
    args = request.view_args or {}
    body = request.get_json(silent=True) if request.method != "DELETE" else None
    refused = (
        declares_parcel({"type": args.get("entity_type")})
        or is_parcel_id(args.get("entity_id") or "")
        or declares_parcel(body)
        or (request.method == "POST" and creates_parcel_id(body))
    )
    if refused:
        logger.warning("AgriParcel write refused: %s %s", request.method, request.path)
        return jsonify(PARCEL_WRITE_REFUSED), 403
    # Plants are created only by entity-manager; editing and deleting them stays open.
    if request.method == "POST" and (
        declares_plant({"type": args.get("entity_type")}) or declares_plant(body) or creates_plant_id(body)
    ):
        logger.warning("AgriPlant creation refused: %s", request.path)
        return jsonify(PLANT_CREATION_REFUSED), 403
    return None
ENTITY_TYPE_GUARD = EntityTypeGuard.from_env("sdm-integration")
_cors_origins = [o.strip() for o in os.getenv('CORS_ORIGINS', 'http://localhost:3000,http://localhost:5173').split(',') if o.strip()]
CORS(app, origins=_cors_origins, supports_credentials=True)

# Register Device Profiles blueprint
from device_profiles import device_profiles_bp
app.register_blueprint(device_profiles_bp)

# Configuration - All environment variables are REQUIRED for security
ORION_URL = os.getenv('ORION_URL')
if not ORION_URL:
    raise ValueError("ORION_URL environment variable is required")

MONGODB_URL = os.getenv('MONGODB_URL')
if not MONGODB_URL:
    raise ValueError("MONGODB_URL environment variable is required")

LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')

from common.mqtt_endpoint import endpoint_for_devices, parse_port
from common import iot_agent

# IoT Agent Configuration for device provisioning
IOT_AGENT_URL = os.getenv('IOT_AGENT_URL', 'http://iot-agent-json-service:4041')
MQTT_HOST = os.getenv('MQTT_EXTERNAL_HOST', '')  # External hostname for devices — must be set via env
MQTT_PORT = parse_port(os.getenv('MQTT_EXTERNAL_PORT'))  # External TLS port
MQTT_INTERNAL_HOST = os.getenv('MQTT_HOST', 'mosquitto-service')


def mqtt_endpoint_for_devices() -> dict:
    """Bind the pure rule to this service's configuration."""
    return endpoint_for_devices(MQTT_HOST, MQTT_PORT)


# Types that require IoT provisioning
IOT_ENTITY_TYPES = {'Device', 'AgriSensor', 'Sensor', 'Actuator', 'WeatherStation', 'ManufacturingMachine', 'LivestockAnimal', 'AgriculturalMachine'}


def _device_profile_id(attrs: dict):
    """Profile id from hasDeviceProfile (canonical) or refDeviceProfile (legacy).

    Accepts a Relationship ({'object': urn}) or a bare string; returns the last
    ':' segment of a URN, or the bare id.
    """
    for key in ('hasDeviceProfile', 'refDeviceProfile'):
        ref = attrs.get(key)
        if isinstance(ref, dict):
            ref = ref.get('object')
        if isinstance(ref, str) and ref:
            return ref.split(':')[-1] if ':' in ref else ref
    return None


def _parcel_links(value) -> list:
    """Normalize a parcel link to an ordered, de-duplicated list of URNs.

    Accepts a string, {'object': str | list}, or a list of those.
    """
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    urns = []
    for item in items:
        if isinstance(item, dict):
            urns.extend(_parcel_links(item.get('object')))
        elif isinstance(item, str) and item and item not in urns:
            urns.append(item)
    return list(dict.fromkeys(urns))


def _rollback_entity(entity_id: str, tenant: str) -> None:
    """Delete an entity created in Orion whose IoT provisioning did not complete."""
    try:
        del_resp = requests.delete(
            f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}",
            headers=inject_fiware_headers({}, tenant),
            timeout=10
        )
        if del_resp.status_code in (200, 204):
            logger.info(f"Rolled back entity {entity_id} (tenant {tenant}) after failed provisioning")
        else:
            logger.critical(f"Rollback of entity {entity_id} (tenant {tenant}) failed: "
                            f"Orion status {del_resp.status_code}; manual cleanup required")
    except requests.exceptions.RequestException as del_err:
        logger.critical(f"Rollback of entity {entity_id} (tenant {tenant}) failed: "
                        f"{type(del_err).__name__}; manual cleanup required")


def _point_location(loc):
    """GeoJSON Point from a GeoProperty ({'value': Point}) or a bare Point, else None."""
    if isinstance(loc, dict) and loc.get('type') == 'GeoProperty':
        loc = loc.get('value')
    if isinstance(loc, dict) and loc.get('type') == 'Point' and loc.get('coordinates'):
        return loc
    return None

# SOTA: Use local unified context from API Gateway
CONTEXT_URL = os.getenv('CONTEXT_URL', 'http://api-gateway-service:5000/ngsi-ld-context.json')
PLATFORM_API_URL = os.getenv("PLATFORM_API_URL", "http://api-gateway-service:5000").rstrip("/")
SOTA_CONTEXT = CONTEXT_URL

# Tenant Limits
MAX_SENSORS_PER_TENANT = int(os.getenv('MAX_SENSORS_PER_TENANT', '100'))
MAX_ROBOTS_PER_TENANT = int(os.getenv('MAX_ROBOTS_PER_TENANT', '5'))


# Set logging level
logging.getLogger().setLevel(getattr(logging, LOG_LEVEL))

def get_mongodb_connection():
    """Get MongoDB connection"""
    try:
        client = MongoClient(MONGODB_URL)
        return client
    except Exception as e:
        logger.error(f"MongoDB connection error: {e}")
        return None


def get_or_create_service_group(tenant_id: str) -> str | None:
    """Tenant service-group apikey (one group per tenant; see common.iot_agent)."""
    headers = inject_fiware_headers({'Content-Type': 'application/json'}, tenant_id)
    return iot_agent.get_or_create_service_group(
        tenant_id, IOT_AGENT_URL, headers, cbroker=ORION_URL)


def provision_iot_device(entity_id: str, entity_type: str, tenant_id: str,
                         device_name: str, location: dict = None,
                         profile_id: str = None) -> dict:
    """
    Provision an IoT device in the IoT Agent.
    Returns provisioning result with MQTT credentials.

    Requires a valid DeviceProfile with attribute mappings.
    Provision without profile is rejected for IoT entity types.
    """
    result = {
        'provisioned': False,
        'api_key': None,
        'mqtt': None,
        'error': None,
        'profile_used': None
    }

    try:
        # Extract device_id from entity_id (e.g., urn:ngsi-ld:AgriSensor:sensor001 -> sensor001)
        device_id = entity_id.split(':')[-1] if ':' in entity_id else entity_id

        # FIWARE standard: one apikey per tenant (service group).
        # The apikey identifies the tenant in MQTT topics: /<apikey>/<device_id>/attrs
        # The device_id differentiates individual devices within the tenant.
        api_key = get_or_create_service_group(tenant_id)
        if not api_key:
            result['error'] = "Failed to get/create IoT Agent service group for tenant"
            return result

        # Build IoT Agent device configuration
        # Topic pattern: /{api_key}/{device_id}/attrs for data
        attributes = []
        
        # Try to load attributes from DeviceProfile if profile_id is provided
        if profile_id:
            try:
                from device_profiles import get_profiles_collection
                from bson import ObjectId
                
                collection = get_profiles_collection()
                profile = collection.find_one({'_id': ObjectId(profile_id)})
                
                if profile and profile.get('mappings'):
                    result['profile_used'] = profile.get('name')
                    for mapping in profile.get('mappings', []):
                        attr = {
                            'object_id': mapping.get('incoming_key', ''),
                            'name': mapping.get('target_attribute'),
                            'type': mapping.get('type', 'Number')
                        }
                        # Add JEXL expression if transformation is defined
                        if mapping.get('transformation') and mapping['transformation'] != 'val':
                            # IoT Agent uses 'expression' field for JEXL
                            expr = mapping['transformation'].replace('val', '${@value}')
                            attr['expression'] = expr
                        attributes.append(attr)
                    logger.info(f"Loaded {len(attributes)} attributes from profile '{profile.get('name')}'")
            except Exception as e:
                logger.warning(f"Failed to load profile {profile_id}: {e}, using defaults")
        
        # Reject provisioning without valid profile mappings
        if not attributes:
            result['error'] = "No valid DeviceProfile with attribute mappings. IoT devices require a profile for SDM-compliant provisioning."
            return result
        
        # Location as static attribute if provided
        static_attributes = []
        if location:
            static_attributes.append({
                'name': 'location',
                'type': 'GeoProperty',
                'value': location
            })

        # Register device in IoT Agent
        iot_headers = inject_fiware_headers({'Content-Type': 'application/json'}, tenant_id)

        logger.info(f"Provisioning device {device_id} in IoT Agent...")

        try:
            iot_agent.provision_device(
                IOT_AGENT_URL, iot_headers,
                apikey=api_key, device_id=device_id, entity_name=entity_id,
                entity_type=entity_type, attributes=attributes,
                static_attributes=static_attributes)
            iot_error = None
        except (iot_agent.IotAgentError, ValueError) as e:
            iot_error = str(e)

        if iot_error is None:
            result['provisioned'] = True
            result['api_key'] = api_key
            result['mqtt'] = {
                **mqtt_endpoint_for_devices(),
                'api_key': api_key,
                'device_id': device_id,
                'topics': {
                    'publish_data': f'/{api_key}/{device_id}/attrs',
                    'commands': f'/{api_key}/{device_id}/cmd'
                },
                'example_payload': {
                    'temperature': 22.5,
                    'humidity': 65,
                    'batteryLevel': 85
                },
                'warning': '⚠️ GUARDA ESTA INFORMACIÓN. La API Key no se puede recuperar después.'
            }
            logger.info(f"Successfully provisioned device {device_id}")
        else:
            result['error'] = iot_error
            logger.warning(f"Failed to provision device: {result['error']}")
            
    except requests.exceptions.Timeout:
        result['error'] = "IoT Agent timeout - device not provisioned"
        logger.error(result['error'])
    except requests.exceptions.ConnectionError:
        result['error'] = "Cannot connect to IoT Agent - device not provisioned"
        logger.error(result['error'])
    except Exception as e:
        result['error'] = "Provisioning error"
        logger.error("Device provisioning failed", exc_info=True)
    
    return result

# A gateway is a Device whose deviceCategory includes "network". The `|!deviceCategory`
# branch keeps Devices with no category: `!=` alone drops them. The short name needs the
# platform Link (inject_fiware_headers sends it) to resolve to the official term.
DEVICE_NOT_GATEWAY_Q = '(deviceCategory!="network"|!deviceCategory)'


def _check_tenant_limits(tenant_id: str, entity_type: str) -> bool:
    """Check if tenant has reached the limit for the given entity type"""
    limit = 0
    if entity_type in ['AgriSensor', 'Sensor', 'Device', 'WeatherStation', 'LivestockAnimal']:
        limit = MAX_SENSORS_PER_TENANT
    elif entity_type in ['AutonomousMobileRobot', 'ManufacturingMachine', 'AgriculturalMachine']:
        limit = MAX_ROBOTS_PER_TENANT
    else:
        # No specific limit for other types
        return True
    
    try:
        # Query Orion-LD count
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {
            'type': entity_type,
            'options': 'count',
            'limit': 1  # We only need the count header
        }
        if entity_type == 'Device':
            params['q'] = DEVICE_NOT_GATEWAY_Q  # gateways do not use up the sensor limit
        headers = inject_fiware_headers({}, tenant_id)
        
        response = requests.get(orion_url, params=params, headers=headers, timeout=5)
        
        if response.status_code == 200:
            count = int(response.headers.get('NGSILD-Results-Count', 0))
            if count >= limit:
                logger.warning(f"Tenant {tenant_id} reached limit for {entity_type}: {count}/{limit}")
                return False
            return True
        elif response.status_code == 404:
            # First entity of this type
            return True
        else:
            logger.warning(f"Failed to check limits: {response.status_code}")
            return True # Fail open to avoid blocking reliable users on temporary errors
            
    except Exception as e:
        logger.error(f"Error checking tenant limits: {e}")
        return True

def get_sdm_entities():
    """Get available SDM entities"""
    return {
        "AutonomousMobileRobot": {
            "description": "A robot used in agricultural operations",
            "attributes": {
                "name": {"type": "Text", "description": "Robot name"},
                "status": {"type": "Text", "description": "Current status"},
                "location": {"type": "geo:json", "description": "Robot location"},
                "batteryLevel": {"type": "Number", "description": "Battery level percentage"},
                "currentTask": {"type": "Text", "description": "Current task being performed"}
            }
        },
        "AgriSensor": {
            "description": "Agricultural sensor device (legacy — prefer Device)",
            "attributes": {
                "name": {"type": "Text", "description": "Sensor name"},
                "description": {"type": "Text", "description": "Sensor description"},
                "location": {"type": "geo:json", "description": "Sensor location"},
                "sensorType": {"type": "Text", "description": "Type of sensor"},
                "controlledProperty": {"type": "List", "description": "Properties measured by this sensor"},
                "hasDeviceProfile": {"type": "Relationship", "description": "Link to DeviceProfile"},
                # Meteorological / environmental measurements
                "airTemperature": {"type": "Number", "description": "Air temperature (CEL)"},
                "relativeHumidity": {"type": "Number", "description": "Relative humidity (P1)"},
                "atmosphericPressure": {"type": "Number", "description": "Atmospheric pressure (HPA)"},
                "solarRadiation": {"type": "Number", "description": "Solar radiation (WM2)"},
                "windSpeed": {"type": "Number", "description": "Wind speed (MTS)"},
                "windDirection": {"type": "Number", "description": "Wind direction (DD)"},
                "precipitation": {"type": "Number", "description": "Precipitation (MMT)"},
                # Soil measurements
                "soilMoisture": {"type": "Number", "description": "Soil volumetric water content (P1)"},
                "soilTemperature": {"type": "Number", "description": "Soil temperature (CEL)"},
                "soilConductivity": {"type": "Number", "description": "Soil electrical conductivity"},
                # Plant measurements
                "leafTemperature": {"type": "Number", "description": "Leaf temperature (CEL)"},
                "leafWetness": {"type": "Number", "description": "Leaf wetness (P1)"},
                "dendrometerValue": {"type": "Number", "description": "Dendrometer trunk diameter variation"},
                "photosyntheticallyActiveRadiation": {"type": "Number", "description": "PAR (UMOL/M2S)"},
                # Energy / agrivoltaic
                "panelTemperature": {"type": "Number", "description": "PV panel temperature (CEL)"},
                "energyProduction": {"type": "Number", "description": "Energy production (KWH)"},
                "panelInclination": {"type": "Number", "description": "Panel tilt angle (DD)"},
                # Device health
                "batteryLevel": {"type": "Number", "description": "Battery level (P1)"},
                "rssi": {"type": "Number", "description": "Signal strength (DBM)"},
                # Legacy / generic
                "measurement": {"type": "Number", "description": "Generic measurement value"},
                "unit": {"type": "Text", "description": "Measurement unit (UNECE code)"},
            }
        },
        "AgriParcel": {
            "description": "Agricultural parcel or field",
            "attributes": {
                "name": {"type": "Text", "description": "Parcel name"},
                "location": {"type": "geo:json", "description": "Parcel boundaries"},
                "area": {"type": "Number", "description": "Parcel area"},
                "cropType": {"type": "Text", "description": "Type of crop"},
                "soilType": {"type": "Text", "description": "Type of soil"}
            }
        },
        "AgriOperation": {
            "description": "Agricultural operation or task",
            "attributes": {
                "name": {"type": "Text", "description": "Operation name"},
                "operationType": {"type": "Text", "description": "Type of operation"},
                "status": {"type": "Text", "description": "Operation status"},
                "startDate": {"type": "DateTime", "description": "Operation start date"},
                "endDate": {"type": "DateTime", "description": "Operation end date"},
                "location": {"type": "geo:json", "description": "Operation location"}
            }
        },
        "ManufacturingMachine": {
            "description": "Agricultural machinery (tractor or implement per category property)",
            "attributes": {
                "name": {"type": "Text", "description": "Machine name"},
                "category": {"type": "Text", "description": "Machine category: tractor, implement, harvester, sprayer, spreader, drill"},
                "status": {"type": "Text", "description": "Current status"},
                "location": {"type": "geo:json", "description": "Machine location"},
                "operationType": {"type": "Text", "description": "Type of operation"},
                "manufacturer": {"type": "Text", "description": "Manufacturer name"},
                "model": {"type": "Text", "description": "Model name"},
                "serialNumber": {"type": "Text", "description": "Serial number"},
                "implementType": {"type": "Text", "description": "Type of implement (if category=implement)"},
                "isobusCompatible": {"type": "Boolean", "description": "ISOBUS compatibility"}
            }
        },
        "LivestockAnimal": {
            "description": "Livestock animal with GPS tracking",
            "attributes": {
                "name": {"type": "Text", "description": "Animal name"},
                "species": {"type": "Text", "description": "Animal species"},
                "breed": {"type": "Text", "description": "Animal breed"},
                "location": {"type": "geo:json", "description": "Animal location"},
                "activity": {"type": "Text", "description": "Current activity"},
                "herdId": {"type": "Text", "description": "Herd identifier"},
                "birthDate": {"type": "DateTime", "description": "Birth date"},
                "weight": {"type": "Number", "description": "Animal weight"}
            }
        },
        "WeatherObserved": {
            "description": "Weather observation station",
            "attributes": {
                "name": {"type": "Text", "description": "Station name"},
                "location": {"type": "geo:json", "description": "Station location"},
                "temperature": {"type": "Number", "description": "Temperature"},
                "humidity": {"type": "Number", "description": "Humidity percentage"},
                "pressure": {"type": "Number", "description": "Atmospheric pressure"},
                "windSpeed": {"type": "Number", "description": "Wind speed"},
                "windDirection": {"type": "Number", "description": "Wind direction"},
                "precipitation": {"type": "Number", "description": "Precipitation"},
                "observedAt": {"type": "DateTime", "description": "Observation timestamp"}
            }
        },
        # === Additional Entity Types ===
        "Vineyard": {
            "description": "Vineyard agricultural area",
            "attributes": {
                "name": {"type": "Text", "description": "Vineyard name"},
                "location": {"type": "geo:json", "description": "Vineyard boundaries"},
                "area": {"type": "Number", "description": "Area in hectares"},
                "grapeVariety": {"type": "Text", "description": "Grape variety"}
            }
        },
        "OliveGrove": {
            "description": "Olive grove area",
            "attributes": {
                "name": {"type": "Text", "description": "Olive grove name"},
                "location": {"type": "geo:json", "description": "Grove boundaries"},
                "area": {"type": "Number", "description": "Area in hectares"},
                "treeCount": {"type": "Number", "description": "Number of trees"}
            }
        },
        "AgriCrop": {
            "description": "Agricultural crop",
            "attributes": {
                "name": {"type": "Text", "description": "Crop name"},
                "location": {"type": "geo:json", "description": "Crop location"},
                "cropType": {"type": "Text", "description": "Type of crop"},
                "plantingDate": {"type": "DateTime", "description": "Planting date"}
            }
        },
        "AgriTree": {
            "description": "Individual agricultural tree",
            "attributes": {
                "name": {"type": "Text", "description": "Tree identifier"},
                "location": {"type": "geo:json", "description": "Tree location"},
                "species": {"type": "Text", "description": "Tree species"}
            }
        },
        "OliveTree": {
            "description": "Individual olive tree",
            "attributes": {
                "name": {"type": "Text", "description": "Tree identifier"},
                "location": {"type": "geo:json", "description": "Tree location"},
                "age": {"type": "Number", "description": "Tree age in years"}
            }
        },
        "Vine": {
            "description": "Individual vine plant",
            "attributes": {
                "name": {"type": "Text", "description": "Vine identifier"},
                "location": {"type": "geo:json", "description": "Vine location"},
                "variety": {"type": "Text", "description": "Grape variety"}
            }
        },
        "FruitTree": {
            "description": "Fruit tree",
            "attributes": {
                "name": {"type": "Text", "description": "Tree identifier"},
                "location": {"type": "geo:json", "description": "Tree location"},
                "species": {"type": "Text", "description": "Fruit species"}
            }
        },
        "AgriBuilding": {
            "description": "Agricultural building or structure",
            "attributes": {
                "name": {"type": "Text", "description": "Building name"},
                "location": {"type": "geo:json", "description": "Building location"},
                "buildingType": {"type": "Text", "description": "Type of building"},
                "area": {"type": "Number", "description": "Floor area"}
            }
        },
        "WaterSource": {
            "description": "Water source for irrigation",
            "attributes": {
                "name": {"type": "Text", "description": "Source name"},
                "location": {"type": "geo:json", "description": "Source location"},
                "sourceType": {"type": "Text", "description": "Type of source"},
                "capacity": {"type": "Number", "description": "Capacity in liters"}
            }
        },
        "Well": {
            "description": "Water well",
            "attributes": {
                "name": {"type": "Text", "description": "Well name"},
                "location": {"type": "geo:json", "description": "Well location"},
                "depth": {"type": "Number", "description": "Well depth"},
                "flowRate": {"type": "Number", "description": "Flow rate L/min"}
            }
        },
        "IrrigationOutlet": {
            "description": "Irrigation outlet point",
            "attributes": {
                "name": {"type": "Text", "description": "Outlet identifier"},
                "location": {"type": "geo:json", "description": "Outlet location"},
                "outletType": {"type": "Text", "description": "Type of outlet"}
            }
        },
        "Spring": {
            "description": "Natural water spring",
            "attributes": {
                "name": {"type": "Text", "description": "Spring name"},
                "location": {"type": "geo:json", "description": "Spring location"},
                "flowRate": {"type": "Number", "description": "Flow rate L/min"}
            }
        },
        "Pond": {
            "description": "Water pond or reservoir",
            "attributes": {
                "name": {"type": "Text", "description": "Pond name"},
                "location": {"type": "geo:json", "description": "Pond boundaries"},
                "capacity": {"type": "Number", "description": "Capacity in m³"}
            }
        },
        "IrrigationSystem": {
            "description": "Irrigation system",
            "attributes": {
                "name": {"type": "Text", "description": "System name"},
                "location": {"type": "geo:json", "description": "System coverage"},
                "systemType": {"type": "Text", "description": "Type of system"}
            }
        },
        "PhotovoltaicDevice": {
            "description": "Photovoltaic device (Smart Data Models GreenEnergy)",
            "attributes": {
                "name": {"type": "Text", "description": "Installation name"},
                "location": {"type": "geo:json", "description": "Installation location"},
                "NominalPower": {"type": "Number", "description": "Nominal power in W"},
                "panelDimension": {"type": "Text", "description": "Panel width, length and height (object)"},
                "dateLastReported": {"type": "DateTime", "description": "Last report time (required by the schema)"}
            }
        },
        "PhotovoltaicInstallation": {
            "description": "Photovoltaic solar installation (old own type, read only)",
            "attributes": {
                "name": {"type": "Text", "description": "Installation name"},
                "location": {"type": "geo:json", "description": "Installation location"},
                "capacity": {"type": "Number", "description": "Capacity in kW"},
                "panelCount": {"type": "Number", "description": "Number of panels"}
            }
        },
        "EnergyStorageSystem": {
            "description": "Energy storage system (battery)",
            "attributes": {
                "name": {"type": "Text", "description": "System name"},
                "location": {"type": "geo:json", "description": "System location"},
                "capacity": {"type": "Number", "description": "Capacity in kWh"},
                "technology": {"type": "Text", "description": "Battery technology"}
            }
        },
        "Device": {
            "description": "IoT device (SDM dataModel.Device)",
            "attributes": {
                "name": {"type": "Text", "description": "Device name"},
                "location": {"type": "geo:json", "description": "Device location"},
                "deviceType": {"type": "Text", "description": "Type of device"}
            }
        },
        "LivestockGroup": {
            "description": "Group of livestock animals",
            "attributes": {
                "name": {"type": "Text", "description": "Group name"},
                "location": {"type": "geo:json", "description": "Group location"},
                "species": {"type": "Text", "description": "Animal species"},
                "count": {"type": "Number", "description": "Number of animals"}
            }
        },
        "LivestockFarm": {
            "description": "Livestock farm",
            "attributes": {
                "name": {"type": "Text", "description": "Farm name"},
                "location": {"type": "geo:json", "description": "Farm boundaries"},
                "farmType": {"type": "Text", "description": "Type of farm"}
            }
        },
    }

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({
        'status': 'healthy',
        'timestamp': datetime.utcnow().isoformat(),
        'service': 'sdm-integration'
    })

@app.route('/sdm/entities', methods=['GET'])
@require_auth
def list_sdm_entities():
    """List available SDM entity types"""
    try:
        entities = get_sdm_entities()
        return jsonify({
            'entities': entities,
            'count': len(entities),
            'tenant': g.tenant
        })
    except Exception as e:
        logger.error(f"Error listing SDM entities: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/sdm/entities/<entity_type>', methods=['GET'])
@require_auth
def get_sdm_entity_schema(entity_type):
    """Get SDM entity schema"""
    try:
        entities = get_sdm_entities()
        if entity_type not in entities:
           return jsonify({'error': 'Entity type not found'}), 404
        
        return jsonify({
            'entityType': entity_type,
            'schema': entities[entity_type],
            'tenant': g.tenant
        })
    except Exception as e:
        logger.error(f"Error getting SDM entity schema: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/sdm/entities/<entity_type>/instances', methods=['GET'])
@require_auth
def list_entity_instances(entity_type):
    """List instances of a specific entity type"""
    try:
        # Query Orion-LD for entities of this type
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {
            'type': entity_type,
            'options': 'count'
        }
        if entity_type == 'Device':
            params['q'] = DEVICE_NOT_GATEWAY_Q  # gateways are not sensors
        
        # Add pagination support
        limit = request.args.get('limit', type=int)
        offset = request.args.get('offset', type=int)
        
        if limit is not None:
            params['limit'] = limit
        if offset is not None:
            params['offset'] = offset
        
        headers = {
            'Accept': 'application/ld+json'
        }
        headers = inject_fiware_headers(headers, g.tenant)
        
        response = requests.get(orion_url, params=params, headers=headers, timeout=10)
        
        # Handle tenant not found (404) - return empty list instead of error
        if response.status_code == 404:
            logger.info(f"Tenant {g.tenant} not found in Orion-LD for {entity_type}, returning empty list")
            return jsonify({
                'entityType': entity_type,
                'instances': [],
                'count': 0,
                'tenant': g.tenant
            }), 200
        
        if response.status_code != 200:
            logger.error(f"Failed to query Orion for {entity_type}: {response.status_code} - {response.text}")
            return jsonify({'error': 'Failed to query Orion'}), 500
            
        # Get total count from header
        total_count = int(response.headers.get('NGSILD-Results-Count', 0))
        
        # Get actual entities
        params.pop('options')
        response = requests.get(orion_url, params=params, headers=headers, timeout=10)
        
        # Handle tenant not found (404) - return empty list instead of error
        if response.status_code == 404:
            logger.info(f"Tenant {g.tenant} not found in Orion-LD for {entity_type}, returning empty list")
            return jsonify({
                'entityType': entity_type,
                'instances': [],
                'count': 0,
                'tenant': g.tenant
            }), 200
        
        if response.status_code != 200:
            logger.error(f"Failed to get entities from Orion for {entity_type}: {response.status_code} - {response.text}")
            return jsonify({'error': 'Failed to get entities from Orion'}), 500
        
        entities = response.json()
        
        # Ensure entities is a list (Orion-LD may return a single object or a list)
        if not isinstance(entities, list):
            entities = [entities] if entities else []
        
        # Log the operation
        log_entity_operation('list', None, entity_type, g.tenant, g.farmer_id, 
                           {'count': len(entities)})
        
        return jsonify({
            'entityType': entity_type,
            'instances': entities,
            'count': len(entities),
            'total': total_count,
            'tenant': g.tenant
        })
    
    except requests.exceptions.Timeout:
        logger.error(f"Timeout querying Orion-LD for {entity_type}")
        return jsonify({'error': 'Timeout querying Orion-LD'}), 500
    except Exception as e:
        logger.error(f"Error listing entity instances for {entity_type}: {e}", exc_info=True)
        return jsonify({'error': 'Internal server error'}), 500


def _reject_unaccepted_entity_type(entity_type):
    """422 response when the URL entity type is outside the closed list, else None.

    The guard logs and decides; with enforcement off it returns nothing.
    """
    rejected = ENTITY_TYPE_GUARD.check(
        [entity_type],
        tenant=g.tenant,
        path=request.path,
        module_id=request.headers.get('X-Module-Id'),
    )
    if not rejected:
        return None
    return jsonify({
        'error': 'Entity type not accepted',
        'types': rejected,
        'hint': 'Accepted types are listed in config/entity-types of the platform repository',
    }), 422


def _reject_attribute_shape(attributes):
    """400 when one of the attributes about to be forwarded has a shape that is not."""
    name = attribute_problem(attributes)
    if name is None:
        return None
    return jsonify({'error': 'Invalid entity body', 'attribute': name[:128]}), 400


@app.route('/sdm/entities/<entity_type>/instances', methods=['POST'])
@require_auth
def create_entity_instance(entity_type):
    """Create a new entity instance using SDM"""
    created_id = None  # set once Orion accepted the entity, for rollback on later errors
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400
        if not isinstance(data, dict):
            return jsonify({'error': 'Invalid entity body'}), 400

        rejection = _reject_unaccepted_entity_type(entity_type)
        if rejection:
            return rejection

        # The same roles as registering a sensor in entity-manager. The entity takes the
        # type of the URL; a body that names a Device under another one is refused too.
        names_device = declares_device({'type': entity_type}) or declares_device(data)
        if names_device and not is_installer(getattr(g, 'user_roles', None)):
            return jsonify({'error': 'Insufficient permissions'}), 403

        # Check tenant limits
        if not _check_tenant_limits(g.tenant, entity_type):
            return jsonify({
                'error': f'Tenant limit reached for {entity_type}. Please upgrade your plan.'
            }), 403
        
        # Add type and ID to entity
        entity_id = data.get('id') or generate_entity_id(entity_type)
        if not isinstance(entity_id, str) or "/" in entity_id or not valid_identifier(entity_id):
            return jsonify({'error': 'Invalid identifier'}), 400
        
        # Ensure proper URN format
        if not entity_id.startswith('urn:ngsi-ld:'):
            entity_id = f"urn:ngsi-ld:{entity_type}:{entity_id}"
        elif data.get('id') and entity_id.split(':')[2] != local_name(entity_type):
            return jsonify({'error': 'The id must be of the entity type'}), 400
        # urn:ngsi-ld:<type>:<own part>, with no empty part
        if len(entity_id.split(':')) < 4 or not all(entity_id.split(':')):
            return jsonify({'error': 'Invalid identifier'}), 400

        # The last part of the id becomes the device id in the IoT Agent, one per tenant
        # whatever the entity type: choosing it takes the roles that register sensors.
        if (entity_type in IOT_ENTITY_TYPES and data.get('id')
                and not is_installer(getattr(g, 'user_roles', None))):
            return jsonify({'error': 'Insufficient permissions'}), 403

        # IoT types: validate everything BEFORE writing to Orion, so a rejected
        # request leaves no orphan entity behind.
        profile_id = None
        parcels = []
        if entity_type in IOT_ENTITY_TYPES:
            profile_id = _device_profile_id(data)
            if not profile_id:
                return jsonify({
                    'error': f'DeviceProfile is required for IoT entity type {entity_type}. '
                             'Provide hasDeviceProfile as a Relationship with a valid profile ID.'
                }), 400
            if entity_type == 'Device':
                if not _point_location(data.get('location')):
                    return jsonify({'error': 'Device requires a Point location.'}), 400
                # The list may start with a non-parcel owner (e.g. a solar park),
                # but it must still carry at least one parcel.
                parcels = _parcel_links(data.get('controlledAsset'))
                if not any(u.startswith('urn:ngsi-ld:AgriParcel:') for u in parcels):
                    return jsonify({'error': 'Device requires at least one parcel (urn:ngsi-ld:AgriParcel:...) in controlledAsset.'}), 400

        # Build NGSI-LD compliant entity with unified SOTA context
        entity_data = {
            '@context': SOTA_CONTEXT,
            'id': entity_id,
            'type': entity_type
        }
        
        # Add properties from data (convert to NGSI-LD Property format)
        for key, value in data.items():
            if key in ['id', 'type', '@context']:
                continue
            if isinstance(value, dict) and 'type' in value:
                # Already in NGSI-LD format
                entity_data[key] = value
            else:
                # Convert to NGSI-LD Property format
                entity_data[key] = {
                    'type': 'Property',
                    'value': value
                }
        rejection = _reject_attribute_shape(entity_data)
        if rejection:
            return rejection

        if entity_type in IOT_ENTITY_TYPES:
            # Canonical profile link: hasDeviceProfile with a full URN, whatever came in
            entity_data.pop('refDeviceProfile', None)
            entity_data['hasDeviceProfile'] = {
                'type': 'Relationship',
                'object': f'urn:ngsi-ld:DeviceProfile:{profile_id}'
            }
            if entity_type == 'Device':
                # Canonical parcel link: always a list, even with one parcel
                entity_data['controlledAsset'] = {'type': 'Relationship', 'object': parcels}

        # Send to Orion-LD
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        headers = inject_fiware_headers({}, g.tenant, body=entity_data)
        
        logger.info(f"Creating entity {entity_id} of type {entity_type} for tenant {g.tenant}")
        logger.debug(f"Entity data: {entity_data}")
        logger.debug(f"Orion URL: {orion_url}")
        
        try:
            response = requests.post(orion_url, json=entity_data, headers=headers, timeout=10)
        except requests.exceptions.Timeout:
            # The entity may have been written despite the timeout; a DELETE of a
            # missing entity is a harmless 404, so compensate for IoT types. Only for
            # an id generated here: one sent by the client may be of an older entity.
            if entity_type in IOT_ENTITY_TYPES:
                if data.get('id'):
                    logger.error(f"Creation of {entity_id} (tenant {g.tenant}) timed out; it may exist without provisioning")
                else:
                    _rollback_entity(entity_id, g.tenant)
            raise
        logger.info(f"Orion response status: {response.status_code}")
        
        if response.status_code in [200, 201]:
            created_id = entity_id
            # Log the operation
            log_entity_operation('create', entity_id, entity_type, g.tenant, g.farmer_id, 
                               {'attributes': list(entity_data.keys())})
            
            # Build response
            response_data = {
                'message': 'Entity created successfully',
                'entity': entity_data,
                'entity_id': entity_id,
                'tenant': g.tenant
            }
            
            # =================================================================
            # IoT PROVISIONING: For Device/Sensor types, provision in IoT Agent
            # =================================================================
            if entity_type in IOT_ENTITY_TYPES:
                logger.info(f"Entity type {entity_type} requires IoT provisioning")
                
                # Extract location if present
                location = None
                if 'location' in data:
                    loc = data['location']
                    if isinstance(loc, dict) and 'coordinates' in loc:
                        location = loc
                    elif isinstance(loc, dict) and 'value' in loc:
                        location = loc['value']
                
                # Extract controlled properties if present
                # Get device name
                device_name = data.get('name', entity_id)
                if isinstance(device_name, dict):
                    device_name = device_name.get('value', entity_id)

                # Provision in IoT Agent
                iot_result = provision_iot_device(
                    entity_id=entity_id,
                    entity_type=entity_type,
                    tenant_id=g.tenant,
                    device_name=device_name,
                    location=location,
                    profile_id=profile_id
                )
                
                # Add IoT provisioning result to response
                response_data['iot_provisioning'] = {
                    'provisioned': iot_result['provisioned'],
                    'status': 'ready' if iot_result['provisioned'] else 'failed'
                }
                
                if iot_result['provisioned']:
                    if is_installer(getattr(g, 'user_roles', None)):
                        response_data['mqtt_credentials'] = iot_result['mqtt']
                        # Also at the top level for easier access in Success Modal
                        response_data['api_key'] = iot_result['api_key']
                        response_data['mqtt_topics'] = iot_result['mqtt']['topics'] if iot_result['mqtt'] else None
                    response_data['message'] = 'Entity created and IoT device provisioned successfully'
                    logger.info(f"IoT provisioning successful for {entity_id}")
                else:
                    logger.warning(f"IoT provisioning failed for {entity_id} (tenant {g.tenant}): {iot_result['error']}")
                    # Compensate: do not leave a Device in Orion without IoT Agent provisioning
                    _rollback_entity(entity_id, g.tenant)
                    return jsonify({
                        'error': iot_result['error'] or 'IoT provisioning failed',
                        'entity_id': entity_id
                    }), 502
            
            return jsonify(response_data), 201
        else:
            logger.error(f"Orion error: {response.status_code} - {response.text}")
            return jsonify({
                'error': 'Failed to create entity in Orion',
                'orion_status': response.status_code,
                'orion_response': response.text[:500] if response.text else None
            }), 500
    
    except Exception as e:
        if created_id and entity_type in IOT_ENTITY_TYPES:
            # Error after the Orion write: remove the entity, leave no leftovers
            _rollback_entity(created_id, g.tenant)
        return internal_error(e, 'sdm_create_entity')

@app.route('/sdm/entities/<entity_type>/instances/<entity_id>', methods=['GET'])
@require_auth
@require_entity_ownership
def get_sdm_entity_instance(entity_type, entity_id):
    """Get specific SDM entity instance"""
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
        headers = {
            'Accept': 'application/ld+json'
        }
        headers = inject_fiware_headers(headers, g.tenant)
        
        response = requests.get(orion_url, headers=headers)
        if response.status_code == 200:
            entity = response.json()
            return jsonify({
                'entity': entity,
                'tenant': g.tenant
            })
        elif response.status_code == 404:
            return jsonify({'error': 'Entity not found'}), 404
        else:
            return jsonify({'error': 'Failed to get entity from Orion'}), 500
    
    except Exception as e:
        logger.error(f"Error getting SDM entity instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/sdm/entities/<entity_type>/instances/<entity_id>', methods=['PATCH'])
@require_auth
@require_entity_ownership
def update_sdm_entity_instance(entity_type, entity_id):
    """Update specific SDM entity instance attributes"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400
        if not isinstance(data, dict):
            return jsonify({'error': 'Invalid entity body'}), 400
        rejection = _reject_attribute_shape(data)
        if rejection:
            return rejection

        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}/attrs"
        # Attribute fragment: no @context in the body -> application/json + Link.
        headers = inject_fiware_headers({}, g.tenant, body=data)
        
        response = requests.patch(orion_url, json=data, headers=headers)
        if response.status_code in [200, 204]:
            # Log the operation
            log_entity_operation('update', entity_id, entity_type, g.tenant, g.farmer_id, 
                               {'updated_attributes': list(data.keys())})
            
            return jsonify({
                'message': 'SDM entity updated successfully',
                'entity_id': entity_id,
                'updated_attributes': list(data.keys()),
                'tenant': g.tenant
            })
        elif response.status_code == 404:
            return jsonify({'error': 'Entity not found'}), 404
        else:
            return jsonify({'error': 'Failed to update entity in Orion'}), 500
    
    except Exception as e:
        logger.error(f"Error updating SDM entity instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/sdm/entities/<entity_type>/instances/<entity_id>', methods=['DELETE'])
@require_auth
@require_entity_ownership
def delete_sdm_entity_instance(entity_type, entity_id):
    """Delete specific SDM entity instance"""
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
        headers = {}
        headers = inject_fiware_headers(headers, g.tenant)
        
        response = requests.delete(orion_url, headers=headers)
        if response.status_code in [200, 204]:
            # Log the operation
            log_entity_operation('delete', entity_id, entity_type, g.tenant, g.farmer_id)
            
            return jsonify({
                'message': 'SDM entity deleted successfully',
                'entity_id': entity_id,
                'tenant': g.tenant
            })
        elif response.status_code == 404:
            return jsonify({'error': 'Entity not found'}), 404
        else:
            return jsonify({'error': 'Failed to delete entity from Orion'}), 500
    
    except Exception as e:
        logger.error(f"Error deleting SDM entity instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/sdm/entities/<entity_type>/batch', methods=['POST'])
@require_auth
def create_entity_batch(entity_type):
    """
    Batch create entities of <entity_type> from a simplified list of records.

    Body: { "entities": [ { "name": str, "lat": float, "lng": float, ... }, ... ] }
    Response 201: { "created": N, "errors": [], "entity_ids": [...] }
    Response 207: { "created": N, "errors": [...], "entity_ids": [...] }

    Skips IoT provisioning — intended for static assets (trees, crop elements,
    structural assets) imported from GPS surveys or GeoJSON/CSV files.
    Maximum 500 entities per request.
    """
    try:
        data = request.get_json()
        if not data or 'entities' not in data:
            return jsonify({'error': 'Body must contain an "entities" array'}), 400

        rejection = _reject_unaccepted_entity_type(entity_type)
        if rejection:
            return rejection

        rows = data['entities']
        if not isinstance(rows, list) or len(rows) == 0:
            return jsonify({'error': '"entities" must be a non-empty array'}), 400

        MAX_BATCH = 500
        if len(rows) > MAX_BATCH:
            return jsonify({'error': f'Maximum {MAX_BATCH} entities per batch request'}), 400

        RESERVED = {'name', 'lat', 'lng', 'latitude', 'longitude', 'description', 'id'}

        ngsi_entities = []
        for i, row in enumerate(rows):
            name = row.get('name') or f'{entity_type}_{i + 1}'
            lat  = row.get('lat') or row.get('latitude')
            lng  = row.get('lng') or row.get('longitude')

            entity_id = f"urn:ngsi-ld:{entity_type}:{uuid.uuid4().hex[:16]}"

            entity: dict = {
                '@context': SOTA_CONTEXT,
                'id': entity_id,
                'type': entity_type,
                'name': {'type': 'Property', 'value': name},
            }

            if row.get('description'):
                entity['description'] = {'type': 'Property', 'value': row['description']}

            if lat is not None and lng is not None:
                entity['location'] = {
                    'type': 'GeoProperty',
                    'value': {'type': 'Point', 'coordinates': [float(lng), float(lat)]},
                }

            # Forward any extra columns as Properties
            for k, v in row.items():
                if k in RESERVED or v is None or v == '':
                    continue
                entity[k] = {'type': 'Property', 'value': v}

            ngsi_entities.append(entity)

        # Orion-LD batch create endpoint
        batch_url = f"{ORION_URL}/ngsi-ld/v1/entityOperations/create"
        headers = inject_fiware_headers({}, g.tenant, body=ngsi_entities)

        response = requests.post(batch_url, json=ngsi_entities, headers=headers)

        entity_ids = [e['id'] for e in ngsi_entities]

        if response.status_code in [200, 201, 204]:
            log_entity_operation(
                'batch_create', entity_type, entity_type, g.tenant, g.farmer_id,
                {'count': len(ngsi_entities)}
            )
            return jsonify({'created': len(ngsi_entities), 'errors': [], 'entity_ids': entity_ids}), 201

        # 207 Multi-Status: Orion returns partial success
        if response.status_code == 207:
            result = response.json() if response.content else {}
            success_ids = result.get('success', entity_ids)
            errors = result.get('errors', [])
            log_entity_operation(
                'batch_create', entity_type, entity_type, g.tenant, g.farmer_id,
                {'count': len(success_ids), 'errors': len(errors)}
            )
            return jsonify({'created': len(success_ids), 'errors': errors, 'entity_ids': success_ids}), 207

        logger.error(f"Orion batch create failed {response.status_code}: {response.text[:300]}")
        return jsonify({'error': 'Batch create failed', 'detail': response.text[:300]}), 500

    except Exception as e:
        logger.error(f"Error in batch create ({entity_type}): {e}")
        return jsonify({'error': 'Internal server error'}), 500


@app.route('/version', methods=['GET'])
def version():
    """Get service version"""
    return jsonify({
        'service': 'sdm-integration',
        'version': '1.0.0',
        'timestamp': datetime.utcnow().isoformat()
    })

if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    debug = LOG_LEVEL == 'DEBUG'
    
    logger.info(f"Starting SDM Integration API on port {port}")
    app.run(host='0.0.0.0', port=port, debug=debug)


@app.route('/sdm/entities/<entity_id>/iot/regenerate-key', methods=['POST'])
@require_auth
@require_entity_ownership
def regenerate_iot_key(entity_id):
    """Regenerate IoT Agent API Key for a device"""
    try:
        # Get entity type from Orion to confirm it's an IoT device
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
        headers = inject_fiware_headers({'Accept': 'application/ld+json'}, g.tenant)
        response = requests.get(orion_url, headers=headers)
        
        if response.status_code != 200:
            return jsonify({'error': 'Entity not found'}), 404
            
        entity = response.json()
        entity_type = entity['type']
        
        if entity_type not in IOT_ENTITY_TYPES:
             return jsonify({'error': f'Entity type {entity_type} does not support IoT provisioning'}), 400
             
        # Extract name for device naming consistency
        device_name = entity_id.split(':')[-1]
        if 'name' in entity:
             val = entity['name']
             device_name = val['value'] if isinstance(val, dict) and 'value' in val else val

        profile_id = _device_profile_id(entity)

        if not profile_id:
            return jsonify({
                'error': 'Entity has no hasDeviceProfile. Cannot regenerate key without a valid DeviceProfile. '
                         'Re-provision the sensor with a profile first.'
            }), 400

        # Re-provision with profile (generates a new key)
        result = provision_iot_device(
            entity_id=entity_id,
            entity_type=entity_type,
            tenant_id=g.tenant,
            device_name=device_name,
            profile_id=profile_id
        )
        
        if result['provisioned']:
            return jsonify({
                'message': 'API Key regenerated successfully',
                'api_key': result['api_key'],
                'mqtt': result['mqtt']
            })
        else:
            return jsonify({'error': result['error']}), 500
            
    except Exception as e:
        logger.error(f"Error regenerating key for {entity_id}: {e}")
        return jsonify({'error': 'Internal server error'}), 500

@app.route('/sdm/entities/<entity_id>/iot/details', methods=['GET'])
@require_auth
@require_entity_ownership
def get_iot_details(entity_id):
    """Get IoT connection details (excluding sensitive key)"""
    try:
        # Generate the topic structure deterministically based on ID
        # Note: We can't show the full topic because we don't know the API Key 
        # (it's hashed in IoTA). We show a placeholder.
        
        device_id = entity_id.split(':')[-1]
        
        return jsonify({
            'endpoint': mqtt_endpoint_for_devices(),
            'device_id': device_id,
            'topics': {
                'publish_data': f'/<API_KEY>/{device_id}/attrs',
                'commands': f'/<API_KEY>/{device_id}/cmd'
            },
            'note': 'API Key is hidden. Regenerate if lost.'
        })
    except Exception as e:
        logger.error(f"Error getting IoT details for {entity_id}: {e}")
        return jsonify({'error': 'Internal server error'}), 500
