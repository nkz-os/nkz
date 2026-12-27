#!/usr/bin/env python3
"""
Entities Blueprint - Extracted from entity_management_api.py
"""
import os
import sys
import json
import logging
import uuid
import re
from typing import Optional, Dict, Any
from datetime import datetime
from urllib.parse import quote

from flask import Blueprint, request, jsonify, g
from psycopg2.extras import RealDictCursor
import requests

from common.auth_middleware import require_auth, inject_fiware_headers
from common.api_errors import internal_error
from common.ngsi_payload_guard import shorthand_null_attributes
from db_helper import get_db_connection_with_tenant, return_db_connection, get_db_connection_simple
from ngsi_read_guard import valid_identifier, valid_name
from helpers.route_identifiers import is_stored_entity_id
from helpers.geometry import geometry_area_ha

# Import shared helpers
from helpers import (
    ORION_URL, CONTEXT_URL, _extract_number,
    get_limits_for_tenant, _count_all_entities, _count_entities_by_type, _count_robots, _count_sensors, _is_robot,
    _check_entity_total_limit, _check_parcel_count_limit, _sum_parcel_area,
    _count_parcels, _is_subparcel, _parent_parcel_id,
    MAX_ROBOTS, MAX_SENSORS, MAX_AREA_HECTARES,
    SENSOR_ENTITY_TYPES, PARCEL_ENTITY_TYPES,
    ROBOT_ENTITY_TYPES, ROBOT_MACHINE_TYPE, ROBOT_MACHINE_CATEGORY,
    log_entity_operation, require_entity_ownership
)

logger = logging.getLogger(__name__)

# NGSI-LD Smart Data Model type allowlist
# Only recognized FIWARE SDM types can be created via the wizard.
# Custom/invented types are rejected with 422.
SDM_ALLOWED_TYPES = {
    'AgriParcel', 'AgriCrop', 'AgriBuilding', 'AgriSensor',
    'AgriculturalRobot', 'Device', 'ManufacturingMachine', 'WeatherObserved', 'WeatherForecast',
    'CarbonAssessment', 'CarbonStock', 'VegetationIndex',
    'AgriParcelOperation', 'AgriParcelRecord',
    'CropHealthObservation', 'SoilObservation',
    'ManagementPractice', 'IrrigationOperation',
    'Animal', 'LivestockFarm', 'Building', 'Farm',
    'AgriGreenhouse',
}

entities_bp = Blueprint('entities', __name__)


def _get_user_roles():
    """Get user roles from Flask g (set by auth middleware)"""
    roles = g.get('roles', [])
    if not roles:
        payload = g.get('current_user', {})
        if payload:
            roles = payload.get('realm_access', {}).get('roles', [])
    return roles


def get_entity_types():
    """Get available entity types from configuration"""
    default_types = {
        "robot_types": {
            "harvester_robot": {
                "name": "Harvester Robot",
                "description": "Robot for harvesting crops",
                "attributes": {
                    "status": {"type": "Text", "description": "Current status"},
                    "battery_level": {"type": "Number", "description": "Battery percentage"},
                    "current_task": {"type": "Text", "description": "Current task"},
                    "location": {"type": "geo:json", "description": "Robot location"},
                    "speed": {"type": "Number", "description": "Current speed"},
                    "payload": {"type": "Number", "description": "Current payload weight"}
                }
            },
            "sprayer_robot": {
                "name": "Sprayer Robot",
                "description": "Robot for spraying pesticides/herbicides",
                "attributes": {
                    "status": {"type": "Text", "description": "Current status"},
                    "tank_level": {"type": "Number", "description": "Tank level percentage"},
                    "spray_rate": {"type": "Number", "description": "Current spray rate"},
                    "location": {"type": "geo:json", "description": "Robot location"}
                }
            }
        },
        "sensor_types": {
            "soil_sensor": {
                "name": "Soil Sensor",
                "description": "Sensor for soil conditions",
                "attributes": {
                    "moisture": {"type": "Number", "description": "Soil moisture percentage"},
                    "ph": {"type": "Number", "description": "Soil pH level"},
                    "temperature": {"type": "Number", "description": "Soil temperature"},
                    "location": {"type": "geo:json", "description": "Sensor location"}
                }
            },
            "weather_sensor": {
                "name": "Weather Sensor",
                "description": "Environmental weather sensor",
                "attributes": {
                    "temperature": {"type": "Number", "description": "Air temperature"},
                    "humidity": {"type": "Number", "description": "Air humidity percentage"},
                    "pressure": {"type": "Number", "description": "Atmospheric pressure"},
                    "wind_speed": {"type": "Number", "description": "Wind speed"},
                    "location": {"type": "geo:json", "description": "Sensor location"}
                }
            }
        },
        "parcel_types": {
            "olive_grove": {
                "name": "Olive Grove",
                "description": "Olive tree plantation",
                "attributes": {
                    "area": {"type": "Number", "description": "Parcel area in hectares"},
                    "tree_count": {"type": "Number", "description": "Number of olive trees"},
                    "variety": {"type": "Text", "description": "Olive variety"},
                    "planting_date": {"type": "DateTime", "description": "Planting date"},
                    "location": {"type": "geo:json", "description": "Parcel boundaries"}
                }
            },
            "vineyard": {
                "name": "Vineyard",
                "description": "Grape vine plantation",
                "attributes": {
                    "area": {"type": "Number", "description": "Parcel area in hectares"},
                    "row_count": {"type": "Number", "description": "Number of vine rows"},
                    "variety": {"type": "Text", "description": "Grape variety"},
                    "planting_date": {"type": "DateTime", "description": "Planting date"},
                    "location": {"type": "geo:json", "description": "Parcel boundaries"}
                }
            }
        }
    }
    return default_types


# === Lines 540-589 from entity_management_api.py ===
@entities_bp.route('/api/entities/inventory', methods=['GET'])
@require_auth
def get_entity_inventory():
    """
    Get entity inventory for current tenant
    Returns list of entity types and counts for context-aware risk configuration
    """
    try:
        tenant = g.tenant
        headers = inject_fiware_headers({}, tenant)

        # Get all entities from Orion-LD
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {'limit': 1000}

        response = requests.get(orion_url, params=params, headers=headers, timeout=30)
        if response.status_code != 200:
            return jsonify({'error': 'Failed to get entities from Orion'}), 500

        entities = response.json()
        if not isinstance(entities, list):
            entities = []

        # Group by entity type
        inventory = {}
        for entity in entities:
            entity_type = entity.get('type', 'Unknown')
            if entity_type not in inventory:
                inventory[entity_type] = {
                    'type': entity_type,
                    'count': 0,
                    'entities': []
                }
            inventory[entity_type]['count'] += 1
            inventory[entity_type]['entities'].append({
                'id': entity.get('id'),
                'name': entity.get('name', {}).get('value', entity.get('id'))
            })

        # Convert to list format
        result = list(inventory.values())

        return jsonify({
            'inventory': result,
            'tenant': tenant
        }), 200

    except Exception as e:
        logger.error(f"Error getting entity inventory: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 721-734 from entity_management_api.py ===
@entities_bp.route('/entity-types', methods=['GET'])
@require_auth
def list_entity_types():
    """List all available entity types"""
    try:
        entity_types = get_entity_types()
        return jsonify({
            'entity_types': entity_types,
            'count': sum(len(types) for types in entity_types.values()),
            'tenant': g.tenant
        })
    except Exception as e:
        logger.error(f"Error listing entity types: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 736-758 from entity_management_api.py ===
@entities_bp.route('/entity-types/<category>/<type_name>', methods=['GET'])
@require_auth
def get_entity_type(category, type_name):
    """Get specific entity type definition"""
    try:
        entity_types = get_entity_types()

        if category not in entity_types:
            return jsonify({'error': 'Category not found'}), 404

        if type_name not in entity_types[category]:
            return jsonify({'error': 'Entity type not found'}), 404

        return jsonify({
            'category': category,
            'type_name': type_name,
            'definition': entity_types[category][type_name],
            'tenant': g.tenant
        })

    except Exception as e:
        logger.error(f"Error getting entity type: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 760-797 from entity_management_api.py ===
@entities_bp.route('/entity-types/<category>/<type_name>', methods=['POST'])
@require_auth
def create_entity_type(category, type_name):
    """Create new entity type definition"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        # Validate required fields
        required_fields = ['name', 'description', 'attributes']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'Missing required field: {field}'}), 400

        # Store entity type definition (in production, this would be stored in database)
        entity_types = get_entity_types()

        if category not in entity_types:
            entity_types[category] = {}

        entity_types[category][type_name] = {
            'name': data['name'],
            'description': data['description'],
            'attributes': data['attributes'],
            'created_at': datetime.utcnow().isoformat()
        }

        return jsonify({
            'message': 'Entity type created successfully',
            'category': category,
            'type_name': type_name,
            'definition': entity_types[category][type_name]
        }), 201

    except Exception as e:
        logger.error(f"Error creating entity type: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 799-820 from entity_management_api.py ===
@entities_bp.route('/entity-types/<category>/<type_name>', methods=['DELETE'])
@require_auth
def delete_entity_type(category, type_name):
    """Delete entity type definition"""
    try:
        entity_types = get_entity_types()

        if category not in entity_types or type_name not in entity_types[category]:
            return jsonify({'error': 'Entity type not found'}), 404

        del entity_types[category][type_name]

        return jsonify({
            'message': 'Entity type deleted successfully',
            'category': category,
            'type_name': type_name
        })

    except Exception as e:
        logger.error(f"Error deleting entity type: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 822-855 from entity_management_api.py ===
@entities_bp.route('/instances/<entity_type>', methods=['GET'])
@require_auth
def list_instances(entity_type):
    """List instances of a specific entity type"""
    try:
        # Query Orion-LD for entities of this type
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {'type': entity_type}

        headers = {
            'Accept': 'application/ld+json'
        }
        headers = inject_fiware_headers(headers, g.tenant)

        response = requests.get(orion_url, params=params, headers=headers)
        if response.status_code != 200:
            return jsonify({'error': 'Failed to query Orion'}), 500

        entities = response.json()

        # Log the operation
        log_entity_operation('list', None, entity_type, g.tenant, g.farmer_id,
                           {'count': len(entities)})

        return jsonify({
            'entity_type': entity_type,
            'instances': entities,
            'count': len(entities),
            'tenant': g.tenant
        })

    except Exception as e:
        logger.error(f"Error listing instances: {e}")
        return jsonify({'error': 'Internal server error'}), 500


def _build_ngsild_urn(entity_type: str, tenant: str, custom_id: str | None = None) -> str:
    """Build NGSI-LD compliant URN: urn:ngsi-ld:<type>:<tenant>:<id>

    Per ETSI NGSI-LD spec, entity IDs MUST be URNs in the format:
    urn:ngsi-ld:<entity-type>:<remaining-parts>
    """
    _id = custom_id or str(uuid.uuid4())
    _id = _id.replace(':', '-').replace(' ', '_')
    return f"urn:ngsi-ld:{entity_type}:{tenant}:{_id}"


# === Lines 857-970 from entity_management_api.py ===
@entities_bp.route('/instances/<entity_type>', methods=['POST'])
@require_auth
def create_instance(entity_type):
    """Create new instance of entity type"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        # NGSI-LD Smart Data Model type allowlist
        if entity_type not in SDM_ALLOWED_TYPES:
            return jsonify({
                'error': f'Invalid entity type: {entity_type}',
                'error_en': f'Entity type "{entity_type}" is not a recognized FIWARE Smart Data Model type.',
                'allowed_types': sorted(SDM_ALLOWED_TYPES),
            }), 422

        # Add type and ID to entity — NGSI-LD URN format
        entity_id = data.get('id')
        if entity_id:
            if not entity_id.startswith('urn:ngsi-ld:'):
                entity_id = _build_ngsild_urn(entity_type, g.tenant, entity_id)
        else:
            entity_id = _build_ngsild_urn(entity_type, g.tenant)
        entity_data = {
            'id': entity_id,
            'type': entity_type,
            **data
        }

        # Enforcements por límites (por tipo)
        tenant = g.tenant
        # Cargar límites por tenant (override de env si existen en Orion)
        limits = get_limits_for_tenant(tenant) or {}
        max_robots = int(limits.get('maxRobots') or MAX_ROBOTS)
        max_sensors = int(limits.get('maxSensors') or MAX_SENSORS)
        max_area = float(limits.get('maxAreaHectares') or MAX_AREA_HECTARES)
        max_parcels = limits.get('maxParcels')  # None = unlimited
        max_entities_total = limits.get('maxEntitiesTotal')  # None = unlimited

        # Aggregate entity cap (Task 6: max_entities_total counts ALL entity types)
        if max_entities_total is not None:
            total_count = _count_all_entities(tenant)
            if not _check_entity_total_limit(total_count, max_entities_total):
                return jsonify({
                    'error': 'Entities total limit exceeded',
                    'error_en': 'Entities total limit exceeded',
                    'limit': int(max_entities_total),
                    'current': total_count,
                    'message': f'Tu plan permite un máximo de {max_entities_total} entidades. Actualiza a Pro para aumentar el límite.',
                    'message_en': f'Your plan allows up to {max_entities_total} entities. Upgrade to Pro to increase the limit.',
                }), 403

        # Límite de robots: tipos legados y ManufacturingMachine con category robot
        if _is_robot(entity_type, entity_data) and max_robots < 999999:
            robots_total = _count_robots(tenant)
            if robots_total >= max_robots:
                return jsonify({'error': 'Robot limit exceeded', 'limit': max_robots, 'current': robots_total}), 403
        # Límite de sensores - contar todos los tipos de sensores
        if entity_type in SENSOR_ENTITY_TYPES and max_sensors < 999999:
            sensors_total = _count_sensors(tenant)  # gateways do not use up the limit
            if sensors_total >= max_sensors:
                return jsonify({'error': 'Sensor limit exceeded', 'limit': max_sensors, 'current': sensors_total}), 403
        # A subparcel lies inside a parcel the plan already covers: no count, no area.
        is_subparcel = entity_type in PARCEL_ENTITY_TYPES and _is_subparcel(entity_data, tenant)

        # Parcel count limit (Task 5: max_parcels limits number of parcels regardless of area)
        if entity_type in PARCEL_ENTITY_TYPES and not is_subparcel and max_parcels is not None and int(max_parcels) >= 0:
            parcels_total = 0
            for ptype in PARCEL_ENTITY_TYPES:
                count = _count_parcels(ptype, tenant)
                if count is not None:
                    parcels_total += count
            if not _check_parcel_count_limit(parcels_total, max_parcels):
                return jsonify({
                    'error': 'Parcel count limit exceeded',
                    'error_en': 'Parcel count limit exceeded',
                    'limit': int(max_parcels),
                    'current': parcels_total,
                }), 403

        # Límite de superficie (ha) para parcelas
        if entity_type in PARCEL_ENTITY_TYPES and not is_subparcel and max_area < 1000000000:
            new_area = _extract_number(entity_data.get('area'))
            if new_area is None:
                new_area = 0.0
            current_area = _sum_parcel_area(entity_type, tenant)
            if (current_area + new_area) > max_area:
                return jsonify({
                    'error': 'Parcel area limit exceeded',
                    'limit_hectares': max_area,
                    'current_hectares': current_area,
                    'requested_hectares': new_area
                }), 403

        # Inject @context for NGSI-LD compliance
        entity_data['@context'] = CONTEXT_URL

        # Send to Orion-LD
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        headers = inject_fiware_headers({}, g.tenant, body=entity_data)

        response = requests.post(orion_url, json=entity_data, headers=headers)
        if response.status_code in [200, 201]:
            # Log the operation
            log_entity_operation('create', entity_id, entity_type, g.tenant, g.farmer_id,
                               {'attributes': list(entity_data.keys())})

            return jsonify({
                'message': 'Entity instance created successfully',
                'entity': entity_data,
                'tenant': g.tenant
            }), 201
        else:
            return jsonify({'error': 'Failed to create entity in Orion'}), 500

    except Exception as e:
        logger.error(f"Error creating instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 972-998 from entity_management_api.py ===
@entities_bp.route('/instances/<entity_type>/<entity_id>', methods=['GET'])
@require_auth
@require_entity_ownership
def get_instance(entity_type, entity_id):
    """Get specific entity instance"""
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
        logger.error(f"Error getting instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 1000-1038 from entity_management_api.py ===
@entities_bp.route('/instances/<entity_type>/<entity_id>', methods=['PATCH'])
@require_auth
@require_entity_ownership
def update_instance(entity_type, entity_id):
    """Update specific entity instance attributes"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        # Attribute fragments carry no @context: PATCH /attrs goes as
        # application/json + Link header (ETSI GS CIM 009 mutual exclusivity).
        data.pop('@context', None)

        # The broker mishandles the bare null token on /attrs; removal goes
        # through DELETE /entities/{id}/attrs/{name}.
        offending = shorthand_null_attributes(data)
        if offending:
            logger.warning(
                "Rejected NGSI-LD null shorthand: tenant=%s entity=%s attributes=%s",
                g.tenant, entity_id, offending,
            )
            return jsonify({
                'error': "Bare 'urn:ngsi-ld:null' is not accepted as an attribute value",
                'attributes': offending,
            }), 400

        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}/attrs"
        headers = inject_fiware_headers({}, g.tenant, body=data)

        response = requests.patch(orion_url, json=data, headers=headers)
        if response.status_code in [200, 204]:
            # Log the operation
            log_entity_operation('update', entity_id, entity_type, g.tenant, g.farmer_id,
                               {'updated_attributes': list(data.keys())})

            return jsonify({
                'message': 'Entity updated successfully',
                'entity_id': entity_id,
                'updated_attributes': list(data.keys()),
                'tenant': g.tenant
            })
        elif response.status_code == 404:
            return jsonify({'error': 'Entity not found'}), 404
        else:
            return jsonify({'error': 'Failed to update entity in Orion'}), 500

    except Exception as e:
        logger.error(f"Error updating instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 1040-1067 from entity_management_api.py ===
@entities_bp.route('/instances/<entity_type>/<entity_id>', methods=['DELETE'])
@require_auth
@require_entity_ownership
def delete_instance(entity_type, entity_id):
    """Delete specific entity instance"""
    try:
        import dataloggers
        if dataloggers.is_registered_device_urn(g.tenant, entity_id):
            # Sensors registered through /api/sensors/register also own an IoT Agent
            # device, a datalogger link and a broker ACL entry: remove them all.
            # Every step is idempotent and a failed link lookup is a 502, never an
            # Orion-only delete that would orphan the rest.
            try:
                if dataloggers.removal_needs_installer(g.tenant, entity_id):
                    dataloggers.require_installer(_get_user_roles())
                dataloggers.delete_device(g.tenant, entity_id)
                import link_confirm
                link_confirm.device_removed(g.tenant, entity_id, str(g.get('user_id') or g.farmer_id))
            except dataloggers.ApiError as e:
                return jsonify(e.body()), e.status
            log_entity_operation('delete', entity_id, entity_type, g.tenant, g.farmer_id)
            return jsonify({'message': 'Entity deleted successfully',
                            'entity_id': entity_id, 'tenant': g.tenant})
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
        headers = {}
        headers = inject_fiware_headers(headers, g.tenant)

        response = requests.delete(orion_url, headers=headers)
        if response.status_code in [200, 204]:
            # Log the operation
            log_entity_operation('delete', entity_id, entity_type, g.tenant, g.farmer_id)

            return jsonify({
                'message': 'Entity deleted successfully',
                'entity_id': entity_id,
                'tenant': g.tenant
            })
        elif response.status_code == 404:
            return jsonify({'error': 'Entity not found'}), 404
        else:
            return jsonify({'error': 'Failed to delete entity from Orion'}), 500

    except Exception as e:
        logger.error(f"Error deleting instance: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 2044-2101 from entity_management_api.py ===
def _resolve_urn_to_timeseries_entity_id(tenant_id: str, entity_id: str) -> tuple:
    """
    Resolve an NGSI-LD URN to (timeseries_entity_id, source).
    Returns (id, source) for success, (None, 'not_found') for 404, (None, 'no_location') for 204.
    source: 'municipality' | 'station' | 'passthrough' | 'not_found' | 'no_location'
    """
    if not entity_id or not isinstance(entity_id, str):
        return (None, 'not_found')
    entity_id = entity_id.strip()
    # Passthrough: not a URN (no urn: prefix)
    if not entity_id.lower().startswith('urn:'):
        return (entity_id, 'passthrough')

    headers = {'Accept': 'application/ld+json'}
    headers = inject_fiware_headers(headers, tenant_id)

    # Fetch entity from Orion
    orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
    try:
        resp = requests.get(orion_url, headers=headers, timeout=10)
    except Exception as e:
        logger.warning(f"Orion request failed for {entity_id}: {e}")
        return (None, 'not_found')
    if resp.status_code == 404:
        return (None, 'not_found')
    if resp.status_code != 200:
        logger.warning(f"Orion returned {resp.status_code} for {entity_id}")
        return (None, 'not_found')

    entity = resp.json()
    etype = (entity.get('type') or '').strip()

    # WeatherObserved: resolve locatedAt -> parcel -> municipality_code
    # (Also checks old "refParcel" key for backward compatibility)
    if etype == 'WeatherObserved':
        ref_parcel = entity.get('locatedAt') or entity.get('refParcel')
        if not ref_parcel:
            return (None, 'no_location')
        parcel_urn = ref_parcel.get('object') if isinstance(ref_parcel, dict) else ref_parcel
        if not parcel_urn:
            return (None, 'no_location')
        parcel_urn = str(parcel_urn).strip()
        if not is_stored_entity_id(parcel_urn):
            return (None, 'no_location')
        parcel_resp = requests.get(
            f"{ORION_URL}/ngsi-ld/v1/entities/{parcel_urn}",
            headers=headers,
            timeout=10,
        )
        if parcel_resp.status_code != 200:
            return (None, 'no_location')
        parcel_entity = parcel_resp.json()
        res = _parcel_urn_to_municipality_code(tenant_id, parcel_urn, parcel_entity)
        return (None, 'no_location') if res is None else res

    # AgriParcel / Parcel / parcel-like: resolve municipality from the Orion entity
    if etype in PARCEL_ENTITY_TYPES or 'parcel' in etype.lower():
        res = _parcel_urn_to_municipality_code(tenant_id, entity_id, entity)
        return (None, 'no_location') if res is None else res

    return (None, 'no_location')


# === Lines 2104-2201 from entity_management_api.py ===
def _municipality_name_from_entity(parcel_entity: Optional[dict]) -> Optional[str]:
    """Extract the municipality name from an Orion AgriParcel entity.

    Prefers a ``municipality`` Property; falls back to ``address.addressLocality``
    / ``addressRegion``. Tolerates both expanded ({"value": ...}) and plain shapes.
    """
    if not isinstance(parcel_entity, dict):
        return None
    muni = parcel_entity.get('municipality')
    if isinstance(muni, dict):
        muni = muni.get('value')
    if isinstance(muni, str) and muni.strip():
        return muni.strip()
    addr = parcel_entity.get('address')
    if isinstance(addr, dict) and 'value' in addr:
        addr = addr['value']
    if isinstance(addr, dict):
        loc = addr.get('addressLocality') or addr.get('addressRegion') or ''
        if isinstance(loc, str) and loc.strip():
            return loc.strip()
    return None


def _ine_code_for_municipality(tenant_id: str, municipality: str) -> Optional[str]:
    """Look up ``catalog_municipalities.ine_code`` by municipality name (case/space-insensitive)."""
    with get_db_connection_with_tenant(tenant_id) as conn:
        if not conn:
            return None
        try:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("""
                SELECT ine_code FROM catalog_municipalities
                WHERE LOWER(TRIM(name)) = LOWER(TRIM(%s))
                LIMIT 1
            """, (municipality,))
            row = cur.fetchone()
            cur.close()
            if row and row.get('ine_code'):
                return row['ine_code']
        except Exception as e:
            logger.debug(f"Catalog lookup for municipality name failed: {e}")
    return None


def _parcel_urn_to_municipality_code(tenant_id: str, parcel_urn: str, parcel_entity: Optional[dict] = None) -> Optional[tuple]:
    """Resolve a parcel URN to ``(municipality INE code, 'municipality')``.

    Single source of truth = Orion. Reads the parcel's ``municipality`` (or address
    locality) straight from the AgriParcel entity and maps it to
    ``catalog_municipalities.ine_code``. The ``cadastral_parcels`` read-model is retired.
    """
    # If the caller did not pass the entity, fetch it from Orion (inject_fiware_headers
    # adds the platform @context Link — guards the false-zero trap).
    if parcel_entity is None and isinstance(parcel_urn, str) and parcel_urn.lower().startswith('urn:'):
        try:
            headers = inject_fiware_headers({'Accept': 'application/ld+json'}, tenant_id)
            resp = requests.get(f"{ORION_URL}/ngsi-ld/v1/entities/{parcel_urn}", headers=headers, timeout=10)
            if resp.status_code == 200:
                parcel_entity = resp.json()
        except Exception as e:
            logger.debug(f"Orion fetch for parcel {parcel_urn} failed: {e}")

    municipality = _municipality_name_from_entity(parcel_entity)
    if not municipality:
        return None
    ine_code = _ine_code_for_municipality(tenant_id, municipality)
    return (ine_code, 'municipality') if ine_code else None


# === Lines 2204-2228 from entity_management_api.py ===
@entities_bp.route('/api/entities/<path:entity_id>/timeseries-location', methods=['GET'])
@require_auth(require_hmac=False)
def get_entity_timeseries_location(entity_id):
    """
    [Deprecated] Resolve an NGSI-LD entity URN to the timeseries key for weather_observations.
    Prefer timeseries-reader GET /api/timeseries/v2/entities/<urn>/data (unified read path).
    Returns 200 + { timeseries_entity_id, source }, 204 when entity has no location, or 404 when not found.
    """
    if not entity_id or not entity_id.strip():
        return jsonify({'error': 'entity_id is required'}), 400

    tenant_id = g.tenant
    timeseries_entity_id, source = _resolve_urn_to_timeseries_entity_id(tenant_id, entity_id.strip())

    if timeseries_entity_id is None:
        if source == 'not_found':
            return jsonify({'error': 'Entity not found'}), 404
        return '', 204

    resp = jsonify({
        'timeseries_entity_id': timeseries_entity_id,
        'source': source,
    })
    resp.headers['Deprecation'] = 'true'
    return resp, 200


# Orion-LD caps `limit` at 1000; its default page is 20
_ORION_PAGE_SIZE = 1000
_PARENT_MAX_PAGES = 50


# === Lines 2251-2320 from entity_management_api.py ===
@entities_bp.route('/api/entities/parents', methods=['GET'])
@require_auth
def get_parent_entities():
    """
    Get entities that can be used as parents for hierarchical relationships

    Returns entities that have Polygon/MultiPolygon geometry and can contain
    child entities (subdivisions, zones, etc.)
    """
    try:
        entity_type = request.args.get('type')  # Optional filter by type

        # Types that can be parents (have area/geometry)
        parent_types = [
            'AgriParcel', 'Parcel', 'Vineyard', 'OliveGrove',
            'AgriBuilding', 'LivestockFarm'
        ]

        if entity_type:
            parent_types = [entity_type] if entity_type in parent_types else []

        all_parents = []
        tenant = g.tenant

        for parent_type in parent_types:
            try:
                # Query Orion-LD for entities of this type, page by page
                # (Orion's default page is 20 entities)
                orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"

                headers = {
                    'Accept': 'application/ld+json'
                }
                headers = inject_fiware_headers(headers, tenant)

                entities = []
                offset = 0
                for _page in range(_PARENT_MAX_PAGES):
                    params = {'type': parent_type, 'limit': _ORION_PAGE_SIZE, 'offset': offset}
                    response = requests.get(orion_url, params=params, headers=headers, timeout=10)
                    if response.status_code != 200:
                        break
                    page = response.json()
                    if not isinstance(page, list):
                        page = [page]
                    entities.extend(page)
                    if len(page) < _ORION_PAGE_SIZE:
                        break
                    offset += _ORION_PAGE_SIZE
                else:
                    logger.warning(
                        f"Parent listing for {parent_type} truncated at {_PARENT_MAX_PAGES} pages"
                    )

                if entities:
                    # Filter entities that have Polygon/MultiPolygon geometry
                    for entity in entities:
                        location = entity.get('location', {})
                        if isinstance(location, dict):
                            value = location.get('value', {})
                            if isinstance(value, dict):
                                geom_type = value.get('type', '')
                                # Only include entities with area (Polygon/MultiPolygon)
                                if geom_type in ['Polygon', 'MultiPolygon']:
                                    all_parents.append({
                                        'id': entity.get('id'),
                                        'type': entity.get('type'),
                                        'name': entity.get('name', {}).get('value', 'Unnamed'),
                                        'geometry': value  # Full GeoJSON geometry
                                    })
            except Exception as e:
                logger.warning(f"Error fetching {parent_type} entities: {e}")
                continue

        return jsonify({
            'entities': all_parents,
            'count': len(all_parents),
            'tenant': tenant
        }), 200

    except Exception as e:
        logger.error(f"Error getting parent entities: {e}")
        return jsonify({'error': 'Internal server error'}), 500


# === Lines 2329-2354 from entity_management_api.py ===
_ROS_INDEX_RE = re.compile(r'/robot_(\d+)$')
_ROBOT_PAGE = 1000


def _get_next_robot_index(tenant_id: str) -> int:
    """One above the highest robot_NNN namespace in use, so no live robot shares it.

    A count would collide once a robot is deleted. Raises RuntimeError when Orion-LD does
    not answer: a guessed index could hand two robots the same ROS namespace.
    """
    queries = [{'type': t} for t in sorted(ROBOT_ENTITY_TYPES)]
    queries.append({'type': ROBOT_MACHINE_TYPE, 'q': f'category=="{ROBOT_MACHINE_CATEGORY}"'})
    headers = inject_fiware_headers({'Accept': 'application/json'}, tenant_id)
    highest = 0
    for query in queries:
        offset = 0
        while True:
            params = dict(query, attrs='rosNamespace', limit=_ROBOT_PAGE, offset=offset)
            resp = requests.get(f"{ORION_URL}/ngsi-ld/v1/entities", params=params,
                                headers=headers, timeout=5)
            if resp.status_code != 200:
                raise RuntimeError(f"Orion-LD answered {resp.status_code} listing robots")
            items = resp.json()
            for item in items:
                namespace = item.get('rosNamespace')
                if isinstance(namespace, dict):
                    namespace = namespace.get('value')
                match = _ROS_INDEX_RE.search(namespace) if isinstance(namespace, str) else None
                if match:
                    highest = max(highest, int(match.group(1)))
            if len(items) < _ROBOT_PAGE:
                break
            offset += _ROBOT_PAGE
    return highest + 1


# === Lines 2357-2432 from entity_management_api.py ===
@entities_bp.route('/api/robots/provision', methods=['POST'])
@require_auth
def provision_robot():
    """
    Provision a new robot: creates NGSI-LD entity with UUID and ROS namespace.
    Network access (Headscale SDN) is provisioned separately via nkz-module-vpn
    using a hardware Claim Code printed on the device chassis.
    """
    try:
        data = request.get_json()
        if not data:
            return jsonify({'error': 'No data provided'}), 400

        tenant_id = g.tenant

        # 1. Generate persistent UUID
        robot_uuid = str(uuid.uuid4())

        # 2. Generate ROS_NAMESPACE
        try:
            robot_index = _get_next_robot_index(tenant_id)
        except (requests.RequestException, RuntimeError, ValueError) as e:
            logger.error("Cannot allocate a ROS namespace for tenant %s: %s", tenant_id, e)
            return jsonify({'error': 'Robot registry unavailable, try again later'}), 503
        ros_namespace = f"/{tenant_id}/robot_{robot_index:03d}"

        # 3. Build robot entity for Orion-LD
        robot_name = data.get('name', 'Robot')
        robot_location = data.get('location', {})

        robot_entity = {
            'id': f"urn:ngsi-ld:AgriculturalRobot:{tenant_id}:{robot_uuid}",
            'type': 'AgriculturalRobot',
            'name': {'type': 'Property', 'value': robot_name},
            'status': {'type': 'Property', 'value': 'offline'},
            'robotUUID': {'type': 'Property', 'value': robot_uuid},
            'rosNamespace': {'type': 'Property', 'value': ros_namespace},
            '@context': [CONTEXT_URL]
        }

        if robot_location:
            robot_entity['location'] = robot_location

        for field in ('robotType', 'model', 'manufacturer', 'serialNumber', 'icon'):
            if data.get(field):
                robot_entity[field] = {'type': 'Property', 'value': data[field]}

        if data.get('ref3DModel'):
            robot_entity['ref3DModel'] = {'type': 'Property', 'value': data['ref3DModel']}
            for sub in ('modelScale', 'modelRotation'):
                if data.get(sub):
                    robot_entity[sub] = {'type': 'Property', 'value': data[sub]}

        # 4. Create in Orion-LD
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        headers = inject_fiware_headers({}, tenant_id, body=robot_entity)
        response = requests.post(orion_url, json=robot_entity, headers=headers, timeout=10)

        if response.status_code not in [201, 409]:
            logger.error(f"Failed to create robot in Orion: {response.status_code} - {response.text}")
            return jsonify({'error': 'Failed to create robot in Orion-LD', 'details': response.text}), 500

        # 5. Log operation
        log_entity_operation('create', robot_entity['id'], 'AgriculturalRobot', tenant_id, g.farmer_id, {
            'robot_uuid': robot_uuid,
            'ros_namespace': ros_namespace
        })

        return jsonify({
            'robot': robot_entity,
            'credentials': {
                'robot_uuid': robot_uuid,
                'ros_namespace': ros_namespace,
            },
            'info': 'Network access (Headscale SDN) is provisioned via the Device Management module using the Claim Code on the device chassis.'
        }), 201

    except Exception as e:
        logger.error(f"Error provisioning robot: {e}")
        return internal_error(e, 'entities_endpoint')


# =============================================================================
# AgriParcel CRUD — Single Source of Truth (entity-manager is the ONLY writer)
# =============================================================================

_UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def _parcel_urn(uuid_str: str) -> str:
    return f"urn:ngsi-ld:AgriParcel:{uuid_str}"


def _validate_geometry(geometry: dict) -> Optional[str]:
    """Return error message if geometry is invalid, None if valid."""
    gtype = geometry.get("type")
    if gtype not in ("Polygon", "MultiPolygon"):
        return f"Invalid geometry type: {gtype}. Must be Polygon or MultiPolygon."
    coords = geometry.get("coordinates")
    if not coords or not isinstance(coords, list):
        return "Missing or invalid coordinates."
    if gtype == "Polygon":
        ring = coords[0] if coords else []
        if len(ring) < 4:
            return "Polygon must have at least 4 points (closed ring)."
    return None


def _is_cadastral_reference(value) -> bool:
    """Absent, or a text that can be compared as it is."""
    if not isinstance(value, str):
        return False
    return not value or (len(value) <= 256 and valid_identifier(value))


def _resolve_parent_parcel(tenant: str, raw) -> tuple:
    """(parent URN, None) for an existing parcel of the tenant, else (None, (message, status)).

    A child is never created unlinked: an unknown parent is refused and an unreadable
    broker aborts the create.
    """
    raw = raw.strip() if isinstance(raw, str) else ""
    parent_id = _parcel_urn(raw) if _UUID_RE.match(raw) else raw
    if not parent_id.startswith("urn:ngsi-ld:AgriParcel:") or not valid_identifier(parent_id):
        return None, ("parentId must be an AgriParcel id", 422)
    try:
        resp = requests.get(
            f"{ORION_URL}/ngsi-ld/v1/entities/{parent_id}",
            params={"options": "keyValues"},
            headers=inject_fiware_headers({"Accept": "application/json"}, tenant),
            timeout=10,
        )
    except requests.RequestException as e:
        logger.error("Parent parcel lookup failed: tenant=%s parent=%s: %s", tenant, parent_id, e)
        return None, ("Parent parcel could not be checked", 502)
    if resp.status_code == 404:
        return None, ("Parent parcel not found", 422)
    if resp.status_code != 200:
        logger.error("Parent parcel lookup failed: tenant=%s parent=%s status=%s",
                     tenant, parent_id, resp.status_code)
        return None, ("Parent parcel could not be checked", 502)
    try:
        parent_type = resp.json().get("type")
    except (ValueError, AttributeError):
        parent_type = None
    if parent_type != "AgriParcel":
        return None, ("parentId must be an AgriParcel id", 422)
    return parent_id, None


@entities_bp.route('/entities/parcels', methods=['POST'])
@require_auth
def create_parcel():
    """Create an AgriParcel. Entity-manager is the single writer.

    Body (JSON):
        - geometry: GeoJSON Polygon/MultiPolygon (required)
        - name: str (optional)
        - category: 'cadastral' | 'managementZone' (default 'cadastral')
        - cadastralReference: str (optional — enables idempotent dedup)
        - municipality, province, cropType, area, notes, generationMethod
    """
    tenant = g.tenant
    data = request.json or {}
    geometry = data.get("geometry")

    if not geometry:
        return jsonify({"error": "geometry is required"}), 400

    err = _validate_geometry(geometry)
    if err:
        return jsonify({"error": err}), 422

    # A subparcel (irrigation sector, management zone) links to the parcel that contains it.
    parent_id = None
    if data.get("parentId") is not None:
        parent_id, problem = _resolve_parent_parcel(tenant, data.get("parentId"))
        if problem:
            return jsonify({"error": problem[0]}), problem[1]

    # Dedup by cadastralReference. A subparcel shares its parent's reference, so it is
    # never deduplicated, and a reference only matches a parcel that is not a subparcel.
    cadastral_ref = data.get("cadastralReference") or ""
    if isinstance(cadastral_ref, str):
        cadastral_ref = cadastral_ref.strip()
    if not _is_cadastral_reference(cadastral_ref):
        return jsonify({"error": "Invalid cadastralReference"}), 422
    if cadastral_ref and not parent_id:
        headers = inject_fiware_headers({}, tenant)
        q = f'cadastralReference=="{cadastral_ref}"'
        existing = requests.get(
            f"{ORION_URL}/ngsi-ld/v1/entities",
            params={"type": "AgriParcel", "q": q, "limit": 100, "options": "keyValues"},
            headers=headers, timeout=10,
        )
        if existing.status_code == 200:
            existing_list = existing.json()
            if isinstance(existing_list, list):
                match = next((e for e in existing_list
                              if isinstance(e, dict) and not _parent_parcel_id(e)), None)
                if match:
                    # Idempotent — update instead
                    return update_parcel(match["id"].split(":")[-1])

    # Generate UUID-based ID
    parcel_uuid = str(uuid.uuid4())
    entity_id = _parcel_urn(parcel_uuid)

    # Build NGSI-LD entity
    entity = {
        "id": entity_id,
        "type": "AgriParcel",
        "@context": [
            CONTEXT_URL,
            "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.6.jsonld",
        ],
        "location": {"type": "GeoProperty", "value": geometry},
        "category": {"type": "Property", "value": data.get("category", "cadastral")},
        "dateCreated": {"type": "Property", "value": datetime.utcnow().isoformat() + "Z"},
    }

    for field in ["name", "municipality", "province", "cropType", "notes", "generationMethod"]:
        val = data.get(field)
        if val:
            entity[field] = {"type": "Property", "value": val}

    if cadastral_ref:
        entity["cadastralReference"] = {"type": "Property", "value": cadastral_ref}

    if parent_id:
        entity["hasAgriParcel"] = {"type": "Relationship", "object": parent_id}

    # A client-provided area (official cadastral surface) is kept as given;
    # otherwise it is computed from the geometry.
    area = data.get("area")
    if area is None and geometry:
        area = geometry_area_ha(geometry)
    if area:
        entity["area"] = {"type": "Property", "value": area}

    # Write to Orion (@context in body → ld+json, no Link header)
    headers = inject_fiware_headers({}, tenant, has_context_in_body=True)
    resp = requests.post(
        f"{ORION_URL}/ngsi-ld/v1/entities",
        json=entity, headers=headers, timeout=10,
    )
    if resp.status_code not in (200, 201):
        logger.error(f"Orion create AgriParcel failed: {resp.status_code} {resp.text}")
        return jsonify({"error": "Failed to create parcel", "details": resp.text[:200]}), 500

    logger.info(f"Created AgriParcel {entity_id} for tenant {tenant}")
    return jsonify({"id": entity_id, "uuid": parcel_uuid}), 201


_NGSI_LD_NULL = "urn:ngsi-ld:null"
_RESERVED_ATTRIBUTES = {"id", "type", "@context"}


def _is_attribute_name(value) -> bool:
    return valid_name(value) and not {".", ".."} & set(value.split("/"))


def _parcel_attribute_errors(attributes: dict, remove: list) -> Optional[tuple]:
    """Return (message, status) when an attribute fragment or remove list is unusable."""
    if not isinstance(attributes, dict):
        return "attributes must be an object of NGSI-LD attributes", 400
    if not isinstance(remove, list) or not all(_is_attribute_name(n) for n in remove):
        return "remove must be a list of attribute names", 400
    reserved = _RESERVED_ATTRIBUTES & (set(attributes) | set(remove))
    if reserved:
        return f"Reserved names cannot be written: {sorted(reserved)}", 400
    both = set(attributes) & set(remove)
    if both:
        return f"Attributes both written and removed: {sorted(both)}", 400
    for name, attr in attributes.items():
        if not isinstance(attr, dict) or not attr.get("type"):
            return f"Attribute '{name}' must be an NGSI-LD attribute with a type", 400
        # The broker mishandles the null token; removal goes through the remove list.
        if attr == _NGSI_LD_NULL or _NGSI_LD_NULL in (attr.get("value"), attr.get("object")):
            return f"Attribute '{name}' carries the null token; use remove instead", 400
    if "location" in remove:
        return "A parcel keeps its geometry; location cannot be removed", 422
    if "location" in attributes:
        location = attributes["location"]
        geometry = location.get("value")
        if location.get("type") != "GeoProperty" or not isinstance(geometry, dict):
            return "location must be a GeoProperty", 422
        err = _validate_geometry(geometry)
        if err:
            return err, 422
    return None


@entities_bp.route('/entities/parcels/<parcel_id>', methods=['PATCH'])
@require_auth
def update_parcel(parcel_id: str):
    """Update an AgriParcel's attributes.

    The body may carry the flat fields below, NGSI-LD ``attributes`` to create or
    overwrite, and a ``remove`` list of attribute names to delete. Writes go as one
    merge-patch (PATCH /attrs only updates attributes the parcel already has), then a
    DELETE per removed attribute.
    """
    tenant = g.tenant
    data = request.json or {}

    # Resolve full URN if short UUID given
    if _UUID_RE.match(parcel_id):
        entity_id = _parcel_urn(parcel_id)
    else:
        entity_id = parcel_id

    # Build attribute fragment
    attrs = {}
    for field in ["name", "municipality", "province", "cropType", "category",
                  "cadastralReference", "area", "notes", "generationMethod"]:
        val = data.get(field)
        if val is not None:
            attrs[field] = {"type": "Property", "value": val}

    if data.get("geometry"):
        err = _validate_geometry(data["geometry"])
        if err:
            return jsonify({"error": err}), 422
        attrs["location"] = {"type": "GeoProperty", "value": data["geometry"]}

    attributes = data.get("attributes", {})
    remove = data.get("remove", [])
    problem = _parcel_attribute_errors(attributes, remove)
    if problem:
        return jsonify({"error": problem[0]}), problem[1]
    attrs.update(attributes)

    # New geometry without an explicit area (flat field or attribute): recompute it.
    # An explicit area is kept as given.
    if "location" in attrs and "area" not in attrs and "area" not in remove:
        new_geometry = attrs["location"].get("value")
        if isinstance(new_geometry, dict):
            attrs["area"] = {"type": "Property", "value": geometry_area_ha(new_geometry)}

    if not attrs and not remove:
        return jsonify({"error": "No attributes to update"}), 400

    entity_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
    if attrs:
        headers = inject_fiware_headers(
            {"Content-Type": "application/json"}, tenant
        )
        resp = requests.patch(entity_url, json=attrs, headers=headers, timeout=10)
        if resp.status_code == 404:
            return jsonify({"error": "Parcel not found"}), 404
        if resp.status_code == 400:
            return jsonify({"error": "Rejected by the context broker", "details": resp.text[:200]}), 400
        if resp.status_code >= 400:
            return jsonify({"error": "Failed to update parcel", "details": resp.text[:200]}), 500

    for name in remove:
        resp = requests.delete(
            f"{entity_url}/attrs/{quote(name, safe='')}", headers=inject_fiware_headers({}, tenant), timeout=10,
        )
        # 404: the attribute is already gone, which is what was asked
        if resp.status_code >= 400 and resp.status_code != 404:
            logger.error(
                "Orion delete of parcel attribute failed: tenant=%s parcel=%s attribute=%s status=%s",
                tenant, entity_id, name, resp.status_code,
            )
            return jsonify({"error": f"Failed to remove '{name}'", "details": resp.text[:200]}), 500

    return jsonify({"id": entity_id, "updated": sorted(attrs), "removed": remove}), 200


@entities_bp.route('/entities/parcels/<parcel_id>', methods=['DELETE'])
@require_auth
def delete_parcel(parcel_id: str):
    """Delete an AgriParcel and cascade to its child zones."""
    tenant = g.tenant

    if _UUID_RE.match(parcel_id):
        entity_id = _parcel_urn(parcel_id)
    else:
        entity_id = parcel_id

    headers = inject_fiware_headers({}, tenant)

    # Delete child zones first (hasAgriParcel → this parcel)
    q = f'hasAgriParcel=="{entity_id}"'
    zones_resp = requests.get(
        f"{ORION_URL}/ngsi-ld/v1/entities",
        params={"type": "AgriParcel", "q": q, "limit": 100, "options": "keyValues"},
        headers=headers, timeout=10,
    )
    if zones_resp.status_code == 200:
        zones = zones_resp.json()
        if isinstance(zones, list):
            for zone in zones:
                zone_id = zone.get("id")
                if is_stored_entity_id(zone_id):
                    requests.delete(
                        f"{ORION_URL}/ngsi-ld/v1/entities/{zone_id}",
                        headers=headers, timeout=10,
                    )

    # Delete the parcel
    resp = requests.delete(
        f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}",
        headers=headers, timeout=10,
    )
    if resp.status_code == 404:
        return jsonify({"error": "Parcel not found"}), 404
    if resp.status_code >= 400 and resp.status_code != 404:
        return jsonify({"error": "Failed to delete parcel", "details": resp.text[:200]}), 500

    logger.info(f"Deleted AgriParcel {entity_id} for tenant {tenant}")
    return jsonify({"id": entity_id}), 200


# ── Individual plants (AgriPlant) ──────────────────────────────────────────────
# One writer for trees and vines placed in the entity wizard, imported from a file
# or tapped in the mobile app. Validation and ids live in plant_batch (pure).

_PLANTS_PAGE = 1000
_PARCEL_ID_RE = re.compile(r"^[A-Za-z0-9:._-]{1,200}$")


def _orion_get_entity(urn: str, tenant: str):
    headers = inject_fiware_headers({'Accept': 'application/ld+json'}, tenant)
    resp = requests.get(f"{ORION_URL}/ngsi-ld/v1/entities/{urn}", headers=headers, timeout=10)
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise RuntimeError(f"Orion {resp.status_code} reading {urn}")
    return resp.json()


def _existing_plants(parcel_urn: str, tenant: str) -> dict:
    headers = inject_fiware_headers({'Accept': 'application/ld+json'}, tenant)
    out: dict = {}
    offset = 0
    while True:
        resp = requests.get(f"{ORION_URL}/ngsi-ld/v1/entities", headers=headers, timeout=15, params={
            "type": "AgriPlant", "q": f'hasAgriParcel=="{parcel_urn}"',
            "limit": _PLANTS_PAGE, "offset": offset})
        if resp.status_code != 200:
            raise RuntimeError(f"Orion {resp.status_code} listing plants of {parcel_urn}")
        batch = resp.json() or []
        for e in batch:
            code = e.get("plantCode")
            code = code.get("value") if isinstance(code, dict) else code
            if code:
                out[str(code)] = e
        if len(batch) < _PLANTS_PAGE:
            return out
        offset += _PLANTS_PAGE


def _plants_input(tenant: str):
    """Parsed request (parcel_urn, items, file_rejected, code_prefix) or a Flask error."""
    from plant_batch import MAX_PLANTS, FileError, items_from_file, valid_prefix

    data = request.json or {}
    parcel_id = data.get("parcel_id")
    plants, file_ = data.get("plants"), data.get("file")
    prefix = data.get("code_prefix") or ""
    if not isinstance(parcel_id, str) or not _PARCEL_ID_RE.fullmatch(parcel_id):
        return None, (jsonify({"error": "parcel_id is required and must be a parcel id"}), 400)
    if not valid_prefix(prefix):
        return None, (jsonify({"error": "code_prefix: up to 16 letters, digits, . _ -"}), 400)
    if (plants is None) == (file_ is None):
        return None, (jsonify({"error": "send either plants or file"}), 400)
    parcel_urn = parcel_id if parcel_id.startswith("urn:") else f"urn:ngsi-ld:AgriParcel:{parcel_id}"
    file_rejected: list = []
    if file_ is not None:
        if not isinstance(file_, dict):
            return None, (jsonify({"error": "file must be {format, content}"}), 400)
        try:
            plants, file_rejected = items_from_file(str(file_.get("format", "")).lower(),
                                                    str(file_.get("content", "")))
        except FileError as exc:
            return None, (jsonify({"error": str(exc)}), 400)
    if not isinstance(plants, list) or not all(isinstance(p, dict) for p in plants):
        return None, (jsonify({"error": "plants must be a list of objects"}), 400)
    if len(plants) > MAX_PLANTS:
        return None, (jsonify({"error": f"at most {MAX_PLANTS} plants per request"}), 400)
    return (parcel_urn, plants, file_rejected, prefix), None


def _plants_context(parcel_urn: str, tenant: str):
    """(parcel, crop, existing) from the broker, or a Flask error."""
    from plant_batch import crop_ref
    try:
        parcel = _orion_get_entity(parcel_urn, tenant)
        if parcel is None or parcel.get("type", "").rsplit("/", 1)[-1] != "AgriParcel":
            return None, (jsonify({"error": "parcel not found"}), 404)
        ref = crop_ref(parcel)
        crop = _orion_get_entity(ref, tenant) if ref else None
        existing = _existing_plants(parcel_urn, tenant)
    except (RuntimeError, requests.RequestException) as exc:
        logger.error("plants: broker read failed tenant=%s parcel=%s: %s", tenant, parcel_urn, exc)
        return None, (jsonify({"error": "broker unavailable"}), 502)
    return (parcel, crop, existing), None


def _prepare(tenant, parcel_urn, items, file_rejected, prefix, ctx):
    from plant_batch import ParcelGeometryError, prepare_plants
    parcel, crop, existing = ctx
    try:
        result = prepare_plants(tenant, parcel, items, existing, crop, code_prefix=prefix)
    except ParcelGeometryError:
        return None, (jsonify({"error": "the parcel has no polygon to place plants in"}), 422)
    result["rejected"] = file_rejected + result["rejected"]
    return result, None


def _public(accepted: dict) -> dict:
    return {k: v for k, v in accepted.items() if k not in ("entity", "auto")}


def _orion_batch(op: str, entities_out: list, tenant: str) -> dict:
    """POST entityOperations/{create|upsert} in chunks; returns {id: error} of the failed ones."""
    failed: dict = {}
    params = {"options": "update"} if op == "upsert" else None
    for i in range(0, len(entities_out), 100):
        chunk = entities_out[i:i + 100]
        headers = inject_fiware_headers({'Content-Type': 'application/ld+json'}, tenant, body=chunk)
        resp = requests.post(f"{ORION_URL}/ngsi-ld/v1/entityOperations/{op}",
                             json=chunk, params=params, headers=headers, timeout=30)
        if resp.status_code == 207:
            for err in (resp.json() or {}).get("errors", []):
                failed[err.get("entityId") or err.get("id")] = err.get("error")
        elif resp.status_code not in (200, 201, 204):
            raise RuntimeError(f"Orion {op} {resp.status_code}: {resp.text[:200]}")
    return failed


def _with_context(accepted: list) -> list:
    out = []
    for a in accepted:
        e = dict(a["entity"])
        e["@context"] = CONTEXT_URL
        out.append(e)
    return out


def _already_exists(err) -> bool:
    kind = (err or {}).get("type", "") if isinstance(err, dict) else str(err)
    return "AlreadyExists" in str(kind)


@entities_bp.route('/entities/plants/preview', methods=['POST'])
@require_auth
def preview_plants():
    """What /entities/plants would write: accepted (create|update), rejected, warnings."""
    tenant = g.tenant
    parsed, err = _plants_input(tenant)
    if err:
        return err
    parcel_urn, items, file_rejected, prefix = parsed
    ctx, err = _plants_context(parcel_urn, tenant)
    if err:
        return err
    result, err = _prepare(tenant, parcel_urn, items, file_rejected, prefix, ctx)
    if err:
        return err
    return jsonify({"accepted": [_public(a) for a in result["accepted"]],
                    "rejected": result["rejected"], "warnings": result["warnings"]}), 200


@entities_bp.route('/entities/plants', methods=['POST'])
@require_auth
def create_plants():
    """Create or update AgriPlant entities of one parcel (one or many, or a file).

    Explicit codes are upserted (re-sending a code updates that plant). Codes assigned
    here are CREATED, so a code another writer took meanwhile fails instead of moving that
    plant; those are recomputed against a fresh read and created once more.
    """
    tenant = g.tenant
    parsed, err = _plants_input(tenant)
    if err:
        return err
    parcel_urn, items, file_rejected, prefix = parsed
    ctx, err = _plants_context(parcel_urn, tenant)
    if err:
        return err
    result, err = _prepare(tenant, parcel_urn, items, file_rejected, prefix, ctx)
    if err:
        return err
    accepted = result["accepted"]
    if not accepted:
        return jsonify({"error": "no valid plant", "rejected": result["rejected"],
                        "warnings": result["warnings"]}), 400

    explicit = [a for a in accepted if not a["auto"]]
    auto = [a for a in accepted if a["auto"]]
    rejected = list(result["rejected"])
    written: list = []
    try:
        failed = _orion_batch("upsert", _with_context(explicit), tenant) if explicit else {}
        written += [a for a in explicit if a["id"] not in failed]
        rejected += [{"index": a["index"], "plantCode": a["plantCode"], "reason": "broker_error"}
                     for a in explicit if a["id"] in failed]
        if auto:
            failed_auto = _orion_batch("create", _with_context(auto), tenant)
            written += [a for a in auto if a["id"] not in failed_auto]
            clashes = [a for a in auto if _already_exists(failed_auto.get(a["id"])) and a["id"] in failed_auto]
            others = [a for a in auto if a["id"] in failed_auto and a not in clashes]
            rejected += [{"index": a["index"], "reason": "broker_error"} for a in others]
            if clashes:
                # codes taken meanwhile by another writer: recompute once against a fresh read
                retry_items = [items[a["index"]] for a in clashes]
                ctx2, err = _plants_context(parcel_urn, tenant)
                if err:
                    return err
                result2, err = _prepare(tenant, parcel_urn, retry_items, [], prefix, ctx2)
                if err:
                    return err
                retry_ok = [a for a in result2["accepted"] if a["auto"]]
                failed2 = _orion_batch("create", _with_context(retry_ok), tenant) if retry_ok else {}
                for a in retry_ok:
                    a["index"] = clashes[a["index"]]["index"]
                written += [a for a in retry_ok if a["id"] not in failed2]
                rejected += [{"index": a["index"], "reason": "code_conflict"} for a in retry_ok if a["id"] in failed2]
                rejected += [{**r, "index": clashes[r["index"]]["index"]} for r in result2["rejected"]]
    except (RuntimeError, requests.RequestException) as exc:
        logger.error("plants: write failed tenant=%s parcel=%s: %s", tenant, parcel_urn, exc)
        return jsonify({"error": "plants could not be stored"}), 502

    written.sort(key=lambda a: a["index"])
    out = []
    for a in written:
        w = _public(a)
        w.pop("index", None)
        w.pop("action", None)
        out.append(w)
    if len(rejected) > len(result["rejected"]):
        logger.error("plants: %d not stored tenant=%s parcel=%s", len(rejected) - len(result["rejected"]),
                     tenant, parcel_urn)
    logger.info("plants written tenant=%s parcel=%s count=%d", tenant, parcel_urn, len(out))
    return jsonify({"written": out, "rejected": rejected, "warnings": result["warnings"]}), 200
