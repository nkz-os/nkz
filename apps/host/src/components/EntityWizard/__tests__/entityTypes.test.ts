import { describe, it, expect } from 'vitest';
import { ENTITY_TYPE_METADATA, ENTITY_CATEGORIES, searchEntityTypes, isCreatableType } from '../entityTypes';

describe('ENTITY_TYPE_METADATA', () => {
  it('does not offer AgriCrop as a creatable entity type', () => {
    expect(Object.keys(ENTITY_TYPE_METADATA)).not.toContain('AgriCrop');
  });

  it('still offers the other crops-category types', () => {
    const keys = Object.keys(ENTITY_TYPE_METADATA);
    expect(keys).toContain('AgriParcel');
    expect(keys).toContain('Vineyard');
    expect(keys).toContain('OliveGrove');
  });
});

describe('ENTITY_CATEGORIES', () => {
  it('does not list AgriCrop under any category', () => {
    const allTypes = Object.values(ENTITY_CATEGORIES).flat();
    expect(allTypes).not.toContain('AgriCrop');
  });

  it('keeps the crops category with its other types', () => {
    expect(ENTITY_CATEGORIES.crops).toEqual(['AgriParcel']);
  });

  it('offers Device and WeatherObserved, not AgriSensor, under sensors', () => {
    expect(ENTITY_CATEGORIES.sensors).toEqual(['Device', 'WeatherObserved']);
  });

  it('keeps AgriSensor metadata so existing entities still render', () => {
    expect(Object.keys(ENTITY_TYPE_METADATA)).toContain('AgriSensor');
  });
});

describe('searchEntityTypes', () => {
  const label = (t: string) => t;

  it.each(['sensor', 'sonda', 'probe', 'humedad'])('"%s" yields Device and never AgriSensor', term => {
    const r = searchEntityTypes(term, null, label);
    expect(r).toContain('Device');
    expect(r).not.toContain('AgriSensor');
  });

  it('never lists AgriSensor without a search term either', () => {
    expect(searchEntityTypes('', null, label)).not.toContain('AgriSensor');
  });

  it('never offers non-SDM types but keeps their metadata', () => {
    for (const ty of ['Vineyard', 'OliveGrove', 'AgriTree', 'AgriBuilding', 'Well', 'LivestockAnimal', 'AgriOperation']) {
      expect(searchEntityTypes('', null, label)).not.toContain(ty);
      expect(Object.keys(ENTITY_TYPE_METADATA)).toContain(ty);
    }
  });
});

describe('isCreatableType', () => {
  it('accepts listed types and refuses hidden ones', () => {
    expect(isCreatableType('AgriPlant')).toBe(true);
    expect(isCreatableType('LivestockAnimal')).toBe(false);
    expect(isCreatableType('AgriSensor')).toBe(false);
  });
});

describe('canonical SDM alternatives', () => {
  it.each(['Building', 'Animal', 'AgriFarm', 'StorageBatteryDevice', 'Tank'])('offers %s', ty => {
    expect(isCreatableType(ty)).toBe(true);
    expect(ENTITY_TYPE_METADATA[ty]).toBeDefined();
  });
});

describe('energy category (official GreenEnergy types)', () => {
  it('offers PhotovoltaicDevice and StorageBatteryDevice only', () => {
    expect(ENTITY_CATEGORIES.energy).toEqual(['PhotovoltaicDevice', 'StorageBatteryDevice']);
    expect(isCreatableType('PhotovoltaicDevice')).toBe(true);
  });

  it.each(['AgriEnergyTracker', 'PhotovoltaicInstallation', 'AgriSolarPark', 'SolarTracker', 'GreenEnergyGenerator'])(
    'does not offer %s for creation',
    ty => {
      expect(isCreatableType(ty)).toBe(false);
      expect(searchEntityTypes('', null, t => t)).not.toContain(ty);
      expect(searchEntityTypes('solar', null, t => t)).not.toContain(ty);
    },
  );

  it('keeps metadata of the old own energy types so existing entities render', () => {
    expect(Object.keys(ENTITY_TYPE_METADATA)).toEqual(expect.arrayContaining(['PhotovoltaicInstallation', 'AgriEnergyTracker']));
  });
});
