import {
  MapPin, Gauge, Bot, Building2, Droplets, Trees, Zap,
  Leaf, Activity, Sun, Tractor, Sprout,
} from 'lucide-react';
import type { MacroCategory } from './types';

// ─── Per-type metadata ────────────────────────────────────────────────────────

export interface EntityTypeInfo {
  keywords: string[];
  macroCategory: MacroCategory;
  icon: React.ComponentType<{ className?: string }>;
  description: string;
  color: string;
}

export const ENTITY_TYPE_METADATA: Record<string, EntityTypeInfo> = {
  // ── Assets ──────────────────────────────────────────────────────────────────
  AgriParcel:               { keywords: ['parcela', 'terreno', 'finca', 'campo', 'parcel', 'field'],  macroCategory: 'assets',  icon: MapPin,     description: 'Parcela agrícola',            color: 'green'  },
  Vineyard:                 { keywords: ['viñedo', 'viña', 'uva', 'vineyard', 'grape'],               macroCategory: 'assets',  icon: Leaf,       description: 'Viñedo',                      color: 'purple' },
  OliveGrove:               { keywords: ['olivar', 'olivo', 'aceite', 'olive'],                       macroCategory: 'assets',  icon: Trees,      description: 'Olivar',                      color: 'green'  },
  AgriPlant:                { keywords: ['planta', 'árbol', 'olivo', 'cepa', 'vid', 'frutal', 'plant', 'tree', 'vine', 'muestreo'], macroCategory: 'assets', icon: Trees, description: 'Planta individual (olivo, cepa, frutal…)', color: 'green' },
  AgriTree:                 { keywords: ['árbol', 'frutal', 'tree'],                                  macroCategory: 'assets',  icon: Trees,      description: 'Árbol individual',            color: 'green'  },
  OliveTree:                { keywords: ['olivo', 'olive tree'],                                      macroCategory: 'assets',  icon: Trees,      description: 'Olivo individual',            color: 'green'  },
  Vine:                     { keywords: ['vid', 'cepa', 'vine'],                                      macroCategory: 'assets',  icon: Leaf,       description: 'Cepa de vid',                 color: 'purple' },
  FruitTree:                { keywords: ['frutal', 'fruit tree', 'manzano', 'peral'],                 macroCategory: 'assets',  icon: Trees,      description: 'Árbol frutal',                color: 'orange' },
  AgriGreenhouse:           { keywords: ['invernadero', 'greenhouse', 'túnel', 'cultivo protegido', 'greenhouse', 'tunnel'], macroCategory: 'assets', icon: Sprout, description: 'Invernadero', color: 'emerald' },
  AgriBuilding:             { keywords: ['edificio', 'almacén', 'bodega', 'building', 'warehouse'],   macroCategory: 'assets',  icon: Building2,  description: 'Edificio agrícola',           color: 'gray'   },
  WaterSource:              { keywords: ['agua', 'fuente', 'water', 'source'],                        macroCategory: 'assets',  icon: Droplets,   description: 'Fuente de agua',              color: 'blue'   },
  Well:                     { keywords: ['pozo', 'well'],                                             macroCategory: 'assets',  icon: Droplets,   description: 'Pozo',                        color: 'blue'   },
  IrrigationOutlet:         { keywords: ['riego', 'gotero', 'irrigation', 'outlet'],                 macroCategory: 'assets',  icon: Droplets,   description: 'Punto de riego',              color: 'blue'   },
  Spring:                   { keywords: ['manantial', 'spring'],                                      macroCategory: 'assets',  icon: Droplets,   description: 'Manantial',                   color: 'blue'   },
  Pond:                     { keywords: ['estanque', 'balsa', 'pond'],                                macroCategory: 'assets',  icon: Droplets,   description: 'Estanque/Balsa',              color: 'blue'   },
  IrrigationSystem:         { keywords: ['sistema riego', 'irrigation system'],                       macroCategory: 'assets',  icon: Droplets,   description: 'Sistema de riego',            color: 'blue'   },
  PhotovoltaicDevice:       { keywords: ['solar', 'fotovoltaico', 'panel', 'photovoltaic'],           macroCategory: 'assets',  icon: Sun,        description: 'Instalación fotovoltaica',    color: 'yellow' },
  // Old own types: metadata kept so existing entities render; not creatable
  PhotovoltaicInstallation: { keywords: ['solar', 'fotovoltaico', 'panel', 'photovoltaic'],           macroCategory: 'assets',  icon: Sun,        description: 'Instalación fotovoltaica',    color: 'yellow' },
  AgriEnergyTracker:        { keywords: ['tracker', 'seguidor', 'panel solar', 'solar tracker', 'pv', 'fotovoltaico'], macroCategory: 'assets', icon: Sun, description: 'Seguidor solar (panel individual)', color: 'yellow' },
  EnergyStorageSystem:      { keywords: ['batería', 'almacenamiento', 'battery', 'storage'],          macroCategory: 'assets',  icon: Zap,        description: 'Sistema de almacenamiento',   color: 'yellow' },
  // Canonical SDM alternatives (Building, Animal, AgriFarm, StorageBatteryDevice, Tank)
  Building:                 { keywords: ['edificio', 'nave', 'almacén', 'cuadra', 'establo', 'building', 'barn', 'warehouse'], macroCategory: 'assets', icon: Building2, description: 'Edificio (nave, almacén, cuadra…)', color: 'gray' },
  AgriFarm:                 { keywords: ['explotación', 'finca', 'granja', 'farm'],                    macroCategory: 'assets',  icon: MapPin,     description: 'Explotación agraria',         color: 'green'  },
  Animal:                   { keywords: ['animal', 'ganado', 'vaca', 'oveja', 'cabra', 'cerdo', 'caballo', 'livestock', 'crotal'], macroCategory: 'assets', icon: Activity, description: 'Animal individual', color: 'brown' },
  StorageBatteryDevice:     { keywords: ['batería', 'almacenamiento', 'battery', 'storage'],          macroCategory: 'assets',  icon: Zap,        description: 'Batería',                     color: 'yellow' },
  Tank:                     { keywords: ['depósito', 'balsa', 'aljibe', 'agua', 'tank', 'water'],      macroCategory: 'assets',  icon: Droplets,   description: 'Depósito o balsa de agua',    color: 'blue'   },

  // ── Sensors ──────────────────────────────────────────────────────────────────
  AgriSensor:               { keywords: [],       macroCategory: 'sensors', icon: Gauge,      description: 'Sensor agrícola',             color: 'teal'   },
  Device:                   { keywords: ['dispositivo', 'device', 'iot', 'sensor', 'sonda', 'humedad', 'temperatura', 'probe'],                             macroCategory: 'sensors', icon: Activity,   description: 'Dispositivo IoT',             color: 'teal'   },
  WeatherObserved:          { keywords: ['meteorología', 'clima', 'weather', 'estación', 'station', 'davis'], macroCategory: 'sensors', icon: Sun, description: 'Estación meteorológica',      color: 'blue'   },
  LivestockAnimal:          { keywords: ['animal', 'ganado', 'vaca', 'oveja', 'livestock'],           macroCategory: 'sensors', icon: Activity,   description: 'Animal individual',           color: 'brown'  },
  LivestockGroup:           { keywords: ['rebaño', 'grupo', 'herd', 'flock'],                         macroCategory: 'sensors', icon: Activity,   description: 'Grupo de animales',           color: 'brown'  },
  LivestockFarm:            { keywords: ['granja', 'explotación', 'farm'],                            macroCategory: 'sensors', icon: Building2,  description: 'Explotación ganadera',        color: 'brown'  },

  // ── Fleet ─────────────────────────────────────────────────────────────────────
  AutonomousMobileRobot:    { keywords: ['robot', 'rover', 'ros2', 'autónomo', 'autonomous'],         macroCategory: 'fleet',   icon: Bot,        description: 'Robot agrícola autónomo',              color: 'indigo' },
  ManufacturingMachine:    { keywords: ['tractor', 'apero', 'implemento', 'maquinaria', 'john deere', 'fendt', 'isobus'], macroCategory: 'fleet', icon: Tractor, description: 'Maquinaria agrícola (tractor/apero)', color: 'green' },
  AgriOperation:            { keywords: ['operación', 'tarea', 'operation', 'task'],                  macroCategory: 'fleet',   icon: Activity,   description: 'Operación agrícola',          color: 'orange' },
};

// ─── Macro category UI metadata ───────────────────────────────────────────────

export const MACRO_CATEGORIES = {
  assets: {
    label: 'Activos Fijos',
    description: 'Parcelas, edificios, infraestructura',
    icon: MapPin,
    color: 'green',
  },
  sensors: {
    label: 'Sensores e IoT',
    description: 'Estaciones, sondas, dispositivos',
    icon: Gauge,
    color: 'teal',
  },
  fleet: {
    label: 'Flota y Robótica',
    description: 'Tractores, robots, maquinaria',
    icon: Bot,
    color: 'indigo',
  },
} as const;

// ─── Category → types grouping (for the category browser in StepTypeSelection) ─
// Keys are i18n slugs: rendered as `wizard.categories.<slug>`.

export const ENTITY_CATEGORIES: Record<string, string[]> = {
  crops:             ['AgriParcel'],
  trees:             ['AgriPlant'],
  water:             ['Tank'],
  robotics:          ['AutonomousMobileRobot', 'ManufacturingMachine'],
  sensors:           ['Device', 'WeatherObserved'],
  infrastructure:    ['AgriFarm', 'AgriGreenhouse', 'Building'],
  livestock:         ['Animal'],
  energy:            ['PhotovoltaicDevice', 'StorageBatteryDevice'],
};

/** True when the wizard may create this type (it is listed in a category). */
export function isCreatableType(type: string): boolean {
  return Object.values(ENTITY_CATEGORIES).some(types => types.includes(type));
}

/**
 * Types offered for search: only those listed in a category. Entries outside
 * ENTITY_CATEGORIES (e.g. the deprecated AgriSensor) stay in the metadata so
 * existing entities render, but are never selectable for creation.
 */
export function searchEntityTypes(
  searchTerm: string,
  activeMacro: string | null,
  label: (type: string) => string,
): string[] {
  const s = searchTerm.trim().toLowerCase();
  return Object.keys(ENTITY_TYPE_METADATA).filter(type => {
    if (!isCreatableType(type)) return false;
    const meta = ENTITY_TYPE_METADATA[type];
    if (activeMacro && meta.macroCategory !== activeMacro) return false;
    if (!s) return true;
    return (
      type.toLowerCase().includes(s) ||
      meta.keywords.some(k => k.toLowerCase().includes(s)) ||
      meta.description.toLowerCase().includes(s) ||
      label(type).toLowerCase().includes(s)
    );
  });
}

// ─── Sensor health & calibration types ───────────────────────────────────────

export interface SensorVariableHealthConfig {
  minValid?: number;
  maxValid?: number;
  unitCode?: string;
  maxStagnantHours?: number;
}

export interface SensorHealthConfig {
  [variable: string]: SensorVariableHealthConfig | number | undefined;
  communicationTimeoutHours?: number;
}

export interface SensorCalibrationEntry {
  slope: number;
  offset: number;
  unitCode?: string;
  lastCalibratedAt?: string;
  sensorHardwareId: string;
}

export interface SensorCalibrationConfig {
  [variable: string]: SensorCalibrationEntry;
}
