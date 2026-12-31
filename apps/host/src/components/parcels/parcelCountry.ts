/**
 * Country shown for a parcel. It comes from the data — the nearest municipality's
 * country code, else the parcel's own address — and is never assumed: with no
 * data there is no country to show.
 */
type MunicipalityLike = { country_code?: unknown } | null | undefined;
// The parcel type does not declare `address`; the stored entity may still carry it.
type ParcelLike = object | null | undefined;

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() ? value.trim() : undefined;

/** `address` arrives either as an NGSI-LD property (`{ value: {...} }`) or as the plain object. */
const addressCountry = (parcel: ParcelLike): string | undefined => {
  const address = (parcel as { address?: unknown } | null | undefined)?.address as
    | { value?: unknown; addressCountry?: unknown }
    | undefined;
  if (!address || typeof address !== 'object') return undefined;
  const inner = (address.value && typeof address.value === 'object' ? address.value : address) as {
    addressCountry?: unknown;
  };
  return text(inner.addressCountry);
};

/** What the data says: a country code or a name, as stored. */
export function parcelCountry(municipality: MunicipalityLike, parcel: ParcelLike): string | undefined {
  return text(municipality?.country_code) ?? addressCountry(parcel);
}

/** A two-letter code is shown as the country's name in the user's language; anything else as it is. */
export function countryLabel(country: string | undefined, language: string): string | undefined {
  if (!country) return undefined;
  if (!/^[A-Za-z]{2}$/.test(country)) return country;
  const code = country.toUpperCase();
  try {
    return new Intl.DisplayNames([language], { type: 'region' }).of(code) ?? code;
  } catch {
    return code;
  }
}
